"""Настройки приложения.

Все параметры переопределяются переменными окружения — так прототип
запускается на встрече без правки кода, а поведение можно изменить под
конкретный комплект документов.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from textnavigator.infrastructure.llm import LLMClient
from textnavigator.infrastructure.llm import build_llm_client as build_client

__all__ = ["Settings", "build_llm_client", "get_settings"]

#: Корень репозитория (уровень выше ``src/textnavigator``).
PROJECT_ROOT = Path(__file__).resolve().parents[2]

#: Каталог с учебными документами по умолчанию.
DEFAULT_DOCS_DIR = PROJECT_ROOT / "docs"


def _env_date(name: str, default: date) -> date:
    """Прочитать дату из переменной окружения (``ДД.ММ.ГГГГ``).

    Args:
        name: Имя переменной окружения.
        default: Значение по умолчанию.

    Returns:
        Разобранная дата или значение по умолчанию.
    """
    raw = os.getenv(name)
    if not raw:
        return default
    parts = raw.strip().split(".")
    if len(parts) != 3:
        return default
    try:
        day, month, year = (int(part) for part in parts)
    except ValueError:
        return default
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    """Прочитать целое число из переменной окружения.

    Args:
        name: Имя переменной окружения.
        default: Значение по умолчанию.

    Returns:
        Значение из окружения или значение по умолчанию.
    """
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    """Прочитать булево значение из переменной окружения.

    Args:
        name: Имя переменной окружения.
        default: Значение по умолчанию.

    Returns:
        Значение из окружения или значение по умолчанию.
    """
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    """Параметры работы приложения.

    Attributes:
        check_date: Дата, на которую вычисляются действующие условия.
        docs_dir: Каталог с документами по умолчанию.
        max_upload_bytes: Максимальный размер одного загружаемого файла.
        max_upload_files: Максимальное число файлов за одну загрузку.
        max_document_chars: Максимальное число символов в одном документе.
        llm_enabled: Включён ли LLM-fallback.
        llm_provider: Провайдер модели: ``ollama`` или ``deepseek``.
        llm_base_url: Адрес локального сервера ollama.
        llm_model: Имя модели.
        llm_timeout_s: Таймаут запроса к LLM в секундах.
        llm_max_tokens: Максимум токенов в ответе.
        deepseek_api_key: Ключ DeepSeek (только из окружения).
        deepseek_base_url: Базовый адрес API DeepSeek.
        deepseek_model: Имя модели DeepSeek.
        db_path: Путь к файлу SQLite (пустая строка — в памяти).
        host: Хост HTTP-сервера.
        port: Порт HTTP-сервера.
    """

    check_date: date = date(2026, 3, 10)
    docs_dir: Path = DEFAULT_DOCS_DIR
    max_upload_bytes: int = 2 * 1024 * 1024
    max_upload_files: int = 50
    max_document_chars: int = 500_000
    llm_enabled: bool = False
    llm_provider: str = "ollama"
    llm_base_url: str = "http://127.0.0.1:11434"
    llm_model: str = "qwen2.5:3b"
    llm_timeout_s: int = 60
    llm_max_tokens: int = 256
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    db_path: str = ""
    host: str = "127.0.0.1"
    port: int = 8000

    @property
    def llm_configured(self) -> bool:
        """Включён ли LLM **и** задан ли адрес сервера."""
        return self.llm_enabled and bool(self.llm_base_url)


def build_llm_client(settings: Settings) -> LLMClient:
    """Собрать клиента LLM по настройкам приложения.

    Клиент создаётся один раз на процесс: у него есть кэш ответов, circuit
    breaker и счётчики, которые должны переживать запросы.

    Args:
        settings: Настройки приложения.

    Returns:
        Клиент LLM; выключенный, если модель не настроена.
    """
    if settings.llm_provider == "deepseek":
        return build_client(
            enabled=settings.llm_enabled,
            provider="deepseek",
            base_url=settings.deepseek_base_url,
            model=settings.deepseek_model,
            timeout_s=settings.llm_timeout_s,
            max_tokens=settings.llm_max_tokens,
            api_key=settings.deepseek_api_key,
        )
    return build_client(
        enabled=settings.llm_enabled,
        provider="ollama",
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        timeout_s=settings.llm_timeout_s,
        max_tokens=settings.llm_max_tokens,
    )


def get_settings() -> Settings:
    """Собрать настройки из переменных окружения.

    Returns:
        Параметры приложения.
    """
    return Settings(
        check_date=_env_date("TN_CHECK_DATE", date(2026, 3, 10)),
        docs_dir=Path(os.getenv("TN_DOCS_DIR", str(DEFAULT_DOCS_DIR))),
        max_upload_bytes=_env_int("TN_MAX_UPLOAD_BYTES", 2 * 1024 * 1024),
        max_upload_files=_env_int("TN_MAX_UPLOAD_FILES", 50),
        max_document_chars=_env_int("TN_MAX_DOCUMENT_CHARS", 500_000),
        llm_enabled=_env_bool("TN_LLM_ENABLED", False),
        llm_provider=os.getenv("TN_LLM_PROVIDER", "ollama"),
        llm_base_url=os.getenv("TN_LLM_BASE_URL", "http://127.0.0.1:11434"),
        llm_model=os.getenv("TN_LLM_MODEL", "qwen2.5:3b"),
        llm_timeout_s=_env_int("TN_LLM_TIMEOUT_S", 60),
        llm_max_tokens=_env_int("TN_LLM_MAX_TOKENS", 256),
        deepseek_api_key=os.getenv("TN_DEEPSEEK_API_KEY", ""),
        deepseek_base_url=os.getenv("TN_DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        deepseek_model=os.getenv("TN_DEEPSEEK_MODEL", "deepseek-chat"),
        db_path=os.getenv("TN_DB_PATH", ""),
        host=os.getenv("TN_HOST", "127.0.0.1"),
        port=_env_int("TN_PORT", 8000),
    )
