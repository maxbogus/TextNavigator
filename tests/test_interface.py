"""Тесты интерфейса: то, что обещает README §2 (красные — до реализации)."""

from __future__ import annotations

import re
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


#: Комплект без базовых договоров: только ДС, письмо и проект ДС.
PARTIAL_NAMES = [
    "02_amendment_signed.txt",
    "05_supplier_email.txt",
    "06_amendment_draft.txt",
]


def _partial_files() -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("files", (name, (DOCS / name).read_bytes(), "text/plain")) for name in PARTIAL_NAMES]


def _counter(text: str, label: str) -> str:
    """Значение счётчика на странице по его подписи.

    Args:
        text: HTML страницы.
        label: Подпись счётчика.

    Returns:
        Текстовое значение счётчика.
    """
    match = re.search(
        r'<span class="summary-value">([^<]*)</span>\s*'
        r'<span class="summary-label">' + re.escape(label) + r"</span>",
        text,
    )
    assert match is not None, f"счётчик {label!r} не найден на странице"
    return match.group(1)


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


class TestPenaltyColumn:
    """Колонка со ставкой неустойки видна на странице."""

    def test_index_shows_penalty_header(self, client: TestClient) -> None:
        """В таблице есть заголовок про неустойку."""
        client.post("/api/upload", files=_files())
        response = client.get("/")
        assert response.status_code == 200
        assert "Неустойка" in response.text

    def test_index_shows_penalty_value(self, client: TestClient) -> None:
        """Значение ставки видно пользователю, а не только в API."""
        client.post("/api/upload", files=_files())
        response = client.get("/")
        assert "0,1%" in response.text
        assert "0,05%" in response.text

    def test_index_shows_missing_penalty_reason(self, client: TestClient) -> None:
        """«Нет данных» по неустойке объясняет причину."""
        client.post("/api/upload", files=_files())
        response = client.get("/")
        assert "не установлена" in response.text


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

    def test_index_shows_previous_value_source(self, client: TestClient) -> None:
        """Видно, каким документом изменено значение.

        Требование задания: «Если значение изменено, должно быть понятно,
        каким документом». Поэтому в таблице показывается и прежнее
        основание — из какого документа бралась заменённая сумма.
        """
        client.post("/api/upload", files=_files())
        text = client.get("/").text
        assert "ранее действовало" in text
        assert "01_contract.txt" in text

    def test_api_table_exposes_superseded_evidence(self, client: TestClient) -> None:
        """API отдаёт прежние основания для изменённых значений."""
        client.post("/api/upload", files=_files())
        rows = client.get("/api/table").json()
        stn101 = next(row for row in rows if row["contract_no"] == "STN-101")
        assert stn101["amount_superseded"]
        assert stn101["amount_superseded"][0]["filename"] == "01_contract.txt"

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


class TestPartialUpload:
    """Частичный комплект: базовых договоров нет, но реестр обязан быть виден.

    Регрессия: ``has_data`` считался по числу договоров, поэтому при загрузке
    одних допсоглашений и письма страница показывала «Документы не загружены»
    вместо реестра — хотя все три файла были обработаны.
    """

    def test_registry_visible_without_base_contracts(self, client: TestClient) -> None:
        """Каждый загруженный файл виден, даже если нет ни одного договора."""
        client.post("/api/upload", files=_partial_files())
        text = client.get("/").text
        for name in PARTIAL_NAMES:
            assert name in text, f"файл {name} не показан в интерфейсе"

    def test_page_does_not_claim_documents_not_loaded(self, client: TestClient) -> None:
        """Страница не говорит «документы не загружены», когда они загружены."""
        client.post("/api/upload", files=_partial_files())
        text = client.get("/").text
        assert "Документы не загружены" not in text

    def test_counters_distinguish_documents_and_contracts(self, client: TestClient) -> None:
        """Счётчики показывают 3 документа и 0 строк таблицы."""
        client.post("/api/upload", files=_partial_files())
        text = client.get("/").text
        assert _counter(text, "Обработано документов") == "3"
        assert _counter(text, "Строк в таблице (договоров)") == "0"

    def test_proposal_counter_counts_proposals_without_base(self, client: TestClient) -> None:
        """Письмо и проект остаются предложениями, даже без базового договора.

        Проект ДС № 2 содержит два предложения (новая сумма и новый срок) —
        оба показываются, поэтому предложений три, а не два.
        """
        client.post("/api/upload", files=_partial_files())
        text = client.get("/").text
        assert _counter(text, "Несогласованных предложений") == "3"

    def test_page_explains_missing_base_contract(self, client: TestClient) -> None:
        """Названа причина, по которой условия не вычислены."""
        client.post("/api/upload", files=_partial_files())
        text = client.get("/").text
        assert "нет базового договора STN-101" in text

    def test_page_shows_empty_contracts_notice(self, client: TestClient) -> None:
        """Вместо таблицы договоров — объяснение, что базовых договоров нет."""
        client.post("/api/upload", files=_partial_files())
        text = client.get("/").text
        assert "Базовые договоры не найдены" in text

    def test_api_still_returns_all_document_reports(self, client: TestClient) -> None:
        """API не теряет ни одного документа — потерь нет и в JSON."""
        client.post("/api/upload", files=_partial_files())
        payload = client.get("/api/documents").json()
        assert {row["filename"] for row in payload} == set(PARTIAL_NAMES)

    def test_api_returns_proposals_without_base_contract(self, client: TestClient) -> None:
        """Предложения видны в ответе загрузки даже без базового договора."""
        payload = client.post("/api/upload", files=_partial_files()).json()
        assert {p["filename"] for p in payload["proposals"]} == {
            "05_supplier_email.txt",
            "06_amendment_draft.txt",
        }
