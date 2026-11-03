"""Извлечение срока поставки.

Срок поставки ищется в пункте, который говорит о поставке («Поставщик обязуется
поставить ... не позднее ...»). Пункты об оплате и приёмке отбрасываются:

- «Оплата оставшейся суммы производится не позднее 10.04.2026. Этот срок
  является сроком оплаты, а не поставки»;
- «Дата приемки может отличаться от даты поставки и не изменяет срок по
  пункту 3.1».
"""

from __future__ import annotations

import re
from datetime import date
from typing import ClassVar

from textnavigator.application.extractors.base import BaseExtractor, Candidate
from textnavigator.domain.entities import FieldName, FieldValue
from textnavigator.infrastructure.dates import parse_ru_dates
from textnavigator.infrastructure.paragraphs import Clause

__all__ = ["DeadlineExtractor", "extract_deadline"]

#: Маркеры срока поставки.
_DEADLINE_MARKERS = (
    "обязуется поставить",
    "обязуется осуществить поставку",
    "срок поставки —",
    "поставка должна быть осуществлена",
)

#: Маркеры, по которым дата не является сроком поставки.
_REJECT_MARKERS: tuple[tuple[str, str], ...] = (
    (
        "сроком оплаты",
        "срок оплаты, а не срок поставки",
    ),
    (
        "оплата остающейся суммы",
        "срок оплаты, а не срок поставки",
    ),
    (
        "дата приемки",
        "дата приёмки не является сроком поставки",
    ),
    (
        "не изменяет срок",
        "пункт уточняет срок, а не устанавливает новый",
    ),
)

_DATE_RE = re.compile(r"\d{1,2}\.\d{1,2}\.\d{2,4}")


#: Ссылки на номера пунктов: «Пункт 3.1 договора», «п. 3.1».
_CLAUSE_REF_RE = re.compile(r"(?:пункт(?:а|е|ом|у|ы)?|п\.)\s*\d+(?:\.\d+)*", re.IGNORECASE)


def _strip_clause_prefix(text: str) -> str:
    """Убрать ведущий номер пункта («3.1. ») перед разбором даты.

    Args:
        text: Текст пункта.

    Returns:
        Текст без ведущего номера пункта.
    """
    return re.sub(r"^\s*\d+(?:\.\d+)*\.?\s*", "", text)


def _strip_clause_refs(text: str) -> str:
    """Убрать ссылки на номера пунктов («Пункт 3.1 договора»).

    Args:
        text: Текст пункта.

    Returns:
        Текст без ссылок на номера пунктов.
    """
    return _CLAUSE_REF_RE.sub(" ", text)


#: Формулировки, после которых идёт **срок поставки**.
#:
#: Это ключевое отличие от «первой даты в пункте»: в письме «вступает в силу
#: 05.03.2026. Поставщик обязуется поставить не позднее 10.05.2026» первая
#: дата — дата вступления в силу, а не срок поставки.
_DEADLINE_CONTEXT_MARKERS = (
    "обязуется поставить",
    "обязуется осуществить поставку",
    "срок поставки",
    "поставка должна быть осуществлена",
    "поставка должна быть произведена",
    "не позднее",
    "подлежит поставке",
)

#: Формулировки, после которых дата — это НЕ срок поставки.
#:
#: Их приоритет выше: «вступает в силу 05.03.2026» — дата вступления, а
#: «оплата не позднее 10.04.2026» — срок оплаты.
_NON_DEADLINE_CONTEXT_MARKERS = (
    "вступает в силу",
    "вступление в силу",
    "заключён",
    "заключен",
    "подписан",
    "выдана",
    "получена",
    "оплата",
    "оплату",
    "приемки",
    "приёмки",
    "срок оплаты",
)


