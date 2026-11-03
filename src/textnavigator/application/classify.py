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

#: Идентификатор договора: буквы, цифры, дефис и точка-разделитель.
#:
#: Точка внутри идентификатора допустима («123.45»), но дата «05.02.2026»
#: номером договора не является — это отсекается проверкой цифр и букв.
_ID_PATTERN = r"[A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9./-]{1,19}"

#: Номер договора после «№»: «ДОГОВОР ПОСТАВКИ № STN-101».
_CONTRACT_NO_RE = re.compile(rf"№\s*({_ID_PATTERN})(?![\w.-])")

#: Ссылка на договор в тексте: «к договору STN-101», «договор STN-102».
#:
#: Это самый надёжный источник: «Тема: договор STN-102» в письме — единственное
#: место, где указан номер договора.
_CONTRACT_REF_RE = re.compile(
    rf"\bдоговор(?:а|у|ом|е)?\s+({_ID_PATTERN})(?![\w.-])",
    re.IGNORECASE,
)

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

#: Признаки письма: реквизиты корреспонденции и характерные формулировки.
#:
#: Важно: это признаки **письма как вида документа**, а не упоминания слова
#: «письмо» в тексте договора («поставщик уведомил покупателя письмом»).
_LETTER_MARKERS = (
    "коллеги,",
    "предлагаем перенести",
    "просим подтвердить согласие",
    "предлагается перенести",
    "уведомляем вас",
    "сообщаем вам",
    "исходя из вашего запроса",
)

#: Реквизиты письма в начале строки: «От:», «Кому:», «Тема:».
#:
#: Проверяются именно как начало строки: строка «Поставщик: ООО ...» не
#: должна считаться реквизитом «От:».
_LETTER_HEADERS_RE = re.compile(r"^\s*(?:от|кому|тема)\s*:", re.IGNORECASE | re.MULTILINE)

#: Заголовок документа — допсоглашение. Проверяется только в заголовке:
#: упоминание соглашения в теле договора не делает договор соглашением.
_AMENDMENT_TITLE_RE = re.compile(
    r"^\s*(?:проект\s+)?дополнительн\w*\s+соглашени\w*",
    re.IGNORECASE,
)

#: Заголовок документа — базовый договор.
_CONTRACT_TITLE_RE = re.compile(r"^\s*(?:договор|контракт)\b", re.IGNORECASE)

#: Заголовок документа — письмо.
_LETTER_TITLE_RE = re.compile(
    r"^\s*(?:письмо|уведомление|исходящее)\b",
    re.IGNORECASE,
)

