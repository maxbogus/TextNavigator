"""Извлечение ставки неустойки.

Ставка ищется в пункте о неустойке («Неустойка за просрочку поставки
составляет 0,1% ... за каждый день»). Ловушки учебных документов:

- в одном пункте **две** цифры: суточная ставка «0,1%» и лимит «не более
  10%». Лимит — не ставка: он показывается как отклонённый кандидат с
  причиной, чтобы закупщик видел, откуда взялось значение;
- «Ставка неустойки в тексте договора не установлена» — это **отсутствие**
  значения, а не ноль: поле получает статус «нет данных» с объяснением;
- «... в том числе размер неустойки, остаются без изменений» (в
  допсоглашении) — ссылка на условие базового договора, а не новое
  значение.

Как и остальные экстракторы, ставка **не угадывается**: без маркера
неустойки поле остаётся пустым.
"""

from __future__ import annotations

import re
from typing import ClassVar

from textnavigator.application.extractors.base import BaseExtractor, Candidate
from textnavigator.domain.entities import FieldName, FieldStatus, FieldValue
from textnavigator.infrastructure.paragraphs import Clause
from textnavigator.infrastructure.percent import format_percent, parse_percent

__all__ = ["PenaltyExtractor", "extract_penalty"]

#: Маркеры, по которым пункт говорит о неустойке.
_PENALTY_MARKERS = (
    "неустойк",
    "неустойка",
    "пеня",
    "штраф",
)

#: Маркеры ограничения: «но не более 10%» — это потолок, а не ставка.
_LIMIT_MARKERS = (
    "не более",
    "не больше",
    "но не превышает",
    "максимум",
)

#: Формулировки об отсутствии ставки.
_MISSING_MARKERS = (
    "не установлена",
    "не установлен",
    "не предусмотрена",
    "не предусмотрен",
    "не определена",
    "не определен",
)

#: Ссылки на то, что условие осталось прежним.
_UNCHANGED_MARKERS = (
    "остаются без изменений",
    "остается без изменений",
    "остались без изменений",
    "не изменяются",
    "не изменяется",
)

#: Процент со знаком: «0,1%», «0.05 %», «10%».
_PERCENT_RE = re.compile(r"(?<![\d.])(\d+(?:[.,]\d+)?)\s*%")

#: Номер пункта в начале текста: «4.1.».
_CLAUSE_PREFIX_RE = re.compile(r"^\s*\d+(?:\.\d+)*\.?\s*")

#: Ссылки на номера пунктов: «в пункте 2.1 договора».
_CLAUSE_REF_RE = re.compile(r"(?:пункт(?:а|е|ом|у|ы)?|п\.)\s*\d+(?:\.\d+)*", re.IGNORECASE)


def _strip_clause_prefix(text: str) -> str:
    """Убрать ведущий номер пункта («4.1. ») перед разбором процента.

    Args:
        text: Текст пункта.

    Returns:
        Текст без ведущего номера пункта.
    """
    return _CLAUSE_PREFIX_RE.sub("", text)


def _strip_clause_refs(text: str) -> str:
    """Убрать ссылки на номера пунктов («Пункт 2.1 договора»).

    Args:
        text: Текст пункта.

    Returns:
        Текст без ссылок на номера пунктов.
    """
    return _CLAUSE_REF_RE.sub(" ", text)


class PenaltyExtractor(BaseExtractor):
    """Экстрактор ставки неустойки."""

    field: ClassVar[FieldName] = FieldName.PENALTY_RATE

    def collect(self, clauses: list[Clause]) -> list[Candidate]:
        """Собрать кандидатов ставки неустойки по пунктам.

        Args:
            clauses: Пункты документа.

        Returns:
            Кандидаты ставки.
        """
        candidates: list[Candidate] = []
        for clause in clauses:
            body = _strip_clause_prefix(clause.text)
            body = _strip_clause_refs(body)
            lowered = body.lower()

            if not any(marker in lowered for marker in _PENALTY_MARKERS):
                continue

            # «Размер неустойки остаётся без изменений» — условие прежнее,
            # здесь новой ставки нет.
            if any(marker in lowered for marker in _UNCHANGED_MARKERS):
                continue

            matches = list(_PERCENT_RE.finditer(body))
            if not matches:
                continue

            # Первый процент — суточная ставка. Остальные (например, потолок
            # «не более 10%») идут отдельными кандидатами с причиной:
            # отклонённое значение показывается пользователю, а не мешает
            # принять настоящую ставку.
            for position, match in enumerate(matches):
                value = parse_percent(match.group(0))
                if value is None:
                    continue
                prefix = lowered[: match.start()]
                is_limit = any(marker in prefix for marker in _LIMIT_MARKERS)

                if position == 0:
                    candidates.append(
                        Candidate(
                            value=value,
                            display=format_percent(value),
                            quote=clause.text.strip(),
                            start=clause.start,
                            end=clause.end,
                            paragraph_index=clause.index,
                            confidence=1.0,
                        )
                    )
                    continue

                reason = (
                    f"{match.group(0).strip()} — ограничение («не более»), "
                    "а не суточная ставка неустойки"
                    if is_limit
                    else f"{match.group(0).strip()} — процент из пункта о неустойке, "
                    "но не суточная ставка"
                )
                candidates.append(
                    Candidate(
                        value=value,
                        display=format_percent(value),
                        quote=clause.text.strip(),
                        start=clause.start,
                        end=clause.end,
                        paragraph_index=clause.index,
                        confidence=0.0,
                        reasons_reject=(reason,),
                    )
                )
        return candidates


def extract_penalty(clauses: list[Clause]) -> FieldValue | None:
    """Извлечь ставку неустойки из абзацев.

    Args:
        clauses: Пункты документа.

    Returns:
        Значение условия «ставка неустойки» либо ``None``, если документ
        вообще не обсуждает неустойку.
    """
    # «Ставка неустойки в тексте договора не установлена» — ставка в
    # документе отсутствует. Это не ноль: показываем «нет данных» с
    # объяснением, чтобы значение не выглядело выдуманным. Проверка идёт
    # **до** разбора кандидатов: в таком пункте процентов вообще нет.
    body = " ".join(_strip_clause_prefix(clause.text).lower() for clause in clauses)
    if any(marker in body for marker in _MISSING_MARKERS) and any(
        marker in body for marker in _PENALTY_MARKERS
    ):
        return FieldValue(
            field=FieldName.PENALTY_RATE,
            value=None,
            display="нет данных",
            status=FieldStatus.MISSING,
            reason="ставка неустойки в тексте договора не установлена",
        )

    extractor = PenaltyExtractor()
    result = extractor.extract(clauses)
    if result is None:
        return None

    return result
