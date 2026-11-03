"""Ответы на вопросы пользователя.

Четыре вопроса из задания — это не «чат с моделью», а **детерминированные
выборки** из уже вычисленных условий. Так ответ всегда воспроизводим, а его
основание (цитата) известно заранее.

Свободный текстовый запрос поддерживается в ограниченном виде: распознаются
номер договора и тип условия (сумма/срок). Произвольный диалог в объём
задания не входит, и это указано в README.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from textnavigator.domain.entities import (
    Evidence,
    FieldName,
    FieldStatus,
    Resolution,
)
from textnavigator.infrastructure.dates import parse_ru_dates

__all__ = ["Answer", "answer_queries", "answer_query"]

#: Номер договора в свободном запросе.
_CONTRACT_RE = re.compile(r"\b(STN-\d{1,6})\b", re.IGNORECASE)

#: Ключевые слова, по которым определяется запрашиваемое условие.
_AMOUNT_WORDS = ("сумм", "стоимост", "цена", "сколько стоит", "сколько заплатим")
_DEADLINE_WORDS = ("срок", "поставк", "когда", "дата поставки")
_PENALTY_WORDS = ("неустойк", "пеня", "штраф", "процент")


@dataclass(frozen=True, slots=True)
class Answer:
    """Ответ на вопрос с основанием.

    Attributes:
        key: Идентификатор вопроса.
        question: Текст вопроса.
        text: Текст ответа.
        evidence: Основания, на которых построен ответ.
        contract_no: Договор, к которому относится ответ.
    """

    key: str
    question: str
    text: str
    evidence: tuple[Evidence, ...] = ()
    contract_no: str | None = None


def _find(resolutions: list[Resolution], contract_no: str) -> Resolution | None:
    """Найти итог по номеру договора.

    Args:
        resolutions: Итоги по всем договорам.
        contract_no: Номер договора.

    Returns:
        Итог по договору либо ``None``.
    """
    for resolution in resolutions:
        if resolution.contract_no.upper() == contract_no.upper():
            return resolution
    return None


def _field_answer(
    key: str,
    question: str,
    resolution: Resolution,
    field: FieldName,
) -> Answer:
    """Собрать ответ по одному условию договора.

    Args:
        key: Идентификатор вопроса.
        question: Текст вопроса.
        resolution: Итог по договору.
        field: Запрашиваемое условие.

    Returns:
        Ответ с основанием.
    """
    value = resolution.fields.get(field)
    if value is None:
        return Answer(
            key=key,
            question=question,
            text=(
                f"По договору {resolution.contract_no} сведений по полю "
                f"«{field.title_ru}» в загруженных документах нет."
            ),
            contract_no=resolution.contract_no,
        )

    if value.status is FieldStatus.MISSING:
        text = f"По договору {resolution.contract_no}: {field.title_ru.lower()} — нет данных."
        if value.reason:
            text = f"{text} Причина: {value.reason}."
    else:
        text = f"По договору {resolution.contract_no}: {field.title_ru.lower()} — {value.display}."

    if value.evidence is not None:
        # label уже содержит имя файла — не дублируем его.
        text = f"{text}\nОснование: {value.evidence.label}."

    if value.superseded:
        previous = ", ".join(item.label for item in value.superseded)
        text = f"{text}\nРанее действовало: {previous}."

    if value.reason and value.status is not FieldStatus.MISSING:
        text = f"{text}\nИзменение: {value.reason}."

    evidence: tuple[Evidence, ...] = ()
    if value.evidence is not None:
        evidence = (value.evidence, *value.superseded)
    elif value.rejected:
        # Для «нет данных» основанием служит отклонённый кандидат: именно он
        # объясняет, почему значение не принято (например, лимит бюджета).
        evidence = tuple(candidate.evidence for candidate in value.rejected)

    return Answer(
        key=key,
        question=question,
        text=text,
        evidence=evidence,
        contract_no=resolution.contract_no,
    )


def _proposed_date(quote: str) -> str | None:
    """Найти в цитате дату, которую предлагают установить.

    В письме: «предлагаем перенести срок поставки с 20.03.2026 на 27.03.2026».
    Берётся последняя дата — та, что предложена.

    Args:
        quote: Цитата из документа с предложением.

    Returns:
        Дата в формате ``ДД.ММ.ГГГГ`` либо ``None``.
    """
    dates = parse_ru_dates(quote)
    if not dates:
        return None
    return dates[-1].strftime("%d.%m.%Y")


def _answer_early_delivery(resolutions: list[Resolution], cutoff: date) -> Answer:
    """Ответить на вопрос о поставках раньше отсечки и несогласованных изменениях.

    Args:
        resolutions: Итоги по всем договорам.
        cutoff: Отсечная дата.

    Returns:
        Ответ с основаниями.
    """
    key = "early_delivery_with_disagreements"
    question = (
        f"По каким договорам поставка запланирована раньше {cutoff:%d.%m.%Y} "
        "и есть ли несогласованные изменения срока?"
    )

    early: list[str] = []
    evidence: list[Evidence] = []
    disagreements: list[str] = []
    other_disagreements: list[str] = []
    early_contracts: set[str] = set()

    for resolution in resolutions:
        deadline = resolution.fields.get(FieldName.DELIVERY_DEADLINE)
        is_early = (
            deadline is not None and isinstance(deadline.value, date) and deadline.value < cutoff
        )
        if is_early and deadline is not None:
            early.append(f"{resolution.contract_no} — {deadline.display}")
            early_contracts.add(resolution.contract_no)
            if deadline.evidence is not None:
                evidence.append(deadline.evidence)

        # Несогласованные изменения срока показываются по **всем** договорам,
        # а не только по тем, чей срок уже наступил: вопрос спрашивает «есть ли
        # несогласованные изменения срока», и проект ДС со сроком 10.05.2026 —
        # такой же ответ, как письмо со сроком 27.03.2026.
        for proposal in resolution.proposals:
            description = proposal.description.lower()
            if "срок" not in description and "перенос" not in description:
                continue
            # Дата, которую предлагают, берётся из текста предложения: она
            # помогает закупщику сравнить «действующий срок» и «предлагаемый».
            proposed = _proposed_date(proposal.evidence.quote if proposal.evidence else "")
            detail = f"на {proposed}" if proposed else ""
            entry = f"{proposal.description} {detail} ({proposal.filename}) — {proposal.reason}"
            if resolution.contract_no in early_contracts:
                disagreements.append(f"{resolution.contract_no}: {entry}")
            else:
                other_disagreements.append(entry)
            if proposal.evidence is not None:
                evidence.append(proposal.evidence)

    if early:
        text = "Раньше отсечки поставка запланирована по договорам: " + "; ".join(early) + "."
    else:
        text = f"Ни по одному договору поставка не запланирована раньше {cutoff:%d.%m.%Y}."

    if disagreements or other_disagreements:
        text = f"{text}\nНесогласованные изменения срока: "
        parts = [*disagreements, *other_disagreements]
        text += "; ".join(parts) + "."
    else:
        text = f"{text} Несогласованных изменений срока не найдено."

    return Answer(
        key=key,
        question=question,
        text=text,
        evidence=tuple(evidence),
    )


#: Отсечная дата по умолчанию для четвёртого вопроса — 1 апреля 2026 года
#: (из текста задания), а не дата проверки 10 марта.
DEFAULT_CUTOFF = date(2026, 4, 1)


def answer_queries(
    resolutions: list[Resolution],
    cutoff: date = DEFAULT_CUTOFF,
) -> dict[str, Answer]:
    """Ответить на четыре вопроса из задания.

    Args:
        resolutions: Итоги по всем договорам.
        cutoff: Отсечная дата для четвёртого вопроса.

    Returns:
        Словарь «ключ вопроса → ответ».
    """
    answers: dict[str, Answer] = {}

    stn101 = _find(resolutions, "STN-101")
    if stn101 is not None:
        answers["deadline_stn101"] = _field_answer(
            "deadline_stn101",
            "Какой срок поставки действует по договору STN-101 на 10 марта 2026 года?",
            stn101,
            FieldName.DELIVERY_DEADLINE,
        )

    stn102 = _find(resolutions, "STN-102")
    if stn102 is not None:
        answers["amount_stn102"] = _field_answer(
            "amount_stn102",
            "Какова сумма договора STN-102?",
            stn102,
            FieldName.AMOUNT,
        )

    stn103 = _find(resolutions, "STN-103")
    if stn103 is not None:
        answers["amount_stn103"] = _field_answer(
            "amount_stn103",
            "Какова сумма договора STN-103?",
            stn103,
            FieldName.AMOUNT,
        )

    answers["early_delivery_with_disagreements"] = _answer_early_delivery(resolutions, cutoff)
    return answers


def answer_query(resolutions: list[Resolution], query: str) -> Answer | None:
    """Ответить на свободный текстовый запрос (номер договора + тип условия).

    Args:
        resolutions: Итоги по всем договорам.
        query: Текст запроса.

    Returns:
        Ответ либо ``None``, если запрос не распознан.
    """
    text = query.strip().lower()
    if not text:
        return None

    contract_match = _CONTRACT_RE.search(query)
    if contract_match is None:
        return None
    contract_no = contract_match.group(1).upper()
    resolution = _find(resolutions, contract_no)
    if resolution is None:
        return None

    field: FieldName | None = None
    if any(word in text for word in _AMOUNT_WORDS):
        field = FieldName.AMOUNT
    elif any(word in text for word in _PENALTY_WORDS):
        field = FieldName.PENALTY_RATE
    elif any(word in text for word in _DEADLINE_WORDS):
        field = FieldName.DELIVERY_DEADLINE

    if field is None:
        return None
    return _field_answer(f"query_{contract_no}_{field.value}", query, resolution, field)
