"""Регрессионные тесты по дефектам, найденным сверкой с ``reqs.md``.

Каждый тест соответствует конкретному нарушению требования задания.
Тесты написаны **до** исправлений (TDD): сначала падают, потом зеленеют.

Требования, которые защищают эти тесты:

- «условия изменяет только подписанное сторонами допсоглашение, вступившее
  в силу к дате проверки. Письмо и проект показывайте отдельно»;
- «Если надежно разрешить ситуацию не удалось, явно показывать необходимость
  проверки»;
- «Нельзя заранее вшивать ответы, суммы, даты и результаты по конкретным
  именам файлов»;
- «Даты в именах файлов и дата загрузки не определяют приоритет документа».
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from textnavigator.application.classify import classify_document
from textnavigator.application.extractors.amount import extract_amount
from textnavigator.application.extractors.deadline import extract_deadline
from textnavigator.application.queries import answer_queries, answer_query
from textnavigator.application.resolve import analyze_all, resolve_all
from textnavigator.domain.entities import DocumentKind, FieldName, FieldStatus
from textnavigator.infrastructure.paragraphs import build_paragraphs, split_into_clauses

DOCS = Path(__file__).resolve().parents[1] / "docs"
CHECK_DATE = date(2026, 3, 10)

#: Базовый договор для проверок резолвера.
BASE_CONTRACT = """ДОГОВОР ПОСТАВКИ № STN-901
Дата: 05.02.2026
Статус: подписан обеими сторонами 05.02.2026.

1.1. Покупатель: ООО «СеверМет». Поставщик: ООО «Тестовый Контрагент».

2.1. Общая стоимость поставки составляет 1 000 000 рублей.

3.1. Поставщик обязуется поставить товар не позднее 15.04.2026.
"""


def _amendment(number: str, effective: str, amount: str) -> str:
    """Собрать подписанное допсоглашение с заданной датой вступления в силу."""
    return f"""ДОПОЛНИТЕЛЬНОЕ СОГЛАШЕНИЕ № {number} К ДОГОВОРУ STN-901
Дата: {effective}
Статус: подписано обеими сторонами {effective}.

1. Пункт 2.1 договора изложить в следующей редакции: «Общая стоимость поставки составляет {amount} рублей».

2. Настоящее соглашение вступает в силу {effective}.
"""


def _clauses(text: str) -> list[Any]:
    """Разбить текст на пункты."""
    return split_into_clauses(build_paragraphs(text))


def _learning_docs() -> list[tuple[str, str]]:
    """Прочитать учебный комплект как пары (имя, текст)."""
    return [(path.name, path.read_text(encoding="utf-8")) for path in sorted(DOCS.glob("*.txt"))]


class TestLetterMustNeverChangeConditions:
    """Письмо не должно менять действующие условия — даже без шапки письма.

    Найденный дефект: письмо без маркеров «От:/Кому:/Тема:» классифицировалось
    как допсоглашение и применялось к договору, меняя срок поставки.
    """

    letter_without_header = """Уведомляем вас, что дополнительное соглашение № 2
