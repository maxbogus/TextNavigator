"""Извлечение суммы договора.

Сумма ищется по смысловым маркерам («общая стоимость поставки составляет»),
а не «первым числом в документе». Кандидаты, найденные в соседних пунктах,
отвергаются с указанием причины:

- «авансовый платеж ... входит в общую стоимость» — часть суммы, не сумма;
- «лимит закупки по внутреннему бюджету ... не является согласованной
  стоимостью» — внутренний лимит покупателя, не цена договора.

Отклонённые кандидаты не теряются: они возвращаются вместе с причиной,
чтобы закупщик видел, откуда взялось «нет данных».
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import ClassVar

from textnavigator.application.extractors.base import BaseExtractor, Candidate
from textnavigator.domain.entities import FieldName, FieldStatus, FieldValue
from textnavigator.infrastructure.money import parse_money_with_words
from textnavigator.infrastructure.paragraphs import Clause

__all__ = ["AmountExtractor", "extract_amount"]

#: Маркеры стоимости договора в одном пункте.
_AMOUNT_MARKERS = (
    "общая стоимость поставки составляет",
    "общая стоимость договора составляет",
    "стоимость поставки составляет",
    "итоговая стоимость договора",
    "общая стоимость определяется спецификацией",
    "стоимость договора составляет",
    "цена договора составляет",
)

#: Маркеры, по которым число не является стоимостью договора.
_REJECT_MARKERS: tuple[tuple[str, str], ...] = (
    (
        "авансовый платеж",
        "авансовый платеж — часть стоимости, а не сама стоимость",
    ),
    (
        "входит в общую стоимость",
        "часть общей стоимости, а не итоговая стоимость",
    ),
    (
        "лимит закупки",
        "внутренний лимит закупки покупателя, не согласованная стоимость договора",
    ),
    (
        "не является согласованной стоимостью",
        "прямо указано, что это не согласованная стоимость договора",
    ),
    (
        "не является",
        "прямо указано, что значение не является стоимостью договора",
    ),
)

#: Число с разделителями разрядов. Точка в конце запрещена, чтобы «2.1» из
#: ссылки «Пункт 2.1 договора» не разбиралось как число.
_NUMBER_RE = re.compile(r"(?<![\d.])(\d[\d\s\u00a0]*(?:,\d{1,2})?)(?![\d.])")

#: Денежный признак: сумма без слов «рублей» в этом же пункте — не сумма.
#: Иначе «Приложение № 1» превратилось бы в стоимость 1 ₽.
_CURRENCY_MARKERS = ("руб", "₽", "р.")

#: Ссылки на пункты договора: «Пункт 2.1 договора», «п. 3.1».
#: Числа в них — номера пунктов, а не суммы.
_CLAUSE_REF_RE = re.compile(r"(?:пункт(?:а|е|ом|у|ы)?|п\.)\s*\d+(?:\.\d+)*", re.IGNORECASE)


def _strip_clause_prefix(text: str) -> str:
    """Убрать ведущий номер пункта («2.1. ») перед разбором суммы.

    Иначе номер пункта будет разобран как число и «2.1» станет суммой договора.

    Args:
        text: Текст пункта.

    Returns:
        Текст без ведущего номера пункта.
    """
    return re.sub(r"^\s*\d+(?:\.\d+)*\.?\s*", "", text)


def _strip_clause_refs(text: str) -> str:
    """Убрать ссылки на номера пунктов («Пункт 2.1 договора»).

    Число в такой ссылке — номер пункта, а не денежная величина.

    Args:
        text: Текст пункта.

    Returns:
        Текст без ссылок на номера пунктов.
    """
    return _CLAUSE_REF_RE.sub(" ", text)


def _format_money(value: Decimal) -> str:
    """Отформатировать сумму для показа: ``1 200 000 ₽``.

    Args:
        value: Сумма.

    Returns:
        Отформатированная строка.
    """
    quantized = value.quantize(Decimal("1"))
    return f"{quantized:,} ₽".replace(",", " ")


class AmountExtractor(BaseExtractor):
    """Экстрактор суммы договора."""

    field: ClassVar[FieldName] = FieldName.AMOUNT

    def collect(self, clauses: list[Clause]) -> list[Candidate]:
        """Собрать кандидатов суммы по пунктам.

        Кандидат собирается из **любого** пункта с денежным числом, а маркеры
        стоимости решают, принять его или отвергнуть. Так отклонённые значения
        (аванс, бюджетный лимит) попадают в результат с причиной, а не исчезают.

        Args:
            clauses: Пункты документа.

        Returns:
            Кандидаты суммы.
        """
        candidates: list[Candidate] = []
        for clause in clauses:
            body = _strip_clause_prefix(clause.text)
            body = _strip_clause_refs(body)
            lowered = body.lower()

            match = _NUMBER_RE.search(body)
            if match is None:
                continue

            raw_number = match.group(1).strip()
            if "№" in body and raw_number in {"1", "2", "3"}:
                # «Приложение № 1» — номер приложения, не сумма.
                continue
            if not any(marker in lowered for marker in _CURRENCY_MARKERS):
                continue

            try:
                value, words_value = parse_money_with_words(body)
            except ValueError:
                continue
            if value is None:
                continue

            reasons: list[str] = []
            has_amount_marker = any(marker in lowered for marker in _AMOUNT_MARKERS)
            for marker, reason in _REJECT_MARKERS:
                if marker in lowered:
                    reasons.append(reason)
                    break

            if not has_amount_marker and not reasons:
                reasons.append(
                    "пункт не содержит признака стоимости договора («общая стоимость поставки»)"
                )

            # Расхождение цифр и прописи — повод не доверять значению.
            if words_value is not None and words_value != value:
                reasons.append(f"цифры и пропись в тексте расходятся: {value} ≠ {words_value}")

            candidates.append(
                Candidate(
                    value=value,
                    display=_format_money(value),
                    quote=clause.text.strip(),
                    start=clause.start,
                    end=clause.end,
                    paragraph_index=clause.index,
                    confidence=1.0 if not reasons else 0.0,
                    reasons_reject=tuple(reasons),
                )
            )
        return candidates


def extract_amount(clauses: list[Clause]) -> FieldValue | None:
    """Извлечь сумму договора из абзацев.

    Args:
        clauses: Пункты документа.

    Returns:
        Значение условия «сумма договора» либо ``None``.
    """
    extractor = AmountExtractor()
    result = extractor.extract(clauses)
    if result is None:
        return None

    # «Общая стоимость определяется спецификацией» — это отсутствие значения
    # в тексте, а не ноль: возвращаем «нет данных» с объяснением.
    body = " ".join(_strip_clause_prefix(clause.text).lower() for clause in clauses)
    if "определяется спецификацией" in body:
        missing_note = (
            "стоимость определяется спецификацией (приложение № 1), "
            "которая не входит в предоставленный комплект документов"
        )
        return FieldValue(
            field=result.field,
            value=None,
            display="нет данных",
            status=FieldStatus.MISSING,
            reason=missing_note,
            rejected=result.rejected,
        )
    return result
