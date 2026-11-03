"""Тесты классификации документов: по содержанию, а не по имени файла."""

from __future__ import annotations

from pathlib import Path

import pytest

from textnavigator.application.classify import classify_document

DOCS = Path(__file__).resolve().parents[1] / "docs"


def load(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


class TestClassifyDocument:
    def test_signed_contract(self) -> None:
        result = classify_document(load("01_contract.txt"), source_name="любое_имя.txt")
        assert result.kind == "contract"
        assert result.signed is True
        assert result.contract_no == "STN-101"

    def test_signed_amendment(self) -> None:
        result = classify_document(load("02_amendment_signed.txt"), source_name="x.txt")
        assert result.kind == "amendment"
        assert result.signed is True
        assert result.contract_no == "STN-101"

    def test_draft_amendment_is_not_signed(self) -> None:
        result = classify_document(load("06_amendment_draft.txt"), source_name="y.txt")
        assert result.kind == "amendment"
        assert result.signed is False

    def test_email_is_letter_and_not_signed(self) -> None:
        result = classify_document(load("05_supplier_email.txt"), source_name="z.txt")
        assert result.kind == "letter"
        assert result.signed is False

    def test_contract_without_amount_is_still_contract(self) -> None:
        result = classify_document(load("04_contract.txt"), source_name="w.txt")
        assert result.kind == "contract"
        assert result.signed is True

    def test_supplier_extracted(self) -> None:
        result = classify_document(load("01_contract.txt"), source_name="q.txt")
        assert result.supplier == "ООО «Вектор Прибор»"

    def test_effective_date_parsed_for_signed_amendment(self) -> None:
        result = classify_document(load("02_amendment_signed.txt"), source_name="q.txt")
        assert result.effective_date is not None
        assert result.effective_date.isoformat() == "2026-03-01"

    def test_draft_amendment_has_no_effective_date(self) -> None:
        """«Изменения вступят в силу только после подписания» — даты вступления нет."""
        result = classify_document(load("06_amendment_draft.txt"), source_name="q.txt")
        assert result.effective_date is None

    def test_letter_has_no_effective_date(self) -> None:
        result = classify_document(load("05_supplier_email.txt"), source_name="q.txt")
        assert result.effective_date is None

    def test_source_name_does_not_change_classification(self) -> None:
        """Имя файла не должно влиять на вывод — в этом суть требования."""
        text = load("06_amendment_draft.txt")
        as_draft = classify_document(text, source_name="01_contract.txt")
        as_other = classify_document(text, source_name="zzz_final_signed.txt")
        assert as_draft.kind == as_other.kind
        assert as_draft.signed == as_other.signed is False

    def test_unknown_document_is_flagged(self) -> None:
        result = classify_document("Просто заметка про погоду.", source_name="n.txt")
        assert result.kind == "unknown"
        assert result.signed is False

    @pytest.mark.parametrize(
        "name",
        ["01_contract.txt", "02_amendment_signed.txt", "03_contract.txt", "04_contract.txt"],
    )
    def test_contract_numbers_detected(self, name: str) -> None:
        result = classify_document(load(name), source_name="x.txt")
        assert result.contract_no is not None
        assert result.contract_no.startswith("STN-")
