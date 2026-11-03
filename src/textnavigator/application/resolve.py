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
from dataclasses import dataclass, replace
from datetime import date

from textnavigator.application.classify import classify_document
from textnavigator.application.extractors.amount import extract_amount
from textnavigator.application.extractors.deadline import extract_deadline
from textnavigator.application.extractors.penalty import extract_penalty
from textnavigator.domain.entities import (
    Analysis,
    Applicability,
    DocumentKind,
    DocumentMeta,
    DocumentReport,
    DocumentRole,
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

__all__ = ["LoadedDocument", "analyze_all", "resolve_all", "resolve_contract"]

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
_LLM_FALLBACK_FIELDS = (
    FieldName.AMOUNT,
    FieldName.DELIVERY_DEADLINE,
    FieldName.PENALTY_RATE,
)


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
        base_clause_no=value.base_clause_no,
    )


def _supplier_evidence(document: LoadedDocument) -> Evidence | None:
    """Найти пункт, из которого взят поставщик, и вернуть его как основание.

    Поставщик указан в пункте 1.1 («Покупатель: … Поставщик: …»), поэтому
    основание — тот самый пункт: значение видно и проверяемо, как и остальные.

    Args:
        document: Загруженный документ.

    Returns:
        Основание с цитатой пункта либо ``None``, если пункт не найден.
    """
    for clause in document.clauses:
        if "поставщик:" in clause.text.lower():
            return Evidence(
                document_id="",
                filename="",
                paragraph_index=clause.index,
                clause_no=clause.clause_no,
                quote=clause.text.strip(),
                start=clause.start,
                end=clause.end,
            )
    return None


