"""Тесты денег: только Decimal, разбор «1 200 000», сличение с прописью."""

from __future__ import annotations

from decimal import Decimal

import pytest

from textnavigator.infrastructure.money import (
    MoneyParseError,
    is_empty_marker,
    parse_money,
    parse_money_with_words,
    parse_russian_words_to_int,
)


class TestParseMoney:
    def test_parses_space_separated_thousands(self) -> None:
        assert parse_money("1 200 000") == Decimal("1200000")

    def test_parses_with_currency_suffix(self) -> None:
        assert parse_money("840 000 рублей") == Decimal("840000")

    def test_parses_with_ruble_sign(self) -> None:
        assert parse_money("1 380 000 ₽") == Decimal("1380000")

    def test_parses_non_breakable_space(self) -> None:
        assert parse_money("1\u00a0200\u00a0000") == Decimal("1200000")

    def test_parses_plain_integer(self) -> None:
        assert parse_money("600000") == Decimal("600000")

    def test_returns_none_for_empty_marker(self) -> None:
        """«нет» — маркер отсутствия значения, а не ноль."""
        assert parse_money("нет") is None

    def test_returns_none_for_none(self) -> None:
        assert parse_money(None) is None

    def test_raises_on_non_numeric_text(self) -> None:
        with pytest.raises(MoneyParseError):
            parse_money("сто тысяч рублей")

    def test_never_returns_float(self) -> None:
        """Деньги — только Decimal: float на больших суммах теряет копейки."""
        value = parse_money("1 380 000")
        assert isinstance(value, Decimal)
        assert not isinstance(value, float)


class TestEmptyMarkers:
    @pytest.mark.parametrize("marker", ["", "нет", "нет данных", "—", "-", "не указан", "н/д"])
    def test_recognised_empty_markers(self, marker: str) -> None:
        assert is_empty_marker(marker) is True

    @pytest.mark.parametrize("value", ["0", "840 000", "12"])
    def test_non_markers(self, value: str) -> None:
        assert is_empty_marker(value) is False


class TestRussianWords:
    @pytest.mark.parametrize(
        ("words", "expected"),
        [
            ("один миллион двести тысяч", 1_200_000),
            ("один миллион триста восемьдесят тысяч", 1_380_000),
            ("восемьсот сорок тысяч", 840_000),
            ("один миллион четыреста пятьдесят тысяч", 1_450_000),
            ("ноль", 0),
        ],
    )
    def test_parses_russian_number_words(self, words: str, expected: int) -> None:
        assert parse_russian_words_to_int(words) == expected

    def test_rejects_unknown_word(self) -> None:
        with pytest.raises(MoneyParseError):
            parse_russian_words_to_int("много денег")


class TestParseMoneyWithWords:
    def test_matches_digits_and_words(self) -> None:
        """Кросс-проверка: «1 200 000 (один миллион двести тысяч)» — согласуются."""
        text = "Общая стоимость составляет 1 200 000 (один миллион двести тысяч) рублей"
        value, words_value = parse_money_with_words(text)
        assert value == Decimal("1200000")
        assert words_value == Decimal("1200000")

    def test_returns_none_when_words_absent(self) -> None:
        value, words_value = parse_money_with_words("сумма 840 000 рублей")
        assert value == Decimal("840000")
        assert words_value is None

    def test_detects_mismatch(self) -> None:
        """Расхождение цифр и прописи — это дефект, а не повод выбрать одно."""
        text = "составляет 1 200 000 (один миллион триста тысяч) рублей"
        value, words_value = parse_money_with_words(text)
        assert value == Decimal("1200000")
        assert words_value == Decimal("1300000")
        assert value != words_value