def _bind_to_deadline_marker(body: str, lowered: str) -> date | None:
    """Выбрать дату, относящуюся к маркеру срока поставки.

    В пункте может быть несколько дат, и они относятся к разным вещам:
    дата вступления в силу, дата документа и собственно срок поставки.
    Значение должно браться из даты, к которой относится маркер срока.

    Args:
        body: Текст пункта без номера пункта и ссылок на пункты.
        lowered: Текст пункта в нижнем регистре.

    Returns:
        Дата срока поставки либо ``None``, если подходящей даты нет.
    """
    matches = list(_DATE_RE.finditer(body))
    if not matches:
        return None

    for match in matches:
        prefix = lowered[: match.start()]
        # Контекст перед датой решает, что это за дата.
        if any(marker in prefix for marker in _NON_DEADLINE_CONTEXT_MARKERS):
            # Но «обязуется поставить … не позднее» сильнее: маркер срока
            # стоит ближе к дате, чем упоминание оплаты или подписания.
            context = _nearest_context(prefix)
            if context is None or context not in _DEADLINE_CONTEXT_MARKERS:
                continue
        context = _nearest_context(prefix)
        if context is not None and context not in _DEADLINE_CONTEXT_MARKERS:
            continue
        dates = parse_ru_dates(match.group(0))
        if dates:
            return dates[0]
    return None


def _nearest_context(prefix: str) -> str | None:
    """Найти ближайший по тексту контекстный маркер перед датой.

    Args:
        prefix: Текст перед датой в нижнем регистре.

    Returns:
        Найденный маркер либо ``None``, если маркеров нет.
    """
    best: tuple[int, str] | None = None
    for marker in (*_DEADLINE_CONTEXT_MARKERS, *_NON_DEADLINE_CONTEXT_MARKERS):
        position = prefix.rfind(marker)
        if position < 0:
            continue
        if best is None or position > best[0]:
            best = (position, marker)
    return best[1] if best is not None else None


class DeadlineExtractor(BaseExtractor):
    """Экстрактор срока поставки."""

    field: ClassVar[FieldName] = FieldName.DELIVERY_DEADLINE

    def collect(self, clauses: list[Clause]) -> list[Candidate]:
        """Собрать кандидатов срока поставки по пунктам.

        Кандидат собирается из **любого** пункта с датой, а маркеры поставки
        решают, принять его или отвергнуть. Так срок оплаты попадает в
        результат как отклонённый кандидат с причиной, а не исчезает.

        Args:
            clauses: Пункты документа.

        Returns:
            Кандидаты срока.
        """
        candidates: list[Candidate] = []
        for clause in clauses:
            body = _strip_clause_prefix(clause.text)
            body = _strip_clause_refs(body)
            lowered = body.lower()

            dates = parse_ru_dates(body)
            if not dates:
                continue

            has_marker = any(marker in lowered for marker in _DEADLINE_MARKERS)
            if has_marker:
                # Дата берётся из того места, к которому относится маркер
                # срока: «вступает в силу 05.03.2026 … обязуется поставить не
                # позднее 10.05.2026» — срок поставки 10.05, а не 05.03.
                bound = _bind_to_deadline_marker(body, lowered)
                if bound is None:
                    continue
                dates = [bound]
            reasons: list[str] = []
            for marker, reason in _REJECT_MARKERS:
                if marker in lowered:
                    reasons.append(reason)
                    break

            if not has_marker and not reasons:
                # Дата документа или дата вступления в силу — не кандидат на срок
                # поставки. Показывать её в «отклонённых» незачем: это шум.
                continue

            candidates.append(
                Candidate(
                    value=dates[0],
                    display=dates[0].strftime("%d.%m.%Y"),
                    quote=clause.text.strip(),
                    start=clause.start,
                    end=clause.end,
                    paragraph_index=clause.index,
                    confidence=1.0 if not reasons else 0.0,
                    reasons_reject=tuple(reasons),
                )
            )
        return candidates


def extract_deadline(clauses: list[Clause]) -> FieldValue | None:
    """Извлечь срок поставки из абзацев.

    Args:
        clauses: Пункты документа.

    Returns:
        Значение условия «срок поставки» либо ``None``.
    """
    extractor = DeadlineExtractor()
    result = extractor.extract(clauses)
    if result is None:
        return None

    return result
