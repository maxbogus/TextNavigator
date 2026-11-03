"""Резолвер: вычисление действующих условий договора на дату проверки.

Это самый важный модуль проекта. Здесь решается правило из задания:

    «условия изменяет только подписанное сторонами допсоглашение, вступившее
    в силу к дате проверки. Письмо и проект показывайте отдельно как сведения
    для проверки».

Порядок работы:

1. Документы классифицируются по содержанию (``classify.py``).
2. Базовые договоры группируются по номеру договора.
3. Дополнительные соглашения привязываются к договору и проверяются на
   применимость: подписаны обеими сторонами **и** дата вступления в силу не
   позже даты проверки.
4. Применённые ДС перекрывают значения полей **по номеру пункта**: «Пункт 2.1
   договора изложить в следующей редакции» — это замена значения пункта 2.1.
5. Неприменённые документы (проекты, письма) попадают в список предложений и
   **не влияют** на действующие значения.

Таким образом, модель (даже если она подключена) никогда не участвует в
выборе того, какой документ является действующим: авторитет документа
определяется правилами до извлечения.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from textnavigator.application.classify import classify_document
from textnavigator.application.extractors.amount import extract_amount
from textnavigator.application.extractors.deadline import extract_deadline
from textnavigator.domain.entities import (
    Applicability,
    DocumentKind,
    DocumentMeta,
    Evidence,
    FieldName,
    FieldStatus,
    FieldValue,
    Proposal,
    RejectedCandidate,
    Resolution,
)
from textnavigator.infrastructure.llm import LLMClient
from textnavigator.infrastructure.paragraphs import (
    Clause,
    build_paragraphs,
    split_into_clauses,
)

__all__ = ["LoadedDocument", "resolve_all", "resolve_contract"]

#: Ссылка на пункт базового договора: «Пункт 2.1 договора изложить ...».
_CLAUSE_REF_RE = re.compile(r"пункт(?:а|е|ом|у|ы)?\s+(\d+(?:\.\d+)*)", re.IGNORECASE)

#: Маркеры **самого предложения** — по ним выбирается цитата предложения.
#:
#: Важно: маркеры должны быть достаточно длинными. Голое «предлагаем» нельзя —
#: оно является подстрокой слова «предлагаемом» в заголовке письма
#: («ПИСЬМО ПОСТАВЩИКА О ПРЕДЛАГАЕМОМ ПЕРЕНОСЕ»), и цитата предложения
#: тогда указывала бы на шапку письма, а не на само предложение.
_PROPOSAL_CLAUSE_MARKERS = (
    "предлагаем перенести",
    "предлагается перенести",
    "предлагается изменить",
    "предлагаем изменить",
    "предлагается установить",
)

#: Поля, которые модель может дополнить, если правила их не нашли.
#:
#: Поставщик сюда не входит: он извлекается из шапки документа, а не из
#: условий, — подменять его догадкой модели нельзя.
_LLM_FALLBACK_FIELDS = (FieldName.AMOUNT, FieldName.DELIVERY_DEADLINE)


@dataclass(slots=True)
class LoadedDocument:
    """Загруженный документ: метаданные, текст и пункты.

    Attributes:
        meta: Метаданные, определённые по содержанию.
        text: Полный текст документа.
        clauses: Пункты документа.
    """

    meta: DocumentMeta
    text: str
    clauses: list[Clause]


def _load(documents: list[tuple[str, str]]) -> list[LoadedDocument]:
    """Классифицировать документы и разбить их на пункты.

    Args:
        documents: Пары (имя файла, текст).

    Returns:
        Список загруженных документов.
    """
    loaded: list[LoadedDocument] = []
    for filename, text in documents:
        meta = classify_document(text, source_name=filename)
        clauses = split_into_clauses(build_paragraphs(text))
        loaded.append(LoadedDocument(meta=meta, text=text, clauses=clauses))
    return loaded


def _rebind_evidence(evidence: Evidence, document: LoadedDocument) -> Evidence:
    """Дополнить основание сведениями о документе-источнике.

    Args:
        evidence: Основание без реквизитов документа.
        document: Документ-источник.

    Returns:
        Основание с заполненными реквизитами.
    """
    return Evidence(
        document_id=document.meta.document_id,
        filename=document.meta.filename,
        paragraph_index=evidence.paragraph_index,
        clause_no=evidence.clause_no,
        quote=evidence.quote,
        start=evidence.start,
        end=evidence.end,
    )


def _with_document(value: FieldValue, document: LoadedDocument) -> FieldValue:
    """Дополнить значение сведениями о документе-источнике.

    Args:
        value: Извлечённое значение.
        document: Документ-источник.

    Returns:
        Значение с заполненными реквизитами основания.
    """
    evidence = value.evidence
    if evidence is not None:
        evidence = _rebind_evidence(evidence, document)
    rejected = tuple(
        RejectedCandidate(
            value=candidate.value,
            reason=candidate.reason,
            evidence=_rebind_evidence(candidate.evidence, document),
        )
        for candidate in value.rejected
    )
    return FieldValue(
        field=value.field,
        value=value.value,
        display=value.display,
        status=value.status,
        evidence=evidence,
        reason=value.reason,
        superseded=value.superseded,
        rejected=rejected,
        method=value.method,
    )


def _extract_fields(
    document: LoadedDocument,
    llm_client: LLMClient | None = None,
) -> dict[FieldName, FieldValue]:
    """Извлечь условия из документа.

    Args:
        document: Загруженный документ.
        llm_client: Клиент LLM для fallback на пропущенные поля (необязательно).

    Returns:
        Словарь «условие → значение».
    """
    fields: dict[FieldName, FieldValue] = {}

    amount = extract_amount(document.clauses)
    if amount is not None:
        fields[FieldName.AMOUNT] = _with_document(amount, document)

    deadline = extract_deadline(document.clauses)
    if deadline is not None:
        fields[FieldName.DELIVERY_DEADLINE] = _with_document(deadline, document)

    if document.meta.supplier:
        fields[FieldName.SUPPLIER] = FieldValue(
            field=FieldName.SUPPLIER,
            value=document.meta.supplier,
            display=document.meta.supplier,
            status=FieldStatus.ACCEPTED,
            evidence=None,
        )

    if llm_client is not None and llm_client.enabled:
        _fill_missing_with_llm(fields, document, llm_client)
    return fields


def _fill_missing_with_llm(
    fields: dict[FieldName, FieldValue],
    document: LoadedDocument,
    llm_client: LLMClient,
) -> None:
    """Дополнить пропущенные поля предложениями модели.

    Ключевое ограничение: модель вызывается **только** для полей, которые
    правила не нашли (или нашли пустыми). Действующие значения она не может
    изменить. Кроме того, модель получает по одному пункту за раз и не видит
    ни проектов, ни писем — авторитет документа определён до извлечения.

    Args:
        fields: Извлечённые условия (изменяются на месте).
        document: Загруженный документ.
        llm_client: Клиент LLM.
    """
    missing = [
        field_name
        for field_name in _LLM_FALLBACK_FIELDS
        if (value := fields.get(field_name)) is None or value.status is FieldStatus.MISSING
    ]
    if not missing:
        return

    for field_name in missing:
        for clause in document.clauses:
            suggestion = llm_client.suggest(clause.text, field_name.title_ru)
            if suggestion is None:
                continue
            if not llm_client.verify(suggestion, clause.text, field_name.value):
                continue
            evidence = _rebind_evidence(
                Evidence(
                    document_id="",
                    filename="",
                    paragraph_index=clause.index,
                    clause_no=clause.clause_no,
                    quote=suggestion.quote,
                    start=clause.start,
                    end=clause.end,
                ),
                document,
            )
            fields[field_name] = FieldValue(
                field=field_name,
                value=suggestion.value,
                display=suggestion.value,
                status=FieldStatus.REVIEW,
                evidence=evidence,
                reason=(
                    "значение предложено локальной моделью и подтверждено цитатой; "
                    "требуется проверка человеком"
                ),
                method="llm",
            )
            break


def _amendment_clause_refs(document: LoadedDocument) -> set[str]:
    """Номера пунктов базового договора, которые переписывает допсоглашение.

    Допсоглашение переписывает конкретные пункты: «Пункт 2.1 договора изложить
    в следующей редакции». По этому номеру резолвер понимает, какое именно
    условие заменяется, — не по совпадению текста и не по порядку.

    Args:
        document: Дополнительное соглашение.

    Returns:
        Множество номеров пунктов.
    """
    refs: set[str] = set()
    for clause in document.clauses:
        match = _CLAUSE_REF_RE.search(clause.text)
        if match is not None:
            refs.add(match.group(1))
    return refs


def _amendment_applicability(
    document: LoadedDocument, check_date: date
) -> tuple[Applicability, str]:
    """Определить, применяется ли допсоглашение на дату проверки.

    Args:
        document: Документ-кандидат на изменение условий.
        check_date: Дата проверки.

    Returns:
        Пара «применимость, объяснение».
    """
    meta = document.meta
    if not meta.signed:
        return (
            Applicability.DOES_NOT_APPLY,
            "документ не подписан сторонами — изменение условий не согласовано",
        )
    if meta.effective_date is None:
        return (
            Applicability.NEEDS_REVIEW,
            "не удалось установить дату вступления в силу — нужна проверка",
        )
    if meta.effective_date > check_date:
        return (
            Applicability.DOES_NOT_APPLY,
            f"вступает в силу {meta.effective_date:%d.%m.%Y} — позже даты проверки",
        )
    return (
        Applicability.APPLIES,
        f"подписано и вступило в силу {meta.effective_date:%d.%m.%Y}",
    )


def _proposal_from(document: LoadedDocument, reason: str) -> Proposal:
    """Собрать предложение об изменении условий из документа.

    Args:
        document: Документ с предложением.
        reason: Почему предложение не применено.

    Returns:
        Предложение для панели «несогласованные изменения».
    """
    evidence: Evidence | None = None
    for clause in document.clauses:
        if any(marker in clause.text.lower() for marker in _PROPOSAL_CLAUSE_MARKERS):
            evidence = _rebind_evidence(
                Evidence(
                    document_id="",
                    filename="",
                    paragraph_index=clause.index,
                    clause_no=clause.clause_no,
                    quote=clause.text.strip(),
                    start=clause.start,
                    end=clause.end,
                ),
                document,
            )
            break

    lowered = document.text.lower()
    if "предлагается изменить общую стоимость" in lowered:
        description = "предлагается изменить стоимость поставки"
    elif "предлагается изменить срок поставки" in lowered:
        description = "предлагается изменить срок поставки"
    elif "предлагаем перенести срок поставки" in lowered:
        description = "предлагается перенести срок поставки"
    else:
        description = "предлагается изменение условий договора"

    return Proposal(
        document_id=document.meta.document_id,
        filename=document.meta.filename,
        contract_no=document.meta.contract_no,
        description=description,
        applicability=Applicability.DOES_NOT_APPLY,
        reason=reason,
        evidence=evidence,
    )


def _supersede(base: FieldValue, amendment: FieldValue) -> FieldValue:
    """Заменить базовое условие условием из допсоглашения.

    Прежнее основание сохраняется — пользователь должен видеть, что значение
    менялось и каким документом.

    Args:
        base: Значение из базового договора.
        amendment: Значение из допсоглашения.

    Returns:
        Итоговое значение.
    """
    superseded = base.superseded
    if base.evidence is not None:
        superseded = (*superseded, base.evidence)

    # Пояснение: какой пункт договора заменён и каким документом.
    base_clause = base.evidence.clause_no if base.evidence is not None else None
    amendment_clause = amendment.evidence.clause_no if amendment.evidence is not None else None
    reason = "изменено подписанным допсоглашением"
    if base_clause is not None:
        reason = f"изменено подписанным допсоглашением (пункт {base_clause} договора)"
    if amendment_clause is not None:
        reason = f"{reason}, п. {amendment_clause} допсоглашения"

    return FieldValue(
        field=amendment.field,
        value=amendment.value,
        display=amendment.display,
        status=amendment.status,
        evidence=amendment.evidence,
        reason=reason,
        superseded=superseded,
        rejected=amendment.rejected or base.rejected,
        method=amendment.method,
    )


def resolve_contract(
    contract_no: str,
    base: LoadedDocument,
    amendments: list[LoadedDocument],
    proposals: list[LoadedDocument],
    check_date: date,
    llm_client: LLMClient | None = None,
) -> Resolution:
    """Собрать итог по одному договору.

    Args:
        contract_no: Номер договора.
        base: Базовый договор.
        amendments: Документы, которые могут быть применены как изменения.
        proposals: Документы с несогласованными предложениями.
        check_date: Дата проверки.
        llm_client: Клиент LLM для fallback на пропущенные поля (необязательно).

    Returns:
        Итог по договору.
    """
    resolution = Resolution(
        contract_no=contract_no,
        supplier=base.meta.supplier,
        base_document=base.meta,
    )
    resolution.fields = _extract_fields(base, llm_client)

    for amendment in amendments:
        applicability, reason = _amendment_applicability(amendment, check_date)

        if applicability is not Applicability.APPLIES:
            if applicability is Applicability.DOES_NOT_APPLY:
                resolution.proposals.append(_proposal_from(amendment, reason))
            else:
                resolution.warnings.append(f"{amendment.meta.filename}: {reason}")
                resolution.needs_review = True
            continue

        resolution.amendments.append(amendment.meta)
        amendment_fields = _extract_fields(amendment, llm_client)
        target_refs = _amendment_clause_refs(amendment)

        for field_name, amendment_value in amendment_fields.items():
            base_value = resolution.fields.get(field_name)
            if base_value is None:
                resolution.fields[field_name] = amendment_value
                continue
            # Перекрытие по номеру пункта: ДС переписывает конкретный пункт.
            if (
                target_refs
                and base_value.evidence is not None
                and base_value.evidence.clause_no not in target_refs
            ):
                continue
            resolution.fields[field_name] = _supersede(base_value, amendment_value)

    for document in proposals:
        applicability, reason = _amendment_applicability(document, check_date)
        if applicability is Applicability.APPLIES:
            resolution.warnings.append(
                f"{document.meta.filename}: подписан, но не содержит правки пунктов — "
                "проверьте вручную"
            )
            resolution.needs_review = True
            continue
        resolution.proposals.append(_proposal_from(document, reason))

    return resolution


def resolve_all(
    documents: list[tuple[str, str]],
    check_date: date,
    llm_client: LLMClient | None = None,
) -> list[Resolution]:
    """Вычислить действующие условия по всем загруженным документам.

    Args:
        documents: Пары (имя файла, текст).
        check_date: Дата проверки.
        llm_client: Клиент LLM для fallback на пропущенные поля (необязательно).

    Returns:
        Список итогов по договорам, отсортированный по номеру.
    """
    loaded = _load(documents)

    bases: dict[str, LoadedDocument] = {}
    amendments: dict[str, list[LoadedDocument]] = {}
    proposals: dict[str, list[LoadedDocument]] = {}

    for document in loaded:
        meta = document.meta
        if meta.contract_no is None:
            continue
        if meta.kind is DocumentKind.CONTRACT:
            bases.setdefault(meta.contract_no, document)
        elif meta.kind is DocumentKind.AMENDMENT:
            amendments.setdefault(meta.contract_no, []).append(document)
        else:
            proposals.setdefault(meta.contract_no, []).append(document)

    resolutions: list[Resolution] = []
    for contract_no in sorted(bases):
        resolutions.append(
            resolve_contract(
                contract_no=contract_no,
                base=bases[contract_no],
                amendments=amendments.get(contract_no, []),
                proposals=proposals.get(contract_no, []),
                check_date=check_date,
                llm_client=llm_client,
            )
        )
    return resolutions
