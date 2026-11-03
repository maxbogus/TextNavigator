"""Тесты HTTP-слоя: пользовательский сценарий закупщика.

Сценарий проверки: загрузить несколько TXT → получить таблицу по трём
договорам → перейти к абзацу-основанию → получить ответы на вопросы.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from textnavigator.presentation.api import create_app

DOCS = Path(__file__).resolve().parents[1] / "docs"
DOC_NAMES = [
    "01_contract.txt",
    "02_amendment_signed.txt",
    "03_contract.txt",
    "04_contract.txt",
    "05_supplier_email.txt",
    "06_amendment_draft.txt",
]

pytestmark = pytest.mark.integration


@pytest.fixture
def client() -> TestClient:
    """Клиент тестового приложения.

    Returns:
        Тестовый HTTP-клиент.
    """
    return TestClient(create_app())


def _files() -> list[tuple[str, tuple[str, bytes, str]]]:
    """Собрать загружаемые файлы из учебного комплекта.

    Returns:
        Список кортежей для загрузки в формате httpx.
    """
    return [
        (
            "files",
            (name, (DOCS / name).read_bytes(), "text/plain"),
        )
        for name in DOC_NAMES
    ]


class TestUpload:
    def test_upload_returns_three_contracts(self, client: TestClient) -> None:
        response = client.post("/api/upload", files=_files())
        assert response.status_code == 200
        payload = response.json()
        assert payload["documents"] == 6
        assert payload["contracts"] == 3

    def test_table_has_correct_values(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        rows = client.get("/api/table").json()
        by_contract = {row["contract_no"]: row for row in rows}

        assert by_contract["STN-101"]["amount"] == "1 380 000 ₽"
        assert by_contract["STN-101"]["deadline"] == "30.04.2026"
        assert by_contract["STN-102"]["amount"] == "840 000 ₽"
        assert by_contract["STN-102"]["deadline"] == "20.03.2026"
        assert by_contract["STN-103"]["amount"] == "нет данных"
        assert by_contract["STN-103"]["deadline"] == "30.04.2026"

    def test_table_shows_basis_file(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        rows = {row["contract_no"]: row for row in client.get("/api/table").json()}
        assert rows["STN-101"]["amount_basis"] == "02_amendment_signed.txt"
        assert rows["STN-102"]["amount_basis"] == "03_contract.txt"

    def test_upload_with_custom_check_date(self, client: TestClient) -> None:
        """Смена даты проверки меняет действующие условия."""
        response = client.post(
            "/api/upload",
            files=_files(),
            data={"check_date": "15.02.2026"},
        )
        assert response.status_code == 200
        rows = {row["contract_no"]: row for row in client.get("/api/table").json()}
        assert rows["STN-101"]["amount"] == "1 200 000 ₽"

    def test_non_txt_file_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/api/upload",
            files=[("files", ("doc.pdf", b"%PDF-1.4", "application/pdf"))],
        )
        assert response.status_code == 400

    def test_oversized_file_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Файл больше лимита отклоняется с 413, а не падает с OOM."""
        monkeypatch.setenv("TN_MAX_UPLOAD_BYTES", "100")
        limited = TestClient(create_app())
        response = limited.post(
            "/api/upload",
            files=[("files", ("big.txt", b"x" * 5000, "text/plain"))],
        )
        assert response.status_code == 413

    def test_too_many_files_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Больше файлов, чем разрешено, отклоняется с 413."""
        monkeypatch.setenv("TN_MAX_UPLOAD_FILES", "2")
        limited = TestClient(create_app())
        response = limited.post("/api/upload", files=_files())
        assert response.status_code == 413


class TestEvidenceNavigation:
    def test_resolution_contains_anchor(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        resolutions = client.get("/api/resolutions").json()
        amount = next(f for r in resolutions for f in r["fields"] if f["field"] == "amount")
        assert amount["evidence"]["anchor"].startswith("/document/")
        assert amount["evidence"]["paragraph_index"] >= 0

    def test_anchor_opens_document_with_highlight(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        resolutions = client.get("/api/resolutions").json()
        amount = next(f for r in resolutions for f in r["fields"] if f["field"] == "amount")
        anchor = amount["evidence"]["anchor"]
        response = client.get(anchor)
        assert response.status_code == 200
        assert "clause target" in response.text
        assert amount["evidence"]["filename"] in response.text

    def test_anchor_page_contains_quote(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        resolutions = client.get("/api/resolutions").json()
        amount = next(f for r in resolutions for f in r["fields"] if f["field"] == "amount")
        response = client.get(amount["evidence"]["anchor"])
        assert amount["evidence"]["quote"][:40] in response.text.replace("&quot;", '"')

    def test_unknown_document_returns_404(self, client: TestClient) -> None:
        assert client.get("/document/nonexistent/paragraph/0").status_code == 404


class TestQuestions:
    def test_four_questions_answered(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        payload = client.get("/api/questions").json()
        assert len(payload) == 4

    def test_answer_contains_basis(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        payload = client.get("/api/questions").json()
        assert "02_amendment_signed.txt" in payload["deadline_stn101"]["text"]

    def test_free_text_query(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        response = client.get("/api/query", params={"q": "Какова сумма договора STN-102?"})
        assert response.status_code == 200
        assert "840 000" in response.json()["text"]

    def test_unrecognised_query_returns_404(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        response = client.get("/api/query", params={"q": "какая погода"})
        assert response.status_code == 404


class TestPages:
    def test_index_renders(self, client: TestClient) -> None:
        response = client.get("/")
        assert response.status_code == 200
        assert "Условия договоров поставки" in response.text

    def test_index_shows_table_after_upload(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        response = client.get("/")
        assert "STN-101" in response.text
        assert "1 380 000" in response.text

    def test_health_reports_state(self, client: TestClient) -> None:
        response = client.get("/api/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
