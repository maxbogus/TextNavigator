"""Реестр загруженных документов: каждый файл виден, у каждого есть причина.

Требование владельца: «нужно явно в интерфейсе показывать, что документ
обработан и если по нему нет данных по каким-то причинам, то показать
причину явно в интерфейсе».

Тесты проверяют доменный слой: реестр строится для **всех** загруженных
файлов (включая те, у которых не нашлось номера договора), и для каждого
документа известно, куда он попал и почему.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from textnavigator.application.resolve import analyze_all
from textnavigator.domain.entities import DocumentRole

DOCS = Path(__file__).resolve().parents[1] / "docs"
CHECK_DATE = date(2026, 3, 10)

#: Все файлы учебного комплекта.
DOC_NAMES = (
    "01_contract.txt",
    "02_amendment_signed.txt",
    "03_contract.txt",
    "04_contract.txt",
    "05_supplier_email.txt",
    "06_amendment_draft.txt",
)


def load_all() -> list[tuple[str, str]]:
    """Прочитать все документы каталога как пары (имя, текст)."""
    return [(path.name, path.read_text(encoding="utf-8")) for path in sorted(DOCS.glob("*.txt"))]


class TestDuplicateBaseContract:
    """Два файла с одним номером договора: ни один не теряется.

    Регрессия: лишний базовый договор молча выпадал из реестра. Это
    противоречит правилу «ни один загруженный документ не теряется» и
    сценарию задания «загрузим новый договор того же общего формата».
    """

    def test_duplicate_base_is_not_lost(self) -> None:
        """Оба файла с одним номером попадают в реестр."""
        text = (DOCS / "03_contract.txt").read_text(encoding="utf-8")
        documents = [
            ("03_contract.txt", text),
            ("03_contract_copy.txt", text.replace("Предмет:", "Предмет (копия):")),
        ]
        analysis = analyze_all(documents, check_date=CHECK_DATE)

        reported = {report.filename for report in analysis.documents}
        assert reported == {"03_contract.txt", "03_contract_copy.txt"}

    def test_duplicate_base_has_explicit_reason(self) -> None:
        """Дубль помечен и объяснён: какой файл взят в расчёт."""
        text = (DOCS / "03_contract.txt").read_text(encoding="utf-8")
        documents = [
            ("03_contract.txt", text),
            ("03_contract_copy.txt", text.replace("Предмет:", "Предмет (копия):")),
        ]
        analysis = analyze_all(documents, check_date=CHECK_DATE)

        duplicate = next(
            report for report in analysis.documents if report.filename == "03_contract_copy.txt"
        )
        assert duplicate.role is DocumentRole.DUPLICATE_BASE
        assert duplicate.reason is not None
        assert "03_contract.txt" in duplicate.reason

    def test_duplicate_does_not_create_second_table_row(self) -> None:
        """Дубль не плодит вторую строку таблицы по тому же договору."""
        text = (DOCS / "03_contract.txt").read_text(encoding="utf-8")
        documents = [
            ("03_contract.txt", text),
            ("03_contract_copy.txt", text.replace("Предмет:", "Предмет (копия):")),
        ]
        analysis = analyze_all(documents, check_date=CHECK_DATE)
        assert len(analysis.resolutions) == 1


class TestDocumentRegistry:
    def test_every_uploaded_document_has_a_report(self) -> None:
        """Каждый загруженный файл присутствует в реестре — ни один не теряется."""
        analysis = analyze_all(load_all(), check_date=CHECK_DATE)
        reported = {report.filename for report in analysis.documents}
        assert reported == set(DOC_NAMES)

    def test_report_count_matches_uploaded_count(self) -> None:
        """Счётчик обработанных документов совпадает с числом загруженных файлов."""
        analysis = analyze_all(load_all(), check_date=CHECK_DATE)
        assert len(analysis.documents) == len(DOC_NAMES)

    def test_base_contract_is_reported_as_table_row(self) -> None:
        """Базовый договор виден в реестре как строка таблицы."""
        analysis = analyze_all(load_all(), check_date=CHECK_DATE)
        report = next(r for r in analysis.documents if r.filename == "01_contract.txt")
        assert report.role is DocumentRole.BASE_CONTRACT
        assert report.linked_contract_no == "STN-101"

    def test_signed_amendment_is_reported_as_applied(self) -> None:
        """Подписанное ДС отмечено как применённое к своему договору."""
        analysis = analyze_all(load_all(), check_date=CHECK_DATE)
        report = next(r for r in analysis.documents if r.filename == "02_amendment_signed.txt")
        assert report.role is DocumentRole.APPLIED_AMENDMENT
        assert report.linked_contract_no == "STN-101"
        assert "применено" in report.detail

    def test_email_is_reported_as_proposal_with_reason(self) -> None:
        """Письмо — предложение; причина неприменения названа явно."""
        analysis = analyze_all(load_all(), check_date=CHECK_DATE)
        report = next(r for r in analysis.documents if r.filename == "05_supplier_email.txt")
        assert report.role is DocumentRole.PROPOSAL
        assert report.linked_contract_no == "STN-102"
        assert report.reason is not None
        assert "не применено" in report.reason

    def test_draft_is_reported_as_proposal_with_reason(self) -> None:
        """Проект ДС — предложение; причина неприменения названа явно."""
        analysis = analyze_all(load_all(), check_date=CHECK_DATE)
        report = next(r for r in analysis.documents if r.filename == "06_amendment_draft.txt")
        assert report.role is DocumentRole.PROPOSAL
        assert report.reason is not None
        assert "не применено" in report.reason

    def test_document_without_contract_number_is_not_lost(self) -> None:
        """Документ без номера договора не исчезает молча — у него есть причина."""
        analysis = analyze_all(
            [("note.txt", "Заметка: погода хорошая.")],
            check_date=CHECK_DATE,
        )
        assert len(analysis.documents) == 1
        report = analysis.documents[0]
        assert report.role is DocumentRole.UNRECOGNIZED
        assert report.reason is not None and report.reason

    def test_contract_without_number_gets_explicit_reason(self) -> None:
        """Похожий на договор, но без номера — с явной причиной, а не молча."""
        text = (
            "ДОГОВОР ПОСТАВКИ\nСтатус: подписан обеими сторонами.\n2.1. Стоимость 500 000 рублей."
        )
        analysis = analyze_all([("contract_no_number.txt", text)], check_date=CHECK_DATE)
        report = analysis.documents[0]
        assert report.role is DocumentRole.UNLINKED
        assert "номер договора" in (report.reason or "")

    def test_every_report_has_human_readable_detail(self) -> None:
        """У каждого документа есть текстовое описание результата обработки."""
        analysis = analyze_all(load_all(), check_date=CHECK_DATE)
        for report in analysis.documents:
            assert report.detail, f"нет описания обработки для {report.filename}"

    def test_report_keeps_classification_notes(self) -> None:
        """Замечания классификатора (например, «номер не найден») доступны в отчёте."""
        text = "ДОГОВОР ПОСТАВКИ\nСтатус: подписан обеими сторонами."
        analysis = analyze_all([("x.txt", text)], check_date=CHECK_DATE)
        assert analysis.documents[0].notes


class TestAnalysisKeepsResolutions:
    def test_analysis_exposes_resolutions(self) -> None:
        """Реестр документов не меняет вычисление условий."""
        analysis = analyze_all(load_all(), check_date=CHECK_DATE)
        assert len(analysis.resolutions) == 3
        assert {r.contract_no for r in analysis.resolutions} == {
            "STN-101",
            "STN-102",
            "STN-103",
        }

    def test_resolutions_and_documents_stay_consistent(self) -> None:
        """Число договоров в таблице совпадает с числом базовых договоров в реестре."""
        analysis = analyze_all(load_all(), check_date=CHECK_DATE)
        bases = [r for r in analysis.documents if r.role is DocumentRole.BASE_CONTRACT]
        assert len(bases) == len(analysis.resolutions)


class TestAmbiguousDocument:
    """Документ с неоднозначной применимостью виден и объяснён."""

    def test_ambiguous_amendment_gets_review_role(self) -> None:
        """ДС без распознаваемой даты вступления — не «не связан», а «требует проверки»."""
        text = (
            "ДОПОЛНИТЕЛЬНОЕ СОГЛАШЕНИЕ № 1 К ДОГОВОРУ STN-101\n"
            "Статус: подписано обеими сторонами.\n"
            "1. Пункт 2.1 договора изложить в следующей редакции: "
            "«Общая стоимость поставки составляет 1 380 000 рублей».\n"
            "4. Настоящее соглашение вступает в силу с 01.03.2026."
        )
        analysis = analyze_all([("03_amendment_signed.txt", text)], check_date=CHECK_DATE)
        report = analysis.documents[0]
        assert report.role is DocumentRole.NEEDS_REVIEW
        assert report.linked_contract_no == "STN-101"
        assert report.reason is not None


class TestDocumentWithoutBaseContract:
    """Документ, чей базовый договор отсутствует в комплекте.

    Регрессия: такие документы получали роль «не связан с договором», хотя
    номер договора в тексте есть — отсутствует именно базовый договор.
    """

    def test_signed_amendment_without_base_is_marked_missing_base(self) -> None:
        """Подписанное ДС без базы — отдельная роль, а не «не связан»."""
        text = (DOCS / "02_amendment_signed.txt").read_text(encoding="utf-8")
        analysis = analyze_all([("02_amendment_signed.txt", text)], check_date=CHECK_DATE)
        report = analysis.documents[0]
        assert report.role is DocumentRole.MISSING_BASE
        assert report.linked_contract_no == "STN-101"
        assert report.reason is not None
        assert "нет базового договора STN-101" in report.reason

    def test_email_without_base_stays_proposal(self) -> None:
        """Письмо остаётся предложением, но причина дополнена отсутствием базы."""
        text = (DOCS / "05_supplier_email.txt").read_text(encoding="utf-8")
        analysis = analyze_all([("05_supplier_email.txt", text)], check_date=CHECK_DATE)
        report = analysis.documents[0]
        assert report.role is DocumentRole.PROPOSAL
        assert report.reason is not None
        assert "нет базового договора STN-102" in report.reason

    def test_draft_without_base_stays_proposal(self) -> None:
        """Проект ДС без базы — предложение с явной причиной."""
        text = (DOCS / "06_amendment_draft.txt").read_text(encoding="utf-8")
        analysis = analyze_all([("06_amendment_draft.txt", text)], check_date=CHECK_DATE)
        report = analysis.documents[0]
        assert report.role is DocumentRole.PROPOSAL
        assert report.reason is not None
        assert "нет базового договора STN-101" in report.reason

    def test_proposals_are_available_without_base_contract(self) -> None:
        """Предложения видны в API даже без базового договора."""
        from textnavigator.presentation.api import AppState, _page_context

        state = AppState()
        documents = [
            ("05_supplier_email.txt", (DOCS / "05_supplier_email.txt").read_text(encoding="utf-8")),
        ]
        state.load(documents, CHECK_DATE)
        context = _page_context(state)
        assert {p["filename"] for p in context["proposals"]} == {"05_supplier_email.txt"}

    def test_missing_base_role_has_russian_title(self) -> None:
        """У новой роли есть человекочитаемое название."""
        assert DocumentRole.MISSING_BASE.title_ru == "договор не в комплекте"
