"""Тесты извлечения срока поставки: главное — не спутать срок оплаты.

Ловушка: «3.2. Оплата оставшейся суммы производится не позднее 10.04.2026.
Этот срок является сроком оплаты, а не поставки» — первая дата после
«не позднее» принадлежит пункту об оплате, а не о поставке.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from textnavigator.application.extractors.deadline import extract_deadline
from textnavigator.domain.entities import FieldStatus
from textnavigator.infrastructure.paragraphs import build_paragraphs, split_into_clauses

DOCS = Path(__file__).resolve().parents[2] / "docs"


def clauses_of(name: str) -> list:
    return split_into_clauses(build_paragraphs((DOCS / name).read_text(encoding="utf-8")))


class TestExtractDeadline:
    def test_finds_delivery_deadline(self) -> None:
        result = extract_deadline(clauses_of("01_contract.txt"))
        assert result is not None
        assert result.value == date(2026, 4, 15)
        assert result.status is FieldStatus.ACCEPTED
        assert result.evidence is not None
        assert "15.04.2026" in result.evidence.quote

    def test_rejects_payment_deadline(self) -> None:
        """Срок оплаты 10.04.2026 не должен стать сроком поставки."""
        result = extract_deadline(clauses_of("03_contract.txt"))
        assert result is not None
        assert result.value == date(2026, 3, 20)
        rejected_values = {candidate.value for candidate in result.rejected}
        assert any("10.04.2026" in value for value in rejected_values)

    def test_evidence_points_to_clause_3_1(self) -> None:
        result = extract_deadline(clauses_of("01_contract.txt"))
        assert result is not None
        assert result.evidence is not None
        assert result.evidence.clause_no == "3.1"

    def test_acceptance_date_note_does_not_break(self) -> None:
        """Пункт «Дата приемки ... не изменяет срок по пункту 3.1» — не новый срок."""
        result = extract_deadline(clauses_of("01_contract.txt"))
        assert result is not None
        assert result.value == date(2026, 4, 15)

    def test_contract_without_deadline_returns_none(self) -> None:
        assert extract_deadline([]) is None

    def test_no_deadline_in_text_returns_none(self) -> None:
        result = extract_deadline(
            split_into_clauses(build_paragraphs("Срок поставки не определен."))
        )
        assert result is None
