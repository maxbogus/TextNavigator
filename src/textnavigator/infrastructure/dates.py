"""Разбор дат в русскоязычных договорах.

Поддерживается числовой формат ``ДД.ММ.ГГГГ`` — тот, что встречается в
учебных документах задания. Год двузначный (``15.04.26``) трактуется как
2000-е: документы задания датированы 2026 годом, а «26» как 1926 год был бы
вряд ли уместен в договоре поставки. Если двузначный год встретится в другом
контексте — это уточняется в ``docs/ASSUMPTIONS.md``.
"""

from __future__ import annotations

import re
from datetime import date

__all__ = ["DateParseError", "parse_ru_date", "parse_ru_dates"]

#: Разделитель — точка. Два числа через дефис/слэш намеренно не поддерживаются:
#: молча разобранное «2026-04-15» из другого формата хуже явной ошибки.
#: Год требует 2 или 4 цифры, поэтому «версия 1.2.3» датой не считается.
_DATE_RE = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{2,4})(?![\d])")


class DateParseError(ValueError):
    """Строку невозможно интерпретировать как дату."""


def parse_ru_date(raw: str) -> date:
    """Разобрать одну дату формата ``ДД.ММ.ГГГГ``.

    Args:
        raw: Строка с датой.

    Returns:
        Разобранная дата.

    Raises:
        DateParseError: Формат не распознан или дата не существует.
    """
    text = raw.strip().rstrip(".,;:").strip()
    match = _DATE_RE.fullmatch(text)
    if match is None:
        raise DateParseError(f"не удалось разобрать дату: {raw!r}")
    day, month, year = (int(part) for part in match.groups())
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise DateParseError(f"дата не существует: {raw!r}") from exc


def parse_ru_dates(text: str) -> list[date]:
    """Найти все даты в тексте в порядке появления.

    Args:
        text: Текст документа.

    Returns:
        Список дат; пустой список, если дат нет.
    """
    dates: list[date] = []
    for match in _DATE_RE.finditer(text):
        day, month, year = (int(part) for part in match.groups())
        if year < 100:
            year += 2000
        try:
            dates.append(date(year, month, day))
        except ValueError:
            # Дата вида 31.02.2026 — не дата. Пропускаем, а не падаем:
            # документ должен разбираться целиком, а не по одному плохому месту.
            continue
    return dates
