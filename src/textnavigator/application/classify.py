"""Классификация документов по их содержанию.

Требование задания: «Даты в именах файлов и дата загрузки не определяют
приоритет документа». Поэтому классификатор смотрит только на текст и
использует два правила, которые чаще всего ломают наивные реализации:

1. **Отрицание проверяется раньше утверждения.** «не подписан ни одной
   стороной» не должно превращаться в «подписан», потому что в тексте есть
   слово «подписан».
2. **Временная форма глагола решает.** «вступает в силу 01.03.2026» — это
   дата вступления, «вступят в силу только после подписания» — даты вступления
   нет вовсе.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date

from textnavigator.domain.entities import DocumentKind, DocumentMeta
from textnavigator.infrastructure.dates import parse_ru_dates

__all__ = ["classify_document"]

#: Номер договора: «STN-101».
_CONTRACT_NO_RE = re.compile(r"\b(STN-\d{1,6})\b", re.IGNORECASE)

#: Поставщик: «Поставщик: ООО «Вектор Прибор».»
_SUPPLIER_RE = re.compile(r"Поставщик\s*:\s*([^.\n]+?)\s*(?:\.|$)")

#: Покупатель: «Покупатель: ООО «СеверМет».»
_BUYER_RE = re.compile(r"Покупатель\s*:\s*([^.\n]+?)\s*(?:\.|$)")

#: Явные признаки неподписанности. Проверяются ДО признаков подписанности.
_UNSIGNED_MARKERS = (
    "не подписан",
    "не подписано",
    "не подписаны",
    "подписание не состоялось",
    "согласие не получено",
    "проект на согласовании",
    "не подписан ни одной стороной",
)

#: Явные признаки подписанности обеими сторонами.
_SIGNED_MARKERS = (
    "подписан обеими сторонами",
    "подписано обеими сторонами",
    "подписан сторонами",
    "подписано сторонами",
)

#: Признаки письма.
_LETTER_MARKERS = (
    "письмо",
    "от:",
    "кому:",
    "тема:",
    "коллеги,",
    "предлагаем перенести",
    "просим подтвердить согласие",
)

#: Дата вступления в силу: «вступает в силу 01.03.2026».
_EFFECTIVE_RE = re.compile(
    r"(?:вступает\s+в\s+силу|вступление\s+в\s+силу(?: с| от)?)\s+"
    r"(\d{1,2}\.\d{1,2}\.\d{2,4})",
    re.IGNORECASE,
)

#: Дата документа: «Дата: 05.02.2026», «Дата проекта: 06.03.2026».
_DOC_DATE_RE = re.compile(r"^Дата(?:\s+проекта)?\s*:\s*(\d{1,2}\.\d{1,2}\.\d{2,4})", re.MULTILINE)


def _contains_any(text: str, markers: tuple[str, ...]) -> bool:
    """Проверить наличие хотя бы одного маркера (без учёта регистра)."""
    lowered = text.lower()
    return any(marker in lowered for marker in markers)


def _extract_supplier(text: str) -> str | None:
    """Извлечь наименование поставщика из строки «Поставщик: ...»."""
    match = _SUPPLIER_RE.search(text)
    if match is None:
        return None
    return match.group(1).strip(" .")


def _extract_buyer(text: str) -> str | None:
    """Извлечь наименование покупателя из строки «Покупатель: ...»."""
    match = _BUYER_RE.search(text)
    if match is None:
        return None
    return match.group(1).strip(" .")


def _extract_effective_date(text: str) -> date | None:
    """Извлечь дату вступления в силу.

    Учитывается только формулировка «вступает в силу <дата>». Формулировка
    «вступят в силу только после подписания» — это обещание, а не дата.
    """
    match = _EFFECTIVE_RE.search(text)
    if match is None:
        return None
    dates = parse_ru_dates(match.group(1))
    return dates[0] if dates else None


def _extract_document_date(text: str) -> date | None:
    """Извлечь дату документа из строки «Дата: ...»."""
    match = _DOC_DATE_RE.search(text)
    if match is None:
        return None
    dates = parse_ru_dates(match.group(1))
    return dates[0] if dates else None


def _detect_kind(text: str) -> DocumentKind:
    """Определить тип документа по маркерам содержания."""
    lowered = text.lower()
    is_letter = _contains_any(text, _LETTER_MARKERS) and "поставщик:" not in lowered
    if is_letter:
        return DocumentKind.LETTER

    is_amendment = (
        "дополнительное соглашение" in lowered
        or "к договору" in lowered
        or ("пункт" in lowered and "изложить в следующей редакции" in lowered)
    )
    if is_amendment:
        return DocumentKind.AMENDMENT

    if "договор поставки" in lowered or "договор №" in lowered:
        return DocumentKind.CONTRACT

    return DocumentKind.UNKNOWN


def _detect_signed(text: str) -> bool:
    """Определить, подписан ли документ обеими сторонами.

    Порядок проверок критичен: отсутствие отрицания проверяется первым.
    """
    if _contains_any(text, _UNSIGNED_MARKERS):
        return False
    return _contains_any(text, _SIGNED_MARKERS)


def classify_document(text: str, source_name: str) -> DocumentMeta:
    """Определить тип, статус и ключевые реквизиты документа.

    Args:
        text: Полный текст документа.
        source_name: Отображаемое имя файла. На классификацию не влияет —
            используется только для показа и идентификатора.

    Returns:
        Метаданные документа.
    """
    notes: list[str] = []
    kind = _detect_kind(text)
    signed = _detect_signed(text)

    contract_match = _CONTRACT_NO_RE.search(text)
    contract_no = contract_match.group(1).upper() if contract_match else None

    supplier = _extract_supplier(text)
    buyer = _extract_buyer(text)

    effective_date = _extract_effective_date(text)
    if kind is DocumentKind.AMENDMENT and not signed and effective_date is not None:
        # Дата вступления есть, но документ не подписан — дата не применяется.
        notes.append("дата вступления в силу не применяется: документ не подписан")
        effective_date = None

    parties = tuple(part for part in (buyer, supplier) if part)

    if kind is DocumentKind.UNKNOWN:
        notes.append("не удалось определить тип документа по содержанию")
    if contract_no is None:
        notes.append("номер договора не найден в тексте")

    confidence = 1.0 if kind is not DocumentKind.UNKNOWN else 0.0
    if kind is not DocumentKind.UNKNOWN and contract_no is None:
        confidence = 0.6

    document_id = hashlib.sha256(f"{source_name}:{text}".encode()).hexdigest()[:16]

    return DocumentMeta(
        document_id=document_id,
        filename=source_name,
        kind=kind,
        signed=signed,
        contract_no=contract_no,
        supplier=supplier,
        effective_date=effective_date,
        document_date=_extract_document_date(text),
        parties=parties,
        confidence=confidence,
        notes=tuple(notes),
    )