к договору STN-101 подписано обеими сторонами и вступает в силу 05.03.2026.
Пункт 3.1 договора изложить в следующей редакции: «Поставщик обязуется
поставить оборудование не позднее 10.05.2026».
"""

    def test_letter_without_header_is_not_an_amendment(self) -> None:
        meta = classify_document(self.letter_without_header, source_name="pismo.txt")
        assert meta.kind is not DocumentKind.AMENDMENT

    def test_letter_without_header_does_not_change_deadline(self) -> None:
        base = (DOCS / "01_contract.txt").read_text(encoding="utf-8")
        analysis = analyze_all(
            [("pismo.txt", self.letter_without_header), ("01_contract.txt", base)],
            check_date=CHECK_DATE,
        )
        resolution = analysis.resolutions[0]
        deadline = resolution.fields[FieldName.DELIVERY_DEADLINE]
        assert deadline.value == date(2026, 4, 15)
        assert deadline.evidence is not None
        assert deadline.evidence.filename == "01_contract.txt"

    def test_letter_without_header_is_reported_as_proposal(self) -> None:
        base = (DOCS / "01_contract.txt").read_text(encoding="utf-8")
        analysis = analyze_all(
            [("pismo.txt", self.letter_without_header), ("01_contract.txt", base)],
            check_date=CHECK_DATE,
        )
        roles = {report.filename: report.role.value for report in analysis.documents}
        assert roles["pismo.txt"] != "applied_amendment"


class TestDeadlineTakesDateBelongingToMarker:
    """Срок поставки — дата, к которой относится маркер, а не первая в пункте.

    Найденный дефект: в письме «вступает в силу 05.03.2026 … не позднее
    10.05.2026» система показывала срок поставки 05.03.2026 — дату вступления
    ДС в силу.
    """

    def test_deadline_marker_binds_to_its_own_date(self) -> None:
        text = (
            "Уведомляем вас, что соглашение вступает в силу 05.03.2026.\n"
            "Поставщик обязуется поставить оборудование не позднее 10.05.2026."
        )
        result = extract_deadline(_clauses(text))
        assert result is not None
        assert result.value == date(2026, 5, 10)

    def test_deadline_ignores_earlier_mentioned_date(self) -> None:
        text = (
            "Договор заключён 05.02.2026. "
            "Поставщик обязуется поставить товар не позднее 15.04.2026."
        )
        result = extract_deadline(_clauses(text))
        assert result is not None
        assert result.value == date(2026, 4, 15)

    def test_accepted_deadline_date_is_inside_quote(self) -> None:
        """Дата в значении обязана быть в цитате — иначе основание врёт."""
        text = (
            "Уведомляем вас, что соглашение вступает в силу 05.03.2026.\n"
            "Поставщик обязуется поставить оборудование не позднее 10.05.2026."
        )
        result = extract_deadline(_clauses(text))
        assert result is not None
        assert result.evidence is not None
        assert result.display in result.evidence.quote


class TestAmountTakesNumberBelongingToMarker:
    """Сумма — число, относящееся к маркеру стоимости, а не первое в пункте.

    Найденный дефект: «Дополнительное соглашение № 1. Общая стоимость…»
    давало 1 ₽ вместо 1 380 000 ₽.
    """

    def test_number_after_amendment_number_is_not_the_amount(self) -> None:
        text = (
            "1.2. Дополнительное соглашение № 1. "
            "Общая стоимость поставки составляет 1 380 000 рублей."
        )
        result = extract_amount(_clauses(text))
        assert result is not None
        assert result.value == Decimal("1380000")

    def test_contract_number_in_same_clause_does_not_break_amount(self) -> None:
        text = "2.1. Общая стоимость поставки по Договору № STN-901 составляет 1 200 000 рублей."
        result = extract_amount(_clauses(text))
        assert result is not None
        assert result.value == Decimal("1200000")

    def test_no_phantom_amount_is_ever_accepted(self) -> None:
        """Значение 1 ₽ из номера документа приниматься не должно."""
        text = "2.1. Общая стоимость поставки по Договору № STN-901 составляет 1 200 000 рублей."
        result = extract_amount(_clauses(text))
        assert result is not None
        assert result.value != Decimal("1")


class TestContractWithAmendmentReferenceStaysContract:
    """Договор, ссылающийся на допсоглашение, остаётся договором.

    Найденный дефект: фраза «к договору» в тексте договора переводила его в
    допсоглашение — договор выпадал из таблицы целиком.
    """

    contract_text = """ДОГОВОР ПОСТАВКИ № STN-902
Дата: 05.02.2026
Статус: подписан обеими сторонами 05.02.2026.

1.1. Покупатель: ООО «СеверМет». Поставщик: ООО «Тест».
1.2. Изменения оформляются дополнительным соглашением к договору.
2.1. Общая стоимость поставки составляет 1 000 000 рублей.
3.1. Поставщик обязуется поставить товар не позднее 15.04.2026.
"""

    def test_contract_mentioning_amendment_is_contract(self) -> None:
        meta = classify_document(self.contract_text, source_name="c.txt")
        assert meta.kind is DocumentKind.CONTRACT

    def test_contract_mentioning_amendment_produces_table_row(self) -> None:
        text = """ДОГОВОР ПОСТАВКИ № STN-903
