"""Тесты разбора русских дат: числовой формат и формат «ДД.ММ.ГГГГ»."""

from __future__ import annotations

from datetime import date

import pytest

from textnavigator.infrastructure.dates import DateParseError, parse_ru_date, parse_ru_dates


class TestParseRuDate:
    def test_parses_dotted_format(self) -> None:
        assert parse_ru_date("15.04.2026") == date(2026, 4, 15)

    def test_parses_single_digit_day_and_month(self) -> None:
        assert parse_ru_date("5.3.2026") == date(2026, 3, 5)

    def test_rejects_slash_format(self) -> None:
        """Формат 2026-04-15/2026/04/15 вне поддерживаемого: молча не угадываем."""
        with pytest.raises(DateParseError):
            parse_ru_date("2026/04/15")

    def test_rejects_impossible_day(self) -> None:
        with pytest.raises(DateParseError):
            parse_ru_date("31.02.2026")

    def test_rejects_garbage(self) -> None:
        with pytest.raises(DateParseError):
            parse_ru_date("вчера")

    def test_rejects_empty(self) -> None:
        with pytest.raises(DateParseError):
            parse_ru_date("")


class TestParseRuDates:
    def test_finds_all_dates_in_text(self) -> None:
        text = "Поставка не позднее 30.04.2026. Оплата до 10.04.2026, начало 01.03.2026."
        assert parse_ru_dates(text) == [
            date(2026, 4, 30),
            date(2026, 4, 10),
            date(2026, 3, 1),
        ]

    def test_returns_empty_when_no_dates(self) -> None:
        assert parse_ru_dates("срок не указан") == []

    def test_ignores_dotted_version_like_number(self) -> None:
        """«1.2.3» — не дата: компоненты должны быть в разумных пределах."""
        assert parse_ru_dates("версия 1.2.3 файла") == []

    def test_does_not_match_inside_longer_number(self) -> None:
        """«15.04.20261» — не дата."""
        assert parse_ru_dates("код 15.04.20261") == []
