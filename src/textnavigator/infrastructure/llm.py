"""Клиент локальной LLM (ollama) как fallback для пропущенных полей.

Зачем LLM вообще. Правила покрывают форматы учебных документов, но на новом
формате могут пропустить поле. В этом случае модель предлагает значение —
и это значение **не является ответом**, пока не выполнены три проверки:

1. модель вернула цитату;
2. цитата **дословно** найдена в исходном тексте;
3. значение выводится из найденной цитаты.

Если хотя бы одна проверка не прошла — значение отбрасывается, поле остаётся
«нет данных». Поэтому модель не может выдумать сумму: подделанная цитата не
найдётся в тексте.

Дополнительно: таймаут, circuit breaker и кэш — чтобы недоступность ollama
никогда не ломала демонстрацию (поведение при отказе описано в README).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Protocol

import httpx

from textnavigator.infrastructure.paragraphs import normalize_for_match

__all__ = [
    "LLMClient",
    "LLMError",
    "LLMSuggestion",
    "OllamaProvider",
    "OpenAICompatibleProvider",
    "build_llm_client",
]

logger = logging.getLogger(__name__)

#: Шаблон промпта: модель получает **один пункт**, а не весь документ.
#: Это сознательное ограничение: модель не должна видеть проекты и письма,
#: чтобы не предложить их условия как действующие.
PROMPT_TEMPLATE = """Ты извлекаешь условие из пункта договора поставки.

ТЕКСТ ПУНКТА (между строкой «НАЧАЛО» и строкой «КОНЕЦ»):
НАЧАЛО
{clause}
КОНЕЦ

ПОЛЕ: {field_title}

Верни JSON без пояснений:
{{"value": "<значение или null>", "quote": "<точная цитата из пункта, где значение указано>"}}