def _with_base_clause(value: FieldValue) -> FieldValue:
    """Запомнить номер пункта базового договора, к которому относится значение.

    По нему резолвер понимает, какое условие переписывает допсоглашение:
    «Пункт 2.1 договора изложить в следующей редакции» — это сумма, а не
    срок поставки. Номер берётся из основания — цитаты, по которой значение
    было извлечено.

    Args:
        value: Извлечённое значение.

    Returns:
        Значение с заполненным ``base_clause_no``.
    """
    if value.base_clause_no is not None:
        return value
    clause_no = value.evidence.clause_no if value.evidence is not None else None
    if clause_no is None:
        return value
    return replace(value, base_clause_no=clause_no)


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
        fields[FieldName.AMOUNT] = _with_base_clause(_with_document(amount, document))

    deadline = extract_deadline(document.clauses)
    if deadline is not None:
        fields[FieldName.DELIVERY_DEADLINE] = _with_base_clause(_with_document(deadline, document))

    penalty = extract_penalty(document.clauses)
    if penalty is not None:
        fields[FieldName.PENALTY_RATE] = _with_base_clause(_with_document(penalty, document))

    if document.meta.supplier:
        fields[FieldName.SUPPLIER] = _with_document(
            FieldValue(
                field=FieldName.SUPPLIER,
                value=document.meta.supplier,
                display=document.meta.supplier,
                status=FieldStatus.ACCEPTED,
                evidence=_supplier_evidence(document),
            ),
            document,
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
    if meta.kind is DocumentKind.LETTER:
        return (
            Applicability.DOES_NOT_APPLY,
            "письмо поставщика — предложение об изменении, согласие сторон не получено",
        )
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


def _describe_proposal(clause_text: str) -> str:
    """Описать, что именно предлагается изменить.

    Args:
        clause_text: Текст пункта с предложением.

    Returns:
        Человекочитаемое описание предложения.
    """
    lowered = clause_text.lower()
    if "стоимост" in lowered:
        return "предлагается изменить стоимость поставки"
    if "срок" in lowered and ("перенес" in lowered or "измен" in lowered or "установ" in lowered):
        return "предлагается изменить срок поставки"
    if "неустойк" in lowered:
        return "предлагается изменить ставку неустойки"
    return "предлагается изменение условий договора"


def _proposals_from(document: LoadedDocument, reason: str) -> list[Proposal]:
    """Собрать предложения об изменении условий из документа.

    В одном документе может быть несколько предложений — проект ДС № 2
    предлагает и новую сумму, и новый срок. Раньше показывалось только
    первое, и второе предложение терялось. Поэтому предложение собирается из
    **каждого** пункта, который предлагает изменение.

    Args:
        document: Документ с предложением.
        reason: Почему предложение не применено.

    Returns:
        Список предложений для панели «несогласованные изменения».
    """
    proposals: list[Proposal] = []
    seen: set[str] = set()

    for clause in document.clauses:
        lowered = clause.text.lower()
        if not any(marker in lowered for marker in _PROPOSAL_CLAUSE_MARKERS):
            continue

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
        description = _describe_proposal(clause.text)
        # Одно и то же предложение может встретиться в двух пунктах
        # (например, «предлагается изменить» и «предлагается перенести») —
        # показываем его один раз.
        key = f"{description}|{clause.text.strip()[:80]}"
        if key in seen:
            continue
        seen.add(key)

        proposals.append(
            Proposal(
                document_id=document.meta.document_id,
                filename=document.meta.filename,
                contract_no=document.meta.contract_no,
                description=description,
                applicability=Applicability.DOES_NOT_APPLY,
                reason=reason,
                evidence=evidence,
            )
        )

    if proposals:
        return proposals

    # Явных маркеров нет, но документ всё равно о предложении: показываем
    # его целиком, чтобы предложение не потерялось.
    fallback_evidence: Evidence | None = None
    clauses = document.clauses
    if clauses:
        first = clauses[0]
        fallback_evidence = _rebind_evidence(
            Evidence(
                document_id="",
                filename="",
                paragraph_index=first.index,
                clause_no=first.clause_no,
                quote=first.text.strip(),
                start=first.start,
                end=first.end,
            ),
            document,
        )
    return [
        Proposal(
            document_id=document.meta.document_id,
            filename=document.meta.filename,
            contract_no=document.meta.contract_no,
            description="предлагается изменение условий договора",
            applicability=Applicability.DOES_NOT_APPLY,
            reason=reason,
            evidence=fallback_evidence,
        )
    ]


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
        # Номер пункта базового договора сохраняется: по нему следующее
        # допсоглашение понимает, какое именно условие переписывается.
        base_clause_no=base.base_clause_no or base_clause,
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

    # Поле, требующее проверки, — повод поднять флаг на всё условие:
    # закупщик должен увидеть, что значение неоднозначно.
    for field_name, field_value in resolution.fields.items():
        if field_value.status is FieldStatus.REVIEW:
            resolution.needs_review = True
            resolution.warnings.append(
                f"{field_name.title_ru}: {field_value.reason or 'требуется проверка'}"
            )

    # Дополнительные соглашения применяются **по возрастанию даты вступления
    # в силу**, а не в порядке загрузки файлов. Иначе один и тот же комплект
    # давал бы разный результат в зависимости от того, какой файл загружен
    # первым — скрытая зависимость от порядка, которую требование задания
    # («дата загрузки не определяет приоритет») запрещает.
    ordered_amendments = sorted(
        amendments,
        key=lambda item: (
            item.meta.effective_date or date.max,
            item.meta.filename,
        ),
    )

    for amendment in ordered_amendments:
        applicability, reason = _amendment_applicability(amendment, check_date)

        if applicability is not Applicability.APPLIES:
            if applicability is Applicability.DOES_NOT_APPLY:
                resolution.proposals.extend(_proposals_from(amendment, reason))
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
                and base_value.base_clause_no is not None
                and base_value.base_clause_no not in target_refs
            ):
                continue
            resolution.fields[field_name] = _supersede(base_value, amendment_value)

    # Значение из допсоглашения тоже может требовать проверки.
    for field_name, field_value in resolution.fields.items():
        if field_value.status is FieldStatus.REVIEW and not any(
            warning.startswith(field_name.title_ru) for warning in resolution.warnings
        ):
            resolution.needs_review = True
            resolution.warnings.append(
                f"{field_name.title_ru}: {field_value.reason or 'требуется проверка'}"
            )

    for document in proposals:
        applicability, reason = _amendment_applicability(document, check_date)
        if applicability is Applicability.APPLIES:
            resolution.warnings.append(
                f"{document.meta.filename}: подписан, но не содержит правки пунктов — "
                "проверьте вручную"
            )
            resolution.needs_review = True
            continue
        resolution.proposals.extend(_proposals_from(document, reason))

    return resolution