Дата: 05.02.2026
Статус: подписан обеими сторонами 05.02.2026.

1.1. Покупатель: ООО «СеверМет». Поставщик: ООО «Тест».
1.2. Дополнительное соглашение № 1. Общая стоимость поставки составляет 1 380 000 рублей.
3.1. Поставщик обязуется поставить товар не позднее 15.04.2026.
"""
        resolutions = resolve_all([("c.txt", text)], check_date=CHECK_DATE)
        assert len(resolutions) == 1
        assert resolutions[0].contract_no == "STN-903"


class TestAmendmentOrderIsDeterministic:
    """Порядок применения ДС не зависит от порядка загрузки файлов.

    Найденный дефект: комплект из двух ДС давал разный результат в
    зависимости от того, какой файл загружен первым.
    """

    def test_latest_effective_amendment_wins_regardless_of_load_order(self) -> None:
        early = _amendment("1", "01.03.2026", "3 000 000")
        late = _amendment("2", "05.03.2026", "5 000 000")

        chronological = analyze_all(
            [("ds1.txt", early), ("ds2.txt", late), ("base.txt", BASE_CONTRACT)],
            check_date=CHECK_DATE,
        )
        reversed_order = analyze_all(
            [("ds2.txt", late), ("ds1.txt", early), ("base.txt", BASE_CONTRACT)],
            check_date=CHECK_DATE,
        )

        for analysis in (chronological, reversed_order):
            resolution = analysis.resolutions[0]
            amount = resolution.fields[FieldName.AMOUNT]
            assert amount.value == Decimal("5000000")

    def test_amendments_are_listed_by_effective_date(self) -> None:
        early = _amendment("1", "01.03.2026", "3 000 000")
        late = _amendment("2", "05.03.2026", "5 000 000")
        analysis = analyze_all(
            [("ds2.txt", late), ("ds1.txt", early), ("base.txt", BASE_CONTRACT)],
            check_date=CHECK_DATE,
        )
        dates = [item.effective_date for item in analysis.resolutions[0].amendments]
        assert dates == sorted(dates)


class TestConflictingValuesRequireReview:
    """Если два значения несовместимы — показывается необходимость проверки.

    Найденный дефект: две разные суммы в одном договоре разрешались молча,
    первое принималось как истина.
    """

    conflicting_text = """ДОГОВОР ПОСТАВКИ № STN-904
Дата: 05.02.2026
Статус: подписан обеими сторонами 05.02.2026.

1.1. Покупатель: ООО «СеверМет». Поставщик: ООО «Тест».
2.1. Общая стоимость поставки составляет 1 000 000 рублей.
2.2. Общая стоимость поставки составляет 2 000 000 рублей.
3.1. Поставщик обязуется поставить товар не позднее 15.04.2026.
"""

    def test_conflicting_amounts_require_review(self) -> None:
        resolutions = resolve_all([("c.txt", self.conflicting_text)], check_date=CHECK_DATE)
        resolution = resolutions[0]
        assert resolution.needs_review is True
        assert resolution.warnings

    def test_conflicting_amount_is_not_silently_accepted(self) -> None:
        amount = resolve_all([("c.txt", self.conflicting_text)], check_date=CHECK_DATE)[0].fields[
            FieldName.AMOUNT
        ]
        assert amount.status is not FieldStatus.ACCEPTED


class TestGenericContractNumber:
    """Номер договора не обязан быть формата ``STN-<цифры>``.

    Требование задания: «На встрече мы изменим одно поле и загрузим новый
    договор того же общего формата» — формат номера может отличаться.
    """

    generic_text = """ДОГОВОР ПОСТАВКИ № Д-2026-15
Дата: 05.02.2026
Статус: подписан обеими сторонами 05.02.2026.

