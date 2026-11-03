"""Проценты: разбор ставок вроде «0,1%» и «0.05 %».

Проценты — **не деньги**: у них другой масштаб и другая точность, поэтому
разбираются отдельным модулем, а не через :func:`parse_money`. Денежный
парсер округляет до копеек и понимает пропись; здесь нужна точная дробная
часть и никаких округлений.

Используется ``Decimal``, а не ``float``: в претензии «0,1%» и «0,05%» —
это разные ставки, и двоичное представление не должно влиять на сравнение
с эталоном.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

__all__ = ["PercentParseError", "format_percent", "parse_percent"]

#: Число с процентом: «0,1%», «0.05 %», «10%».
#:
#: Точка в конце запрещена, чтобы номер пункта «4.1.» не читался как число.
_PERCENT_RE = re.compile(r"(?<![\d.])(\d+(?:[.,]\d+)?)\s*%")

#: Маркеры отсутствия значения: «не установлена», «не предусмотрена».
_EMPTY_MARKERS = frozenset(
    {
        "",
        "-",
        "—",
        "–",
        "нет",
        "нет данных",
        "н/д",
        "н.д.",
        "не установлена",
        "не установлен",
        "не предусмотрена",
        "не предусмотрен",
        "не определена",
        "не определен",
    }
)


class PercentParseError(ValueError):
    """Строку невозможно интерпретировать как процент."""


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


def parse_percent(raw: str | int | float | Decimal | None) -> Decimal | None:
    """Разобрать процентное значение.

    Поддерживаются ``0,1%``, ``0.05 %``, ``10%`` и пробелы перед знаком.

    Args:
        raw: Исходное значение.

    Returns:
        Процент как ``Decimal`` (0,1% → ``Decimal("0.1")``) либо ``None``,
        если это маркер отсутствия данных.

    Raises:
        PercentParseError: В строке есть текст, который не является числом.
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

    match = _PERCENT_RE.search(text)
    if match is None:
        raise PercentParseError(f"не удалось разобрать процент: {raw!r}")

    digits = match.group(1).replace(",", ".")
    try:
        return Decimal(digits)
    except InvalidOperation as exc:
        raise PercentParseError(f"не удалось разобрать процент: {raw!r}") from exc


def format_percent(value: Decimal) -> str:
    """Отформатировать процент для показа: ``0,1%``.

    Запятая — русская норма записи. Нули после запятой убираются, чтобы
    «0,05%» не превращалось в «0,050%».

    Args:
        value: Значение в процентах.

    Returns:
        Отображаемая строка.
    """
    normalized = value.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return f"{text.replace('.', ',')}%"