def _build_report(
    document: LoadedDocument,
    role: DocumentRole,
    linked_contract_no: str | None,
    detail: str,
    reason: str | None = None,
) -> DocumentReport:
    """Собрать отчёт по одному документу.

    Args:
        document: Загруженный документ.
        role: Роль документа в разборе.
        linked_contract_no: Договор, с которым документ связан.
        detail: Человекочитаемое описание результата обработки.
        reason: Причина, по которой условия не применены.

    Returns:
        Отчёт по документу.
    """
    meta = document.meta
    return DocumentReport(
        filename=meta.filename,
        kind=meta.kind,
        signed=meta.signed,
        contract_no=meta.contract_no,
        effective_date=meta.effective_date,
        role=role,
        linked_contract_no=linked_contract_no,
        detail=detail,
        reason=reason,
        notes=meta.notes,
    )


def analyze_all(
    documents: list[tuple[str, str]],
    check_date: date,
    llm_client: LLMClient | None = None,
) -> Analysis:
    """Разобрать комплект документов: условия и отчёт по каждому файлу.

    Главное отличие от ``resolve_all``: ни один загруженный документ не
    теряется. Для каждого файла известно, куда он попал — в строку таблицы,
    в применённое допсоглашение, в предложения или в «не распознан» — и
    названа причина, если условия по нему не применяются.

    Args:
        documents: Пары (имя файла, текст).
        check_date: Дата проверки.
        llm_client: Клиент LLM для fallback на пропущенные поля (необязательно).

    Returns:
        Итоги по договорам и реестр загруженных документов.
    """
    loaded = _load(documents)

    # Базовые договоры хранятся списком: в комплекте может оказаться
    # несколько файлов с одним номером договора (например, договор и его
    # скан). Раньше лишний файл молча терялся — а по требованию задания
    # «ни один загруженный документ не теряется» он обязан попасть в
    # реестр с объяснением.
    bases: dict[str, list[LoadedDocument]] = {}
    amendments: dict[str, list[LoadedDocument]] = {}
    proposal_docs: dict[str, list[LoadedDocument]] = {}
    unlinked: list[LoadedDocument] = []

    for document in loaded:
        meta = document.meta
        if meta.contract_no is None:
            unlinked.append(document)
        elif meta.kind is DocumentKind.CONTRACT:
            bases.setdefault(meta.contract_no, []).append(document)
        elif meta.kind is DocumentKind.AMENDMENT:
            amendments.setdefault(meta.contract_no, []).append(document)
        else:
            proposal_docs.setdefault(meta.contract_no, []).append(document)

    resolutions: list[Resolution] = []
    reports: list[DocumentReport] = []
    orphan_proposals: list[Proposal] = []

    # Важно: перебираем **все** номера договоров, а не только те, у кого есть
    # базовый договор. Иначе ДС или письмо без базового договора выпали бы
    # из реестра молча — ровно та потеря, ради устранения которой реестр и
    # строится.
    all_contracts = sorted(set(bases) | set(amendments) | set(proposal_docs))

    for contract_no in all_contracts:
        base_documents = bases.get(contract_no, [])
        base = base_documents[0] if base_documents else None
        if base is None:
            # Документы относятся к договору, которого в комплекте нет.
            # Номер договора в тексте есть, поэтому документ связан с
            # договором — отсутствует именно базовый договор. Роль зависит
            # от природы документа: предложение остаётся предложением,
            # а подписанное ДС без базы — отдельная роль.
            missing_base_reason = f"в загруженном комплекте нет базового договора {contract_no}"
            for document in amendments.get(contract_no, []) + proposal_docs.get(contract_no, []):
                applicability, reason = _amendment_applicability(document, check_date)
                if applicability is Applicability.NEEDS_REVIEW:
                    role = DocumentRole.NEEDS_REVIEW
                    detail = (
                        f"требует проверки по {contract_no}: условия не применены автоматически"
                    )
                    report_reason = f"не применено: {reason}; {missing_base_reason}"
                elif applicability is Applicability.DOES_NOT_APPLY:
                    role = DocumentRole.PROPOSAL
                    detail = f"предложение по {contract_no}: показано отдельно, условия не изменены"
                    # Proposal.reason хранит причину без префикса «не применено:» —
                    # префикс добавляет презентация. Так ветки не расходятся.
                    proposal_reason = f"{reason}; {missing_base_reason}"
                    report_reason = f"не применено: {proposal_reason}"
                    # Предложение показывается пользователю, даже когда строки
                    # таблицы по этому договору нет.
                    orphan_proposals.extend(_proposals_from(document, proposal_reason))
                else:
                    role = DocumentRole.MISSING_BASE
                    detail = f"договор {contract_no} отсутствует в комплекте — условия не вычислены"
                    report_reason = f"не применено: {missing_base_reason}; {reason}"
                reports.append(
                    _build_report(
                        document,
                        role,
                        contract_no,
                        detail,
                        reason=report_reason,
                    )
                )
            continue

        resolution = resolve_contract(
            contract_no=contract_no,
            base=base,
            amendments=amendments.get(contract_no, []),
            proposals=proposal_docs.get(contract_no, []),
            check_date=check_date,
            llm_client=llm_client,
        )
        resolutions.append(resolution)

        reports.append(
            _build_report(
                base,
                DocumentRole.BASE_CONTRACT,
                contract_no,
                f"строка таблицы {contract_no}: действующие условия договора",
            )
        )

        # Второй и последующие файлы с тем же номером договора: условия не
        # применяются (иначе какой из двух файлов считать базовым?), но
        # документ виден в реестре с причиной.
        for duplicate in base_documents[1:]:
            reports.append(
                _build_report(
                    duplicate,
                    DocumentRole.DUPLICATE_BASE,
                    contract_no,
                    f"дубль базового договора {contract_no}: условия не применяются",
                    reason=(
                        f"не применено: в комплекте несколько базовых договоров с номером "
                        f"{contract_no}; в расчёт взят {base.meta.filename}"
                    ),
                )
            )

        # Каждый документ обрабатывается ровно один раз: иначе он попал бы
        # в реестр дважды — из resolution.proposals и из своей группы.
        for document in amendments.get(contract_no, []):
            applicability, reason = _amendment_applicability(document, check_date)
            if applicability is Applicability.APPLIES:
                effective = document.meta.effective_date
                detail = f"применено к {contract_no}: подписано и вступило в силу"
                if effective is not None:
                    detail = f"{detail} {effective:%d.%m.%Y}"
                reports.append(
                    _build_report(
                        document,
                        DocumentRole.APPLIED_AMENDMENT,
                        contract_no,
                        detail,
                    )
                )
            elif applicability is Applicability.NEEDS_REVIEW:
                reports.append(
                    _build_report(
                        document,
                        DocumentRole.NEEDS_REVIEW,
                        contract_no,
                        f"требует проверки по {contract_no}: условия не применены автоматически",
                        reason=f"не применено: {reason}",
                    )
                )
            else:
                reports.append(
                    _build_report(
                        document,
                        DocumentRole.PROPOSAL,
                        contract_no,
                        f"предложение по {contract_no}: показано отдельно, условия не изменены",
                        reason=f"не применено: {reason}",
                    )
                )

        for document in proposal_docs.get(contract_no, []):
            applicability, reason = _amendment_applicability(document, check_date)
            reports.append(
                _build_report(
                    document,
                    DocumentRole.PROPOSAL,
                    contract_no,
                    f"предложение по {contract_no}: показано отдельно, условия не изменены",
                    reason=f"не применено: {reason}",
                )
            )

    for document in unlinked:
        meta = document.meta
        if meta.kind is DocumentKind.UNKNOWN:
            reason = "не применено: не удалось определить тип документа по содержанию"
            detail = "не распознан: тип документа не определён"
        elif meta.contract_no is None:
            reason = "не применено: номер договора не найден в тексте — не к чему привязать"
            detail = "не связан с договором: номер договора не найден в тексте"
        else:
            reason = "не применено: документ не связан с договором"
            detail = "не связан с договором"
        reports.append(
            _build_report(
                document,
                DocumentRole.UNLINKED
                if meta.kind is not DocumentKind.UNKNOWN
                else DocumentRole.UNRECOGNIZED,
                None,
                detail,
                reason=reason,
            )
        )

    order = {filename: index for index, filename in enumerate(dict(documents))}
    reports.sort(key=lambda report: order.get(report.filename, len(order)))

    all_proposals = [proposal for item in resolutions for proposal in item.proposals]
    all_proposals.extend(orphan_proposals)

    return Analysis(
        resolutions=resolutions,
        documents=reports,
        proposals=all_proposals,
        check_date=check_date,
    )


def _find_loaded(loaded: list[LoadedDocument], filename: str) -> LoadedDocument:
    """Найти загруженный документ по имени файла.

    Args:
        loaded: Все загруженные документы.
        filename: Имя файла.

    Returns:
        Найденный документ.

    Raises:
        KeyError: Документ с таким именем не загружался.
    """
    for document in loaded:
        if document.meta.filename == filename:
            return document
    raise KeyError(filename)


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
    return analyze_all(documents, check_date=check_date, llm_client=llm_client).resolutions
