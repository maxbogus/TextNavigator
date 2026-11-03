"""Тесты извлечения суммы договора: главное — отсечение не-стоимостей.

Ключевые ловушки учебных документов:
- «Авансовый платеж составляет 252 000 рублей **и входит в общую стоимость**»
  — аванс не является стоимостью договора;
- «Лимит закупки по внутреннему бюджету — 600 000 рублей. **Этот лимит не
  является** согласованной стоимостью договора» — бюджетный лимит не цена.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from textnavigator.application.extractors.amount import extract_amount
from textnavigator.domain.entities import FieldStatus
from textnavigator.infrastructure.paragraphs import build_paragraphs, split_into_clauses

DOCS = Path(__file__).resolve().parents[2] / "docs"


def clauses_of(name: str) -> list:
    text = (DOCS / name).read_text(encoding="utf-8")
    return split_into_clauses(build_paragraphs(text))


class TestExtractAmount:
    def test_finds_total_cost_in_contract(self) -> None:
        result = extract_amount(clauses_of("01_contract.txt"))
        assert result is not None
        assert result.value == Decimal("1200000")
        assert result.status is FieldStatus.ACCEPTED
        assert result.evidence is not None
        assert "1 200 000" in result.evidence.quote

    def test_rejects_advance_payment(self) -> None:
        """Аванс 252 000 не должен стать стоимостью — но должен быть виден как отклонённый."""
        result = extract_amount(clauses_of("03_contract.txt"))
        assert result is not None
        assert result.value == Decimal("840000")
        rejected_values = {candidate.value for candidate in result.rejected}
        assert any("252 000" in value for value in rejected_values)

    def test_rejects_budget_limit(self) -> None:
        """Лимит бюджета 600 000 — не стоимость; в документе стоимости нет вовсе."""
        result = extract_amount(clauses_of("04_contract.txt"))
        assert result is not None
        assert result.value is None
        assert result.status is FieldStatus.MISSING
        assert result.reason is not None
        rejected_values = {candidate.value for candidate in result.rejected}
        assert any("600 000" in value for value in rejected_values)

    def test_missing_amount_has_reason_mentioning_appendix(self) -> None:
        """«Нет данных» должно объяснять почему: стоимость в отсутствующем приложении."""
        result = extract_amount(clauses_of("04_contract.txt"))
        assert result is not None
        assert result.reason is not None
        assert "прилож" in result.reason.lower()

    def test_evidence_points_to_clause_2_1(self) -> None:
        result = extract_amount(clauses_of("01_contract.txt"))
        assert result is not None
        assert result.evidence is not None
        assert result.evidence.clause_no == "2.1"

    def test_digits_and_words_cross_checked(self) -> None:
        """Цифры и пропись сходятся — расхождения быть не должно."""
        result = extract_amount(clauses_of("01_contract.txt"))
        assert result is not None
        assert result.reason is None or "расхожд" not in result.reason.lower()

    def test_no_amount_returns_none(self) -> None:
        assert extract_amount([]) is None

    def test_amount_is_decimal_not_float(self) -> None:
        result = extract_amount(clauses_of("03_contract.txt"))
        assert result is not None
        assert isinstance(result.value, Decimal)
        assert not isinstance(result.value, float)


class TestAmountNotFromPaymentTerms:
    @pytest.mark.parametrize(
        "text",
        [
            "2.2. Оплата производится в течение 20 календарных дней после приемки оборудования.",
            "3.2. Оплата оставшейся суммы производится не позднее 10.04.2026.",
        ],
    )
    def test_payment_terms_do_not_produce_amount(self, text: str) -> None:
        result = extract_amount(split_into_clauses(build_paragraphs(text)))
        assert result is None or result.value is None