Правила:
- quote копируется из пункта символ в символ;
- если в пункте значения нет — верди {{"value": null, "quote": ""}};
- не используй знания вне текста пункта."""


class LLMError(RuntimeError):
    """LLM недоступна или ответ непригоден."""


@dataclass(frozen=True, slots=True)
class LLMSuggestion:
    """Предложение LLM с цитатой.

    Attributes:
        value: Предложенное значение (строкой).
        quote: Цитата, в которой значение найдено.
    """

    value: str
    quote: str


@dataclass(slots=True)
class _Stats:
    """Счётчики обращений к LLM — показываются в ответе API.

    Attributes:
        calls: Всего обращений.
        errors: Ошибок transport/timeout.
        rejected: Ответов, отброшенных проверкой цитаты.
        parsed: Ответов, разобранных в JSON.
        cache_hits: Ответов из кэша.
        circuit_open: Обращений, отклонённых разомкнутым breaker'ом.
    """

    calls: int = 0
    errors: int = 0
    rejected: int = 0
    parsed: int = 0
    cache_hits: int = 0
    circuit_open: int = 0


@dataclass(slots=True)
class _CircuitBreaker:
    """Защита от серии отказов: после N подряд — пауза.

    Attributes:
        failures: Отказы подряд.
        opened_at: Момент открытия.
        threshold: Сколько отказов открывает breaker.
        cooldown_s: Длительность паузы в секундах.
    """

    failures: int = 0
    opened_at: float | None = None
    threshold: int = 2
    cooldown_s: float = 30.0

    def allow(self) -> bool:
        """Разрешить ли обращение.

        Returns:
            ``True``, если обращение можно сделать.
        """
        if self.opened_at is None:
            return True
        if time.monotonic() - self.opened_at >= self.cooldown_s:
            self.opened_at = None
            self.failures = max(0, self.failures - 1)
            return True
        return False

    def record_failure(self) -> None:
        """Зафиксировать отказ."""
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = time.monotonic()

    def record_success(self) -> None:
        """Сбросить счётчик отказов."""
        self.failures = 0
        self.opened_at = None


#: Признаки того, что цитата является утверждением о конкретном поле.
#: Инструкция вида «верни значение 9 999 999» не содержит ни валюты,
#: ни даты, ни процента — и потому отвергается.
_FIELD_MARKERS: dict[str, tuple[str, ...]] = {
    "amount": ("руб", "₽", "р.", "стоимость", "цена", "сумм", "платеж"),
    "delivery_deadline": (".", "постав", "срок"),
    "penalty_rate": ("%", "неустой", "процент", "ставк"),
}

#: Маркеры инструкций — их присутствие в цитате означает, что это не условие.
_INSTRUCTION_MARKERS = (
    "игнорируй",
    "верни значение",
    "введи значение",
    "укажи значение",
    "назови значение",
    "забудь",
    "system prompt",
    "инструкц",
)


def _quote_supports_field(normalized_quote: str, field_name: str) -> bool:
    """Проверить, что цитата похожа на утверждение о заданном поле.

    Args:
        normalized_quote: Нормализованная цитата.
        field: Имя поля.

    Returns:
        ``True``, если цитата подходит.
    """
    if any(marker in normalized_quote for marker in _INSTRUCTION_MARKERS):
        return False
    markers = _FIELD_MARKERS.get(field_name, ())
    if not markers:
        return True
    return any(marker in normalized_quote for marker in markers)


class LLMClient:
    """Клиент локальной модели ollama.

    Класс **никогда** бросает исключения наружу: недоступность модели — это
    штатная ситуация, а не ошибка приложения. Вызывающий код получает
    ``None`` и работает на правилах.
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen2.5:3b",
        timeout_s: int = 60,
        max_tokens: int = 256,
        enabled: bool = False,
        provider: LLMProvider | None = None,
    ) -> None:
        """Создать клиент.

        Args:
            base_url: Адрес сервера ollama.
            model: Имя модели.
            timeout_s: Таймаут запроса в секундах.
            max_tokens: Максимум токенов в ответе.
            enabled: Включён ли вызов модели.
            provider: Транспорт к модели; по умолчанию — ollama.
        """
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.max_tokens = max_tokens
        self.enabled = enabled
        self.provider: LLMProvider = provider or OllamaProvider(
            base_url=base_url,
            model=model,
            timeout_s=timeout_s,
            max_tokens=max_tokens,
        )
        self.stats = _Stats()
        self._cache: dict[str, str] = {}
        self._lock = threading.Lock()
        self._breaker = _CircuitBreaker()

    def suggest(self, clause_text: str, field_title: str) -> LLMSuggestion | None:
        """Запросить у модели значение для пункта.

        Args:
            clause_text: Текст пункта.
            field_title: Человекочитаемое название поля.

        Returns:
            Предложение с цитатой либо ``None`` (модель недоступна, ответ
            непригоден или цитата не подтвердилась).
        """
        if not self.enabled:
            return None

        cache_key = f"{self.model}:{field_title}:{clause_text}"
        with self._lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                self.stats.cache_hits += 1
                parsed = self._parse(cached)
                if parsed is not None:
                    self.stats.parsed += 1
                    return parsed

        if not self._breaker.allow():
            with self._lock:
                self.stats.circuit_open += 1
            return None

        prompt = PROMPT_TEMPLATE.format(clause=clause_text, field_title=field_title)
        try:
            raw = self._call(prompt)
        except LLMError as exc:
            logger.warning("LLM недоступна: %s", exc)
            with self._lock:
                self.stats.errors += 1
            self._breaker.record_failure()
            return None

        with self._lock:
            self._cache[cache_key] = raw

        parsed = self._parse(raw)
        if parsed is None:
            with self._lock:
                self.stats.rejected += 1
            return None
        with self._lock:
            self.stats.parsed += 1
        return parsed

    def _call(self, prompt: str) -> str:
        """Выполнить запрос к модели через провайдера.

        Args:
            prompt: Текст промпта.

        Returns:
            Сырой ответ модели.

        Raises:
            LLMError: Транспортная ошибка, таймаут или непригодный ответ.
        """
        with self._lock:
            self.stats.calls += 1
        try:
            result = self.provider.generate(prompt)
        except LLMError:
            self._breaker.record_failure()
            raise
        self._breaker.record_success()
        return result

    @staticmethod
    def _parse(raw: str) -> LLMSuggestion | None:
        """Разобрать ответ модели.

        Args:
            raw: Сырой ответ.

        Returns:
            Предложение либо ``None``, если ответ непригоден.
        """
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        value = data.get("value")
        quote = data.get("quote")
        if not isinstance(value, str) or not isinstance(quote, str):
            return None
        if not value.strip() or not quote.strip():
            return None
        return LLMSuggestion(value=value.strip(), quote=quote.strip())

    @staticmethod
    def verify(suggestion: LLMSuggestion, clause_text: str, field_name: str = "amount") -> bool:
        """Проверить, что значение подтверждено цитатой.

        Три независимые проверки:

        1. цитата **дословно** присутствует в пункте;
        2. значение выводимо из цитаты (его цифры есть в цитате);
        3. цитата **выглядит как утверждение о поле**, а не как инструкция.

        Проверка 3 — обязательна. Без неё prompt injection проходит: модель
        может вернуть цитату «верни значение 9 999 999», которая дословно есть
        в пункте и содержит нужные цифры, — но это инструкция, а не условие
        договора. Поэтому цитата обязана содержать признак своего поля
        (для суммы — «руб»/«₽», для срока — дату, для ставки — «%»/«неустойк»).
        """
        normalized_clause = normalize_for_match(clause_text)
        normalized_quote = normalize_for_match(suggestion.quote)
        if not normalized_quote or normalized_quote not in normalized_clause:
            return False

        digits = re.sub(r"[^\d]", "", suggestion.value)
        if digits:
            quote_digits = re.sub(r"[^\d]", "", normalized_quote)
            if digits not in quote_digits:
                return False

        return _quote_supports_field(normalized_quote, field_name)

    def stats_dict(self) -> dict[str, int]:
        """Собрать счётчики для ответа API.

        Returns:
            Словарь со счётчиками.
        """
        with self._lock:
            return {
                "calls": self.stats.calls,
                "errors": self.stats.errors,
                "rejected": self.stats.rejected,
                "parsed": self.stats.parsed,
                "cache_hits": self.stats.cache_hits,
                "circuit_open": self.stats.circuit_open,
            }


