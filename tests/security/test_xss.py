"""XSS: разметка из документа не должна попадать в HTML как разметка."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from textnavigator.presentation.api import create_app

pytestmark = pytest.mark.security

PAYLOADS = [
    "<script>alert(1)</script>",
    '<img src=x onerror="alert(1)">',
    '<a href="javascript:alert(1)">ссылка</a>',
    "</td><script>alert(1)</script>",
]


@pytest.fixture
def client() -> TestClient:
    """Клиент тестового приложения.

    Returns:
        Тестовый HTTP-клиент.
    """
    return TestClient(create_app())


class TestXSS:
    @pytest.mark.parametrize("payload", PAYLOADS, ids=["script", "img", "js-href", "td-break"])
    def test_document_html_is_not_executable(self, client: TestClient, payload: str) -> None:
        """HTML из документа экранируется при показе исходного текста."""
        text = (
            "ДОГОВОР ПОСТАВКИ № STN-500\n"
            "Статус: подписан обеими сторонами 01.03.2026.\n\n"
            f"2.1. Общая стоимость поставки составляет 100 000 рублей. {payload}\n"
        )
        client.post("/api/upload", files=[("files", ("x.txt", text.encode(), "text/plain"))])

        resolutions = client.get("/api/resolutions").json()
        evidence = next(
            f["evidence"] for r in resolutions for f in r["fields"] if f.get("evidence")
        )
        response = client.get(evidence["anchor"])
        body = response.text

        # Опасность не в наличии текста «onerror=», а в том, что он оказался
        # бы частью тега. Проверяем, что кавычки экранированы и что сам тег
        # не появился в разметке.
        # Опасность не в наличии текста «onerror=» или «javascript:», а в том,
        # что он оказался бы частью тега. Проверяем, что кавычки и угловые
        # скобки экранированы: тогда это безопасно.
        assert "<script>alert(1)</script>" not in body
        assert "<img src=x" not in body
        assert '<a href="javascript:' not in body
        assert 'onerror="alert(1)"' not in body
        # Экранированная форма присутствует как текст — это безопасно.
        assert "onerror=&#34;" in body or "onerror=" not in body

    def test_index_escapes_uploaded_text(self, client: TestClient) -> None:
        """Значения из документа не попадают в разметку как HTML."""
        payload = "<script>alert('xss')</script>"
        text = (
            "ДОГОВОР ПОСТАВКИ № STN-500\n"
            "Статус: подписан обеими сторонами 01.03.2026.\n\n"
            f"2.1. Общая стоимость поставки составляет 100 рублей. {payload}\n"
        )
        client.post("/api/upload", files=[("files", ("x.txt", text.encode(), "text/plain"))])
        body = client.get("/").text
        assert "<script>alert('xss')</script>" not in body

    def test_templates_do_not_disable_autoescape(self) -> None:
        """В шаблонах нет отключения автоэкранирования."""
        templates = (
            Path(__file__).resolve().parents[2]
            / "src"
            / "textnavigator"
            / "presentation"
            / "templates"
        )
        for path in templates.glob("*.html"):
            text = path.read_text(encoding="utf-8")
            assert "|safe" not in text, path
            assert "{% autoescape false %}" not in text, path