#: Маркеры **предложения об изменении** — документ призывает, а не фиксирует.
#:
#: Ключевой признак: документ говорит «предлагаем/предлагается изменить».
#: Такая формулировка означает, что изменение ещё не согласовано, даже если
#: в тексте есть слова «подписано обеими сторонами» (письмо может сообщать
#: о подписании ДС, но само изменение условий не содержит).
_PROPOSAL_MARKERS = (
    "предлагаем изменить",
    "предлагается изменить",
    "предлагаем перенести",
    "предлагается перенести",
    "предлагаем установить",
    "предлагается установить",
    "предлагаем пересмотреть",
    "предлагается пересмотреть",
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


def _is_contract_identifier(candidate: str) -> bool:
    """Проверить, что строка похожа на номер договора, а не на дату или слово.

    Номер договора содержит цифры. «05.02.2026» — дата, а не номер, поэтому
    идентификатор с цифрами, но без букв, отбрасывается, если рядом нет
    признаков номера договора.

    Args:
        candidate: Найденная строка.

    Returns:
        Строка пригодна как номер договора.
    """
    if not any(char.isdigit() for char in candidate):
        return False
    # Дата без букв: «05.02.2026» — это не номер договора.
    return any(char.isalpha() for char in candidate)


def _extract_contract_no(text: str) -> str | None:
    """Извлечь номер договора из текста.

    Источники по убыванию надёжности:

    1. Ссылка на договор в тексте («к договору STN-101», «договор STN-102») —
       прямое указание на договор. В «ДОПОЛНИТЕЛЬНОЕ СОГЛАШЕНИЕ № 2 к
       договору STN-101» это единственное место, где указан номер договора:
       «№ 2» — номер соглашения, а не договора.
    2. Заголовок («ДОГОВОР ПОСТАВКИ № STN-101»).
    3. Любое упоминание «№» в тексте.

    Args:
        text: Полный текст документа.

    Returns:
        Номер договора в верхнем регистре либо ``None``.
    """
    lines = _heading_lines(text)

    for pattern in (_CONTRACT_REF_RE, _CONTRACT_NO_RE):
        for found in pattern.finditer(text):
            candidate = found.group(1)
            if _is_contract_identifier(candidate):
                return candidate.upper()

    # Ссылка на договор может быть в любом регистре и с разделителем «№».
    for line in lines[:5]:
        heading_match = _CONTRACT_NO_RE.search(line)
        if heading_match is not None and _is_contract_identifier(heading_match.group(1)):
            return heading_match.group(1).upper()
    return None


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


def _heading_lines(text: str) -> list[str]:
    """Вернуть непустые строки заголовка и преамбулы документа.

    Тип документа определяется именно по ним: упоминание допсоглашения в
    теле договора («изменения оформляются дополнительным соглашением») не
    должно превращать договор в допсоглашение.

    Args:
        text: Полный текст документа.

    Returns:
        Первые непустые строки документа.
    """
    return [line for line in text.splitlines() if line.strip()]


def _detect_kind(text: str) -> DocumentKind:
    """Определить тип документа по маркерам содержания.

    Порядок проверок отражает приоритет видов документа:

    1. **Письмо** — реквизиты корреспонденции («От:/Кому:/Тема:») или
       характерная формулировка предложения. Письмо не меняет условия по
       правилу задания, поэтому оно проверяется первым.
    2. **Дополнительное соглашение** — заголовок документа, а не любое
       упоминание слова «соглашение» в тексте.
    3. **Договор** — заголовок договора или его тело.

    Args:
        text: Полный текст документа.

    Returns:
        Тип документа.
    """
    lowered = text.lower()
    lines = _heading_lines(text)

    # Письмо: реквизиты корреспонденции или характерная формулировка.
    # Проверяется первым: письмо по правилу задания не меняет условия, поэтому
    # важно не принять его за согласованное изменение.
    if _LETTER_HEADERS_RE.search(text) or _contains_any(text, _LETTER_MARKERS):
        return DocumentKind.LETTER
    if lines and _LETTER_TITLE_RE.match(lines[0]):
        return DocumentKind.LETTER

    # Дополнительное соглашение: признак в заголовке, а не в теле.
    # Упоминание соглашения в теле договора («изменения оформляются
    # дополнительным соглашением») договором не делает.
    if any(_AMENDMENT_TITLE_RE.match(line) for line in lines[:5]):
        return DocumentKind.AMENDMENT

    # Базовый договор: признак в заголовке или в тексте.
    if any(_CONTRACT_TITLE_RE.match(line) for line in lines[:5]):
        return DocumentKind.CONTRACT

    # Документ, который сам предлагает изменение условий, — это предложение
    # (письмо или проект), а не согласованное изменение. Проверяется после
    # заголовка: проект ДС называет себя «дополнительным соглашением», но
    # остаётся предложением, пока в нём есть «предлагается».
    if _contains_any(lowered, _PROPOSAL_MARKERS) and "изложить в следующей редакции" not in lowered:
        return DocumentKind.LETTER

    if "договор поставки" in lowered or "договор №" in lowered:
        return DocumentKind.CONTRACT

    # Договор, который переписывает пункты, но не назван соглашением:
    # «Пункт 2.1 договора изложить в следующей редакции» — это правка.
    if "пункт" in lowered and "изложить в следующей редакции" in lowered:
        return DocumentKind.AMENDMENT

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

    contract_no = _extract_contract_no(text)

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