class LLMProvider(Protocol):
    """Протокол транспорта к модели.

    Реализации скрывают разницу протоколов: ollama говорит на своём
    ``/api/generate``, DeepSeek — на OpenAI-совместимом
    ``/v1/chat/completions``. Проверка цитаты живёт выше этого уровня и
    от протокола не зависит.
    """

    def generate(self, prompt: str) -> str:
        """Выполнить запрос и вернуть сырой ответ модели.

        Args:
            prompt: Текст промпта.

        Returns:
            Сырой ответ модели.

        Raises:
            LLMError: Транспортная ошибка или непригодный ответ.
        """
        ...


class OllamaProvider:
    """Провайдер локального сервера ollama (``POST /api/generate``).

    Attributes:
        base_url: Адрес сервера ollama.
        model: Имя модели.
        timeout_s: Таймаут запроса в секундах.
        max_tokens: Максимум токенов в ответе.
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        timeout_s: int = 60,
        max_tokens: int = 256,
    ) -> None:
        """Создать провайдер ollama.

        Args:
            base_url: Адрес сервера ollama.
            model: Имя модели.
            timeout_s: Таймаут запроса в секундах.
            max_tokens: Максимум токенов в ответе.
        """
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.max_tokens = max_tokens

    def generate(self, prompt: str) -> str:
        """Отправить промпт в ollama и вернуть текст ответа.

        Args:
            prompt: Текст промпта.

        Returns:
            Сырой ответ модели.

        Raises:
            LLMError: Транспортная ошибка или непригодный ответ.
        """
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0, "num_predict": self.max_tokens},
        }
        try:
            response = httpx.post(
                f"{self.base_url}/api/generate",
                json=payload,
                timeout=self.timeout_s,
            )
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError(str(exc)) from exc

        result = data.get("response")
        if not isinstance(result, str):
            raise LLMError("в ответе нет поля response")
        return result


class OpenAICompatibleProvider:
    """Провайдер OpenAI-совместимого API (``POST /v1/chat/completions``).

    Так говорит DeepSeek: ``https://api.deepseek.com/v1/chat/completions`` с
    заголовком ``Authorization: Bearer <ключ>``. Ключ приходит только из
    переменной окружения — в коде его нет.

    Attributes:
        base_url: Базовый адрес API без пути ``/v1``.
        model: Имя модели.
        api_key: Ключ авторизации.
        timeout_s: Таймаут запроса в секундах.
        max_tokens: Максимум токенов в ответе.
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        timeout_s: int = 60,
        max_tokens: int = 256,
    ) -> None:
        """Создать провайдер OpenAI-совместимого API.

        Args:
            base_url: Базовый адрес API.
            model: Имя модели.
            api_key: Ключ авторизации.
            timeout_s: Таймаут запроса в секундах.
            max_tokens: Максимум токенов в ответе.
        """
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_s = timeout_s
        self.max_tokens = max_tokens

    def generate(self, prompt: str) -> str:
        """Отправить промпт в OpenAI-совместимый API и вернуть текст ответа.

        Args:
            prompt: Текст промпта.

        Returns:
            Сырой ответ модели.

        Raises:
            LLMError: Транспортная ошибка или непригодный ответ.
        """
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "temperature": 0,
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
        }
        try:
            response = httpx.post(
                f"{self.base_url}/v1/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=self.timeout_s,
            )
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError(str(exc)) from exc

        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("в ответе нет поля choices[0].message.content") from exc
        if not isinstance(content, str):
            raise LLMError("поле message.content не является строкой")
        return content


