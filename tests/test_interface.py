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


class TestDocumentRegistryOnPage:
    """Реестр загруженных документов виден в интерфейсе."""

    def test_all_uploaded_filenames_are_visible(self, client: TestClient) -> None:
        """Каждое загруженное имя файла встречается на странице."""
        client.post("/api/upload", files=_files())
        text = client.get("/").text
        for name in DOC_NAMES:
            assert name in text, f"файл {name} не показан в интерфейсе"

    def test_page_shows_processed_counter(self, client: TestClient) -> None:
        """Страница говорит, сколько документов обработано."""
        client.post("/api/upload", files=_files())
        text = client.get("/").text
        assert "Обработано документов" in text
        assert "6" in text

    def test_page_shows_contract_row_count(self, client: TestClient) -> None:
        """Страница различает «документы» и «строки таблицы (договоры)»."""
        client.post("/api/upload", files=_files())
        text = client.get("/").text
        assert "Строк в таблице" in text

    def test_page_explains_why_proposal_was_not_applied(self, client: TestClient) -> None:
        """Для предложения названа причина, по которой оно не применено."""
        client.post("/api/upload", files=_files())
        text = client.get("/").text
        assert "не применено" in text

    def test_page_shows_missing_value_reason(self, client: TestClient) -> None:
        """Для «нет данных» названа причина, а не пустая ячейка."""
        client.post("/api/upload", files=_files())
        text = client.get("/").text
        assert "нет данных" in text
        assert "приложение" in text.lower()

    def test_documents_endpoint_lists_every_file(self, client: TestClient) -> None:
        """API отдаёт реестр всех загруженных документов."""
        client.post("/api/upload", files=_files())
        payload = client.get("/api/documents").json()
        assert len(payload) == len(DOC_NAMES)
        assert {row["filename"] for row in payload} == set(DOC_NAMES)

    def test_documents_endpoint_exposes_reason(self, client: TestClient) -> None:
        """В API у документа есть и роль, и причина."""
        client.post("/api/upload", files=_files())
        payload = client.get("/api/documents").json()
        assert all(row["role"] for row in payload)
        assert all(row["detail"] for row in payload)


class TestReviewBlock:
    """Блок «Требует проверки» показывает причину один раз."""

    AMBIGUOUS_AMENDMENT = (
        "ДОПОЛНИТЕЛЬНОЕ СОГЛАШЕНИЕ № 1 К ДОГОВОРУ STN-101\n"
        "Статус: подписано обеими сторонами.\n"
        "1. Пункт 2.1 договора изложить в следующей редакции: "
        "«Общая стоимость поставки составляет 1 380 000 рублей».\n"
        "4. Настоящее соглашение вступает в силу с 01.03.2026."
    )

    def _upload_ambiguous(self, client: TestClient) -> None:
        base = (DOCS / "01_contract.txt").read_bytes()
        client.post(
            "/api/upload",
            files=[
                ("files", ("01_contract.txt", base, "text/plain")),
                (
                    "files",
                    (
                        "03_amendment_signed.txt",
                        self.AMBIGUOUS_AMENDMENT.encode("utf-8"),
                        "text/plain",
                    ),
                ),
            ],
        )

    def test_review_block_is_rendered(self, client: TestClient) -> None:
        """Неоднозначный документ попадает в блок «Требует проверки»."""
        self._upload_ambiguous(client)
        text = client.get("/").text
        assert "Требует проверки" in text
        assert "не удалось установить дату вступления в силу" in text

    def test_warning_is_not_duplicated(self, client: TestClient) -> None:
        """Причина показывается один раз, а не в двух блоках подряд."""
        self._upload_ambiguous(client)
        text = client.get("/").text
        marker = "не удалось установить дату вступления в силу"
        assert text.count(marker) == 1, f"причина продублирована: {text.count(marker)} раз"
