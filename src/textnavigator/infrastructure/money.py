"""Денежные величины: только ``Decimal``, разбор «1 200 000», сличение с прописью.

Деньги в договоре — это рубли без копеек, но суммы крупные, а float на
значениях вроде 1 380 000 даёт погрешность, которую нельзя допускать в
претензии. Поэтому единственный денежный тип в проекте — ``Decimal``.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

__all__ = [
    "MoneyParseError",
    "is_empty_marker",
    "parse_money",
    "parse_money_with_words",
    "parse_russian_words_to_int",
]

#: Маркеры отсутствия значения. «нет» — это не ноль, а отсутствие сведений.
_EMPTY_MARKERS = frozenset(
    {
        "",
        "-",
        "—",
        "–",
        "нет",
        "нет данных",
        "нет данных.",
        "н/д",
        "н.д.",
        "не указан",
        "не указана",
        "не определена",
        "определяется",
        "определяется спецификацией",
    }
)

#: Суффиксы валюты, которые отбрасываем перед разбором числа.
_CURRENCY_NOISE = ("₽", "рублей", "рубля", "руб.", "руб", "р.", "RUB")

#: Число с разделителями разрядов: «1 200 000», «1 200 000,50».
_NUMBER_RE = re.compile(r"(?<![\d.])(\d[\d\s\u00a0]*(?:[.,]\d{1,2})?)(?![\d])")

_UNITS: dict[str, int] = {
    "ноль": 0,
    "один": 1,
    "одна": 1,
    "два": 2,
    "две": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
    "десять": 10,
    "одиннадцать": 11,
    "двенадцать": 12,
    "тринадцать": 13,
    "четырнадцать": 14,
    "пятнадцать": 15,
    "шестнадцать": 16,
    "семнадцать": 17,
    "восемнадцать": 18,
    "девятнадцать": 19,
    "двадцать": 20,
    "тридцать": 30,
    "сорок": 40,
    "пятьдесят": 50,
    "шестьдесят": 60,
    "семьдесят": 70,
    "восемьдесят": 80,
    "девяносто": 90,
}

_TENS: dict[str, int] = {
    "двадцать": 20,
    "тридцать": 30,
    "сорок": 40,
    "пятьдесят": 50,
    "шестьдесят": 60,
    "семьдесят": 70,
    "восемьдесят": 80,
    "девяносто": 90,
}

#: Сотни: «двести», «четыреста», «восемьсот».
_HUNDREDS: dict[str, int] = {
    "сто": 100,
    "двести": 200,
    "триста": 300,
    "четыреста": 400,
    "пятьсот": 500,
    "шестьсот": 600,
    "семьсот": 700,
    "восемьсот": 800,
    "девятьсот": 900,
}

_SCALES: dict[str, int] = {
    "тысяч": 1_000,
    "тысячи": 1_000,
    "тысяча": 1_000,
    "миллион": 1_000_000,
    "миллиона": 1_000_000,
    "миллионов": 1_000_000,
    "миллиард": 1_000_000_000,
    "миллиарда": 1_000_000_000,
    "миллиардов": 1_000_000_000,
}


class MoneyParseError(ValueError):
    """Строку невозможно интерпретировать как денежное значение."""


def is_empty_marker(raw: str | None) -> bool:
    """Проверить, что значение отсутствует (а не равно нулю).

    Args:
        raw: Исходное значение.

    Returns:
        ``True``, если это маркер отсутствия данных.
    """
    if raw is None:
        return True
    return raw.strip().lower().rstrip(".") in _EMPTY_MARKERS


def parse_money(raw: str | int | float | Decimal | None) -> Decimal | None:
    """Разобрать денежную сумму.

    Поддерживаются ``1 200 000``, ``1 200 000,50``, ``1 200 000 рублей``,
    ``1 200 000 ₽`` и неразрывные пробелы.

    Args:
        raw: Исходное значение.

    Returns:
        Сумма или ``None``, если это маркер отсутствия данных.

    Raises:
        MoneyParseError: В строке есть текст, который не является числом.
    """
    if raw is None:
        return None
    if isinstance(raw, Decimal):
        return raw
    if isinstance(raw, int):
        return Decimal(raw)
    if isinstance(raw, float):
        return Decimal(str(raw))

    text = raw.strip()
    if is_empty_marker(text):
        return None

    for noise in _CURRENCY_NOISE:
        text = text.replace(noise, " ")
    text = text.replace(" ", " ").strip()

    match = _NUMBER_RE.search(text)
    if match is None:
        raise MoneyParseError(f"не удалось разобрать сумму: {raw!r}")

    digits = re.sub(r"[\s\u00a0]", "", match.group(1)).replace(",", ".")
    try:
        return Decimal(digits)
    except InvalidOperation as exc:
        raise MoneyParseError(f"не удалось разобрать сумму: {raw!r}") from exc


def parse_russian_words_to_int(words: str) -> int:
    """Разобрать число, записанное прописью по-русски.

    Поддерживается разрядная запись до миллиардов
    («один миллион триста восемьдесят тысяч»).

    Args:
        words: Число прописью.

    Returns:
        Число.

    Raises:
        MoneyParseError: В тексте есть слово, которое не удалось разобрать.
    """
    tokens = [token for token in re.split(r"\s+", words.strip().lower()) if token]
    if not tokens:
        raise MoneyParseError("пустое выражение")

    total = 0
    current = 0
    for token in tokens:
        if token in _SCALES:
            scale = _SCALES[token]
            total += max(current, 1) * scale
            current = 0
        elif token in _HUNDREDS:
            current += _HUNDREDS[token]
        elif token in _TENS:
            current += _TENS[token]
        elif token in _UNITS:
            current += _UNITS[token]
        else:
            raise MoneyParseError(f"не удалось разобрать слово: {token!r}")
    total += current
    return total


def parse_money_with_words(text: str) -> tuple[Decimal | None, Decimal | None]:
    """Разобрать сумму и, если есть, сумму прописью — для кросс-проверки.

    Кросс-проверка нужна, чтобы поймать опечатку в сумме: в договорах сумма
    часто записана и цифрами, и прописью. Если значения расходятся — это дефект
    документа, и оба числа возвращаются наружу, чтобы показать их пользователю.

    Args:
        text: Текст, возможно содержащий сумму и её пропись в скобках.

    Returns:
        Пара ``(сумма_цифрами, сумма_прописью)``; ``None``, если не найдено.
    """
    digits_value = parse_money(text)

    words_value: Decimal | None = None
    match = re.search(r"\(([^()]*)\)", text)
    if match is not None:
        inner = match.group(1)
        if re.search(r"[А-Яа-яЁё]", inner):
            try:
                words_value = Decimal(parse_russian_words_to_int(inner))
            except MoneyParseError:
                words_value = None
    return digits_value, words_value
