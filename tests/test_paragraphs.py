"""Тесты нарезки документа на абзацы и пункты: якоря цитат должны быть точными."""

from __future__ import annotations

from pathlib import Path

from textnavigator.infrastructure.paragraphs import (
    Paragraph,
    build_paragraphs,
    normalize_for_match,
    slice_source,
)

DOCS = Path(__file__).resolve().parents[1] / "docs"


class TestBuildParagraphs:
    def test_splits_on_blank_lines(self) -> None:
        text = "Первый абзац.\n\nВторой абзац."
        paragraphs = build_paragraphs(text)
        assert len(paragraphs) == 2
        assert paragraphs[0].text == "Первый абзац."
        assert paragraphs[1].text == "Второй абзац."

    def test_keeps_offsets_pointing_into_original_text(self) -> None:
        text = "Первый абзац.\n\nВторой абзац."
        paragraphs = build_paragraphs(text)
        for paragraph in paragraphs:
            assert text[paragraph.start : paragraph.end] == paragraph.text

    def test_paragraph_indices_are_sequential(self) -> None:
        paragraphs = build_paragraphs("A.\n\nB.\n\nC.")
        assert [p.index for p in paragraphs] == [0, 1, 2]

    def test_empty_text_yields_no_paragraphs(self) -> None:
        assert build_paragraphs("") == []
        assert build_paragraphs("   \n\n  \n") == []

    def test_keeps_blank_line_inside_paragraph_as_single_block(self) -> None:
        """Пустая строка — граница абзаца; одиночные переводы строк — нет."""
        paragraphs = build_paragraphs("Строка один\nСтрока два")
        assert len(paragraphs) == 1
        assert paragraphs[0].text == "Строка один\nСтрока два"


class TestClauseNumber:
    def test_extracts_numbered_clause(self) -> None:
        paragraph = Paragraph(
            index=0, text="2.1. Общая стоимость поставки составляет 840 000 рублей", start=0, end=60
        )
        assert paragraph.clause_no == "2.1"

    def test_extracts_top_level_clause(self) -> None:
        paragraph = Paragraph(
            index=0, text="3. Настоящее соглашение вступает в силу 01.03.2026.", start=0, end=60
        )
        assert paragraph.clause_no == "3"

    def test_plain_paragraph_has_no_clause_number(self) -> None:
        paragraph = Paragraph(index=0, text="Предмет: поставка оборудования.", start=0, end=40)
        assert paragraph.clause_no is None


class TestNormalizeForMatch:
    def test_normalizes_nbsp_and_spaces(self) -> None:
        assert normalize_for_match("1\u00a0200 000") == normalize_for_match("1 200 000")

    def test_normalizes_case(self) -> None:
        assert normalize_for_match("ООО") == normalize_for_match("ооо")

    def test_normalizes_typographic_quotes(self) -> None:
        assert normalize_for_match("«Вектор»") == normalize_for_match('"Вектор"')


class TestSliceSource:
    def test_returns_exact_source_fragment(self) -> None:
        text = "Первая строка.\nВторая строка."
        assert slice_source(text, 0, 6) == "Первая"

    def test_out_of_range_raises(self) -> None:
        import pytest

        with pytest.raises(ValueError):
            slice_source("abc", 0, 99)