1.1. Покупатель: ООО «СеверМет». Поставщик: ООО «Новый Контрагент».
2.1. Общая стоимость поставки составляет 5 400 000 рублей.
3.1. Поставщик обязуется поставить оборудование не позднее 12.06.2026.
"""

    def test_non_stn_contract_number_is_recognized(self) -> None:
        meta = classify_document(self.generic_text, source_name="new.txt")
        assert meta.contract_no is not None

    def test_non_stn_contract_produces_table_row(self) -> None:
        resolutions = resolve_all([("new.txt", self.generic_text)], check_date=CHECK_DATE)
        assert len(resolutions) == 1
        amount = resolutions[0].fields[FieldName.AMOUNT]
        assert amount.value == Decimal("5400000")


class TestEarlyDeliveryAnswerShowsAllDisagreements:
    """Ответ на четвёртый вопрос не теряет несогласованные изменения.

    Найденный дефект: предложения показывались только по договорам, чей срок
    уже наступил, — проект ДС со сроком 10.05.2026 в ответ не попадал.
    """

    def test_answer_lists_disagreements_even_when_deadline_is_later(self) -> None:
        analysis = analyze_all(_learning_docs(), check_date=CHECK_DATE)
        answers = answer_queries(analysis.resolutions)
        text = answers["early_delivery_with_disagreements"].text
        assert "10.05.2026" in text

    def test_answer_reports_disagreements_when_nothing_is_early(self) -> None:
        analysis = analyze_all(_learning_docs(), check_date=CHECK_DATE)
        answers = answer_queries(analysis.resolutions, cutoff=date(2026, 3, 1))
        text = answers["early_delivery_with_disagreements"].text
        assert "27.03.2026" in text


class TestEveryProposalInDocumentIsExtracted:
    """В документе может быть несколько предложений — показываются все.

    Найденный дефект: в проекте ДС № 2 два предложения (сумма и срок), а
    система показывала только первое.
    """

    def test_draft_amendment_yields_both_proposals(self) -> None:
        analysis = analyze_all(_learning_docs(), check_date=CHECK_DATE)
        descriptions = {p.description for p in analysis.proposals}
        assert "предлагается изменить стоимость поставки" in descriptions
        assert "предлагается изменить срок поставки" in descriptions

    def test_draft_amendment_proposal_mentions_new_deadline(self) -> None:
        analysis = analyze_all(_learning_docs(), check_date=CHECK_DATE)
        quotes = [p.evidence.quote for p in analysis.proposals if p.evidence is not None]
        assert any("10.05.2026" in quote for quote in quotes)


class TestFreeQueryKnowsPenaltyRate:
    """Свободный запрос должен знать про все поля реестра."""

    def test_penalty_rate_query_is_answered(self) -> None:
        resolutions = resolve_all(_learning_docs(), check_date=CHECK_DATE)
        answer = answer_query(resolutions, "Какова ставка неустойки по STN-101?")
        assert answer is not None
        assert "0,1%" in answer.text


@pytest.mark.parametrize(
    "text",
    [
        "Просто заметка про погоду.",
        "Записка: купить кофе.",
    ],
)
def test_unrelated_text_is_not_a_contract(text: str) -> None:
    """Случайный текст не должен превращаться в договор."""
    assert resolve_all([("note.txt", text)], check_date=CHECK_DATE) == []


class TestEveryValueHasEvidence:
    """У каждого значения должно быть основание — включая поставщика.

    Найденный дефект: поставщик извлекался из шапки документа, но без цитаты:
    в таблице он был единственным значением без проверяемого основания.
    """

    def test_supplier_has_evidence(self) -> None:
        resolutions = resolve_all(_learning_docs(), check_date=CHECK_DATE)
        supplier = resolutions[0].fields[FieldName.SUPPLIER]
        assert supplier.evidence is not None
        assert "Поставщик" in supplier.evidence.quote

    def test_supplier_evidence_names_the_source_document(self) -> None:
        """Основание поставщика указывает на файл, где он назван."""
        resolutions = resolve_all(_learning_docs(), check_date=CHECK_DATE)
        supplier = resolutions[0].fields[FieldName.SUPPLIER]
        assert supplier.evidence is not None
        assert supplier.evidence.filename
        assert "Поставщик" in supplier.evidence.quote
