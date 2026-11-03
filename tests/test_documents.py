"""Тесты конвертации загруженных документов в текст.

Проверяется главное свойство: после конвертации PDF/DOCX система ведёт себя
**как с обычным TXT** — те же значения, те же цитаты, те же номера пунктов.
Если извлечённый текст отличается от исходного по структуре (например, PDF
разорвал пункт по ширине страницы), цитата перестаёт дословно совпадать с
источником — и проверяемость значений рушится.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from textnavigator.application.classify import classify_document
from textnavigator.application.extractors.amount import extract_amount
from textnavigator.application.extractors.deadline import extract_deadline
from textnavigator.application.extractors.penalty import extract_penalty
from textnavigator.infrastructure.documents import (
    DocumentFormat,
    DocumentParseError,
    convert_to_text,
    detect_format,
)
from textnavigator.infrastructure.paragraphs import build_paragraphs, split_into_clauses

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "fixtures"
TXT = Path(__file__).resolve().parents[1] / "docs" / "03_contract.txt"


def clauses_of(text: str) -> list:
    return split_into_clauses(build_paragraphs(text))


class TestDetectFormat:
    def test_detects_pdf_by_magic_bytes(self) -> None:
        """Формат определяется содержимым, а не расширением."""
        assert detect_format(b"%PDF-1.7\n...") is DocumentFormat.PDF

    def test_detects_docx_by_magic_bytes(self) -> None:
        """DOCX — это zip-архив с сигнатурой PK."""
        assert detect_format(b"PK\x03\x04rest") is DocumentFormat.DOCX

    def test_plain_text_is_txt(self) -> None:
        assert detect_format("Договор".encode()) is DocumentFormat.TXT

    def test_extension_does_not_decide(self) -> None:
        """PDF с именем «.txt» всё равно распознаётся как PDF."""
        payload = (FIXTURES / "sample_contract.pdf").read_bytes()
        assert detect_format(payload) is DocumentFormat.PDF


class TestConvertTxt:
    def test_txt_is_read_as_utf8(self) -> None:
        parsed = convert_to_text("contract.txt", TXT.read_bytes())
        assert parsed.format is DocumentFormat.TXT
        assert "STN-102" in parsed.text

    def test_non_utf8_rejected(self) -> None:
        with pytest.raises(DocumentParseError):
            convert_to_text("cp1251.txt", b"\xff\xfe\x00bad")

    def test_empty_text_is_allowed(self) -> None:
        """Пустой файл не ломает загрузку — это «нет данных», а не 500."""
        parsed = convert_to_text("empty.txt", b"")
        assert parsed.text == ""


class TestConvertPdf:
    def test_extracts_cyrillic_text(self) -> None:
        """Кириллица извлекается без потерь."""
        parsed = convert_to_text("sample.pdf", (FIXTURES / "sample_contract.pdf").read_bytes())
        assert parsed.format is DocumentFormat.PDF
        assert "Общая стоимость поставки" in parsed.text

    def test_soft_breaks_are_joined(self) -> None:
        """Пункт не разорван переносом по ширине страницы.

        Без склейки строка «включая НДС...» стала бы отдельным пунктом, и
        цитата перестала бы совпадать с исходником.
        """
        parsed = convert_to_text("sample.pdf", (FIXTURES / "sample_contract.pdf").read_bytes())
        clauses = clauses_of(parsed.text)
        numbers = [c.clause_no for c in clauses]
        assert "2.1" in numbers
        clause_21 = next(c for c in clauses if c.clause_no == "2.1")
        assert "включая НДС" in clause_21.text

    def test_classification_works_on_pdf(self) -> None:
        """PDF-текст классифицируется так же, как TXT."""
        parsed = convert_to_text("sample.pdf", (FIXTURES / "sample_contract.pdf").read_bytes())
        meta = classify_document(parsed.text, source_name="sample.pdf")
        assert meta.kind.value == "contract"
        assert meta.contract_no == "STN-102"
        assert meta.supplier == "ООО «Контур Электро»"

    def test_extracted_values_match_txt(self) -> None:
        """Из PDF извлекаются те же значения, что из TXT."""
        parsed = convert_to_text("sample.pdf", (FIXTURES / "sample_contract.pdf").read_bytes())
        clauses = clauses_of(parsed.text)

        amount = extract_amount(clauses)
        deadline = extract_deadline(clauses)
        penalty = extract_penalty(clauses)

        assert amount is not None
        assert amount.value == Decimal("840000")
        assert deadline is not None
        assert deadline.value is not None
        assert penalty is not None
        assert penalty.value == Decimal("0.05")

    def test_quote_matches_canonical_text(self) -> None:
        """Цитата дословно лежит в каноническом тексте — ось доказуемости."""
        parsed = convert_to_text("sample.pdf", (FIXTURES / "sample_contract.pdf").read_bytes())
        amount = extract_amount(clauses_of(parsed.text))
        assert amount is not None
        assert amount.evidence is not None
        assert parsed.text[amount.evidence.start : amount.evidence.end] == amount.evidence.quote

    def test_broken_pdf_rejected(self) -> None:
        """Битый PDF — понятная ошибка, а не падение с 500."""
        with pytest.raises(DocumentParseError):
            convert_to_text("broken.pdf", b"%PDF-1.4 broken content")


class TestConvertDocx:
    def test_extracts_paragraphs(self) -> None:
        parsed = convert_to_text("sample.docx", (FIXTURES / "sample_contract.docx").read_bytes())
        assert parsed.format is DocumentFormat.DOCX
        assert "840 000" in parsed.text

    def test_structure_is_preserved(self) -> None:
        """Пустые строки DOCX сохраняются: пункты не склеиваются."""
        parsed = convert_to_text("sample.docx", (FIXTURES / "sample_contract.docx").read_bytes())
        assert "\n\n" in parsed.text

    def test_extracted_values_match_txt(self) -> None:
        parsed = convert_to_text("sample.docx", (FIXTURES / "sample_contract.docx").read_bytes())
        amount = extract_amount(clauses_of(parsed.text))
        assert amount is not None
        assert amount.value == Decimal("840000")

    def test_broken_docx_rejected(self) -> None:
        with pytest.raises(DocumentParseError):
            convert_to_text("broken.docx", b"PK\x03\x04broken content")


class TestPdfAndTxtAgree:
    """PDF и TXT должны давать одинаковый результат."""

    def test_same_values(self) -> None:
        txt = convert_to_text("contract.txt", TXT.read_bytes()).text
        pdf = convert_to_text("sample.pdf", (FIXTURES / "sample_contract.pdf").read_bytes()).text

        for text in (txt, pdf):
            clauses = clauses_of(text)
            amount = extract_amount(clauses)
            assert amount is not None
            assert amount.value == Decimal("840000")

    def test_same_clause_numbers(self) -> None:
        """Номера пунктов совпадают — значит, разбивка не поехала."""
        txt = convert_to_text("contract.txt", TXT.read_bytes()).text
        pdf = convert_to_text("sample.pdf", (FIXTURES / "sample_contract.pdf").read_bytes()).text

        txt_numbers = [c.clause_no for c in clauses_of(txt)]
        pdf_numbers = [c.clause_no for c in clauses_of(pdf)]
        assert txt_numbers == pdf_numbers
