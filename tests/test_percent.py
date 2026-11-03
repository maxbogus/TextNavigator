"""Тесты разбора процентов: запятая, точка, отсутствие значения.

Проценты в договорах — не деньги: «0,1%» и «0,05%» должны различаться
точно, без округления и без двоичной погрешности ``float``.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from textnavigator.infrastructure.percent import (
    PercentParseError,
    format_percent,
    is_empty_marker,
    parse_percent,
)


class TestParsePercent:
    def test_parses_russian_decimal_comma(self) -> None:
        """«0,1%» — это ноль целых и одна десятая процента."""
        assert parse_percent("0,1%") == Decimal("0.1")

    def test_parses_dot_decimal(self) -> None:
        """Точка тоже допустима: в части документов используют её."""
        assert parse_percent("0.05%") == Decimal("0.05")

    def test_parses_space_before_sign(self) -> None:
        """Пробел перед знаком процента не мешает разбору."""
        assert parse_percent("0,05 %") == Decimal("0.05")

    def test_parses_whole_number(self) -> None:
        assert parse_percent("10%") == Decimal("10")

    def test_keeps_fraction_precision(self) -> None:
        """Две разные ставки не должны сливаться из-за округления."""
        assert parse_percent("0,1%") != parse_percent("0,05%")
        assert parse_percent("0,05%") == Decimal("0.05")

    def test_is_decimal_not_float(self) -> None:
        """Проценты считаются в Decimal: float дал бы погрешность."""
        value = parse_percent("0,1%")
        assert isinstance(value, Decimal)
        assert not isinstance(value, float)

    def test_none_means_missing(self) -> None:
        """Отсутствие значения — это ``None``, а не ноль."""
        assert parse_percent(None) is None

    @pytest.mark.parametrize(
        "marker",
        ["не установлена", "не предусмотрена", "нет данных", "—", "н/д"],
    )
    def test_empty_markers_mean_missing(self, marker: str) -> None:
        """«Не установлена» — отсутствие ставки, а не 0%."""
        assert is_empty_marker(marker)
        assert parse_percent(marker) is None

    def test_garbage_raises(self) -> None:
        """Текст без числа — ошибка разбора, а не молчаливый ноль."""
        with pytest.raises(PercentParseError):
            parse_percent("не установлена сторонами")


class TestFormatPercent:
    def test_formats_comma(self) -> None:
        assert format_percent(Decimal("0.1")) == "0,1%"

    def test_keeps_two_decimals(self) -> None:
        """«0,05%» не должно превращаться в «0,1%»."""
        assert format_percent(Decimal("0.05")) == "0,05%"

    def test_strips_trailing_zeros(self) -> None:
        assert format_percent(Decimal("10.00")) == "10%"
