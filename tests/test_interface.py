"""Тесты интерфейса: то, что обещает README §2 (красные — до реализации)."""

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
    return TestClient(create_app())


def _files() -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("files", (name, (DOCS / name).read_bytes(), "text/plain")) for name in DOC_NAMES]


class TestTableEvidence:
    def test_table_row_has_anchor(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        rows = {r["contract_no"]: r for r in client.get("/api/table").json()}
        assert rows["STN-101"]["amount_anchor"].startswith("/document/")

    def test_table_row_has_quote(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        rows = {r["contract_no"]: r for r in client.get("/api/table").json()}
        assert "1 380 000" in rows["STN-101"]["amount_quote"]

    def test_table_row_has_rejected_candidates(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        rows = {r["contract_no"]: r for r in client.get("/api/table").json()}
        rejected = rows["STN-102"]["rejected"]
        assert any("252 000" in item["value"] for item in rejected)

    def test_table_row_flags_review(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        rows = {r["contract_no"]: r for r in client.get("/api/table").json()}
        assert rows["STN-101"]["needs_review"] is False


class TestIndexPage:
    def test_index_links_to_document_anchor(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        text = client.get("/").text
        assert "/document/" in text

    def test_index_shows_quote(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        assert "1 380 000" in client.get("/").text

    def test_index_shows_rejected_candidates(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        text = client.get("/").text
        assert "252 000" in text
        assert "аванс" in text

    def test_index_shows_proposals_panel(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        text = client.get("/").text
        assert "Несогласованные предложения" in text
        assert "06_amendment_draft.txt" in text
        assert "05_supplier_email.txt" in text

    def test_index_shows_applied_amendment(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        assert "02_amendment_signed.txt" in client.get("/").text

    def test_index_links_to_questions_page(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        assert "/questions" in client.get("/").text


class TestReviewBadge:
    def test_badge_shown_when_review_needed(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Бейдж «нужна проверка» рисуется, когда разбор неоднозначен.

        На учебном комплекте таких случаев нет, поэтому состояние
        подставляется напрямую — иначе код ветки остался бы непроверенным.
        """
        import textnavigator.presentation.api as api_module

        original = api_module._table_rows

        def _with_review(resolutions: list[object]) -> list[object]:
            rows = original(resolutions)  # type: ignore[arg-type]
            for row in rows:
                row.needs_review = True
            return rows

        monkeypatch.setattr(api_module, "_table_rows", _with_review)
        client.post("/api/upload", files=_files())
        text = client.get("/").text
        assert "нужна проверка" in text


class TestQuestionsPage:
    def test_questions_page_renders(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        response = client.get("/questions")
        assert response.status_code == 200
        assert "STN-101" in response.text

    def test_questions_page_shows_answers(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        text = client.get("/questions").text
        assert "840 000" in text
        assert "нет данных" in text
