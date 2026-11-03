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