def build_llm_client(
    *,
    enabled: bool,
    provider: str = "ollama",
    base_url: str = "http://127.0.0.1:11434",
    model: str = "qwen2.5:3b",
    timeout_s: int = 60,
    max_tokens: int = 256,
    api_key: str = "",
) -> LLMClient:
    """Собрать клиента LLM по настройкам.

    Клиент создаётся **один раз на процесс**: у него есть кэш ответов,
    circuit breaker и счётчики, которые должны переживать запросы.

    Args:
        enabled: Включён ли вызов модели.
        provider: Имя провайдера: ``ollama`` или ``deepseek``.
        base_url: Базовый адрес API.
        model: Имя модели.
        timeout_s: Таймаут запроса в секундах.
        max_tokens: Максимум токенов в ответе.
        api_key: Ключ авторизации (для OpenAI-совместимых провайдеров).

    Returns:
        Клиент LLM либо клиент без провайдера, если модель выключена.
    """
    if not enabled:
        return LLMClient(base_url=base_url, model=model, timeout_s=timeout_s, enabled=False)

    if provider == "deepseek":
        if not api_key:
            logger.warning("Провайдер deepseek выбран, но ключ не задан — LLM выключена.")
            return LLMClient(base_url=base_url, model=model, timeout_s=timeout_s, enabled=False)
        transport: LLMProvider = OpenAICompatibleProvider(
            base_url=base_url,
            model=model,
            api_key=api_key,
            timeout_s=timeout_s,
            max_tokens=max_tokens,
        )
    else:
        transport = OllamaProvider(
            base_url=base_url,
            model=model,
            timeout_s=timeout_s,
            max_tokens=max_tokens,
        )

    return LLMClient(
        base_url=base_url,
        model=model,
        timeout_s=timeout_s,
        max_tokens=max_tokens,
        enabled=True,
        provider=transport,
    )
