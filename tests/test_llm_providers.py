"""Провайдеры LLM: ollama и DeepSeek (OpenAI-совместимый протокол).

Проверяется, что клиент умеет говорить с обоими протоколами, не теряя
проверку цитаты, и что отсутствие ключа не ломает приложение.
"""

from __future__ import annotations

import json

import httpx
import pytest

from textnavigator.infrastructure.llm import (
    LLMClient,
    LLMError,
    OllamaProvider,
    OpenAICompatibleProvider,
    build_llm_client,
)


class _RecordedCall:
    """Записанный вызов httpx.post."""

    def __init__(self, url: str, kwargs: dict[str, object]) -> None:
        self.url = url
        self.kwargs = kwargs

    @property
    def path(self) -> str:
        return httpx.URL(self.url).path

    @property
    def headers(self) -> httpx.Headers:
        return httpx.Headers(self.kwargs.get("headers") or {})

    @property
    def content(self) -> bytes:
        import json as _json

        payload = self.kwargs.get("json")
        return _json.dumps(payload).encode("utf-8") if payload is not None else b""


class _Recorder:
    """Подменяет httpx.post и запоминает аргументы вызова."""

    def __init__(self, response_json: dict[str, object]) -> None:
        self.response_json = response_json
        self.calls: list[_RecordedCall] = []

    def __call__(self, url: str, **kwargs: object) -> httpx.Response:
        self.calls.append(_RecordedCall(url, kwargs))
        request = httpx.Request("POST", url)
        return httpx.Response(200, json=self.response_json, request=request)


class TestOllamaProvider:
    def test_uses_ollama_endpoint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Ollama вызывается на /api/generate с полем prompt."""
        recorder = _Recorder({"response": '{"value": "1", "quote": "1"}'})
        monkeypatch.setattr(httpx, "post", recorder)

        provider = OllamaProvider("http://127.0.0.1:11434", "qwen2.5:3b")
        assert provider.generate("привет") == '{"value": "1", "quote": "1"}'

        request = recorder.calls[0]
        assert request.path == "/api/generate"
        payload = json.loads(request.content)
        assert payload["prompt"] == "привет"
        assert payload["model"] == "qwen2.5:3b"

    def test_missing_response_field_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Ответ без поля response — ошибка, а не тихий пустой результат."""
        monkeypatch.setattr(httpx, "post", _Recorder({"foo": "bar"}))
        provider = OllamaProvider("http://127.0.0.1:11434", "qwen2.5:3b")
        with pytest.raises(LLMError):
            provider.generate("привет")


class TestOpenAICompatibleProvider:
    def test_uses_chat_completions_and_bearer(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DeepSeek вызывается на /v1/chat/completions с заголовком Bearer."""
        recorder = _Recorder(
            {"choices": [{"message": {"content": '{"value": "1", "quote": "1"}'}}]}
        )
        monkeypatch.setattr(httpx, "post", recorder)

        provider = OpenAICompatibleProvider(
            "https://api.deepseek.com", "deepseek-chat", "sk-test-key"
        )
        assert provider.generate("привет") == '{"value": "1", "quote": "1"}'

        request = recorder.calls[0]
        assert request.path == "/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer sk-test-key"
        payload = json.loads(request.content)
        assert payload["model"] == "deepseek-chat"
        assert payload["messages"][0]["role"] == "user"
        assert payload["messages"][0]["content"] == "привет"

    def test_malformed_response_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Ответ без choices — ошибка, а не выдуманное значение."""
        monkeypatch.setattr(httpx, "post", _Recorder({"unexpected": True}))
        provider = OpenAICompatibleProvider(
            "https://api.deepseek.com", "deepseek-chat", "sk-test-key"
        )
        with pytest.raises(LLMError):
            provider.generate("привет")


class TestBuildClient:
    def test_disabled_client_is_disabled(self) -> None:
        client = build_llm_client(enabled=False)
        assert client.enabled is False

    def test_deepseek_without_key_is_disabled(self) -> None:
        """Без ключа модель выключена, но приложение не падает."""
        client = build_llm_client(enabled=True, provider="deepseek", api_key="")
        assert client.enabled is False

    def test_deepseek_with_key_uses_provider(self) -> None:
        client = build_llm_client(
            enabled=True,
            provider="deepseek",
            api_key="sk-test-key",
            base_url="https://api.deepseek.com",
        )
        assert client.enabled is True
        assert isinstance(client.provider, OpenAICompatibleProvider)

    def test_ollama_provider_by_default(self) -> None:
        client = build_llm_client(enabled=True, provider="ollama")
        assert client.enabled is True
        assert isinstance(client.provider, OllamaProvider)


class TestProviderIndependence:
    def test_verify_is_same_for_both_providers(self) -> None:
        """Проверка цитаты не зависит от протокола транспорта."""
        suggestion = LLMClient._parse(  # type: ignore[attr-defined]
            json.dumps({"value": "1200000", "quote": "1 200 000 рублей"})
        )
        assert suggestion is not None
        clause = "Общая стоимость поставки составляет 1 200 000 рублей."
        assert LLMClient.verify(suggestion, clause, "amount") is True
