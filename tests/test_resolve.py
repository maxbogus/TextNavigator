"""Тесты резолвера: применение только подписанных и вступивших в силу ДС.

Ключевое требование задания: «условия изменяет только подписанное сторонами
допсоглашение, вступившее в силу к дате проверки. Письмо и проект показывайте
отдельно как сведения для проверки».
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from textnavigator.application.resolve import resolve_all
from textnavigator.domain.entities import Applicability, FieldName, FieldStatus

DOCS = Path(__file__).resolve().parents[1] / "docs"
CHECK_DATE = date(2026, 3, 10)


def load_all() -> list[tuple[str, str]]:
    """Прочитать все документы каталога как пары (имя, текст)."""
    return [(path.name, path.read_text(encoding="utf-8")) for path in sorted(DOCS.glob("*.txt"))]


class TestResolveAll:
    def test_finds_three_contracts(self) -> None:
        resolutions = resolve_all(load_all(), check_date=CHECK_DATE)
        assert len(resolutions) == 3
        assert {r.contract_no for r in resolutions} == {"STN-101", "STN-102", "STN-103"}

    def test_stn_101_uses_signed_amendment(self) -> None:
        resolutions = {r.contract_no: r for r in resolve_all(load_all(), check_date=CHECK_DATE)}
        stn101 = resolutions["STN-101"]
        amount = stn101.fields[FieldName.AMOUNT]
        assert amount.value == Decimal("1380000")
        assert amount.status is FieldStatus.ACCEPTED

    def test_stn_101_deadline_comes_from_amendment(self) -> None:
        resolutions = {r.contract_no: r for r in resolve_all(load_all(), check_date=CHECK_DATE)}
        deadline = resolutions["STN-101"].fields[FieldName.DELIVERY_DEADLINE]
        assert deadline.value == date(2026, 4, 30)

    def test_stn_101_amendment_is_listed_as_applied(self) -> None:
        resolutions = {r.contract_no: r for r in resolve_all(load_all(), check_date=CHECK_DATE)}
        stn101 = resolutions["STN-101"]
        assert len(stn101.amendments) == 1
        assert stn101.amendments[0].filename == "02_amendment_signed.txt"

    def test_stn_102_amount_is_contract_value_not_advance(self) -> None:
        resolutions = {r.contract_no: r for r in resolve_all(load_all(), check_date=CHECK_DATE)}
        amount = resolutions["STN-102"].fields[FieldName.AMOUNT]
        assert amount.value == Decimal("840000")

    def test_stn_102_deadline_is_delivery_not_payment(self) -> None:
        resolutions = {r.contract_no: r for r in resolve_all(load_all(), check_date=CHECK_DATE)}
        deadline = resolutions["STN-102"].fields[FieldName.DELIVERY_DEADLINE]
        assert deadline.value == date(2026, 3, 20)

    def test_stn_103_amount_is_missing_not_guessed(self) -> None:
        resolutions = {r.contract_no: r for r in resolve_all(load_all(), check_date=CHECK_DATE)}
        amount = resolutions["STN-103"].fields[FieldName.AMOUNT]
        assert amount.value is None
        assert amount.status is FieldStatus.MISSING
        assert amount.display == "нет данных"

    def test_stn_103_deadline_present(self) -> None:
        resolutions = {r.contract_no: r for r in resolve_all(load_all(), check_date=CHECK_DATE)}
        deadline = resolutions["STN-103"].fields[FieldName.DELIVERY_DEADLINE]
        assert deadline.value == date(2026, 4, 30)

    def test_supplier_extracted(self) -> None:
        resolutions = {r.contract_no: r for r in resolve_all(load_all(), check_date=CHECK_DATE)}
        assert resolutions["STN-101"].supplier == "ООО «Вектор Прибор»"
        assert resolutions["STN-102"].supplier == "ООО «Контур Электро»"

    def test_draft_amendment_becomes_proposal_not_applied(self) -> None:
        """Проект ДС №2 показывается отдельно и НЕ меняет действующие условия."""
        resolutions = {r.contract_no: r for r in resolve_all(load_all(), check_date=CHECK_DATE)}
        stn101 = resolutions["STN-101"]
        assert stn101.fields[FieldName.AMOUNT].value == Decimal("1380000")
        proposal_files = {p.filename for p in stn101.proposals}
        assert "06_amendment_draft.txt" in proposal_files
        for proposal in stn101.proposals:
            assert proposal.applicability is Applicability.DOES_NOT_APPLY

    def test_supplier_email_becomes_proposal_not_applied(self) -> None:
        """Письмо с предложением переноса — сведения для проверки, не изменение."""
        resolutions = {r.contract_no: r for r in resolve_all(load_all(), check_date=CHECK_DATE)}
        stn102 = resolutions["STN-102"]
        assert stn102.fields[FieldName.DELIVERY_DEADLINE].value == date(2026, 3, 20)
        proposal_files = {p.filename for p in stn102.proposals}
        assert "05_supplier_email.txt" in proposal_files

    def test_no_unsigned_document_is_applied(self) -> None:
        """Ни один неподписанный документ не должен изменить условия."""
        resolutions = resolve_all(load_all(), check_date=CHECK_DATE)
        for resolution in resolutions:
            for amendment in resolution.amendments:
                assert amendment.signed is True
                assert amendment.effective_date is not None
                assert amendment.effective_date <= CHECK_DATE

    def test_superseded_value_kept_for_traceability(self) -> None:
        """Прежнее значение 1 200 000 остаётся видимым: видно, что было изменено."""
        resolutions = {r.contract_no: r for r in resolve_all(load_all(), check_date=CHECK_DATE)}
        amount = resolutions["STN-101"].fields[FieldName.AMOUNT]
        assert len(amount.superseded) >= 1

    def test_check_date_matters(self) -> None:
        """До даты вступления ДС в силу действует исходная сумма договора."""
        early = {r.contract_no: r for r in resolve_all(load_all(), check_date=date(2026, 2, 15))}
        assert early["STN-101"].fields[FieldName.AMOUNT].value == Decimal("1200000")

    def test_empty_input_returns_nothing(self) -> None:
        assert resolve_all([], check_date=CHECK_DATE) == []

    def test_document_without_contract_number_is_not_a_contract_row(self) -> None:
        resolutions = resolve_all([("note.txt", "Заметка: погода хорошая.")], check_date=CHECK_DATE)
        assert resolutions == []
