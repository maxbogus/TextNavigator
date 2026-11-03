"""Схемы ответа API.

Отделены от доменных сущностей: домен не должен зависеть от формата
передачи по HTTP, а схемы не должны протекать в правила извлечения.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field

from textnavigator.domain.entities import (
    Applicability,
    DocumentKind,
    DocumentRole,
    FieldName,
    FieldStatus,
)

__all__ = [
    "DocumentReportOut",
    "EvidenceOut",
    "FieldValueOut",
    "ProposalOut",
    "ResolutionOut",
    "TableRow",
    "UploadResult",
]


class EvidenceOut(BaseModel):
    """Основание значения в ответе API.

    Attributes:
        document_id: Идентификатор документа.
        filename: Имя файла-источника.
        paragraph_index: Номер пункта в документе.
        clause_no: Номер пункта договора, если есть.
        quote: Точная цитата.
        label: Человекочитаемая метка основания.
        anchor: Ссылка для перехода к абзацу.
    """

    document_id: str
    filename: str
    paragraph_index: int
    clause_no: str | None
    quote: str
    label: str
    anchor: str


class FieldValueOut(BaseModel):
    """Извлечённое условие в ответе API.

    Attributes:
        field: Имя условия.
        title: Человекочитаемое название.
        value: Машинное значение (строка для JSON).
        display: Отображение значения.
        status: Статус значения.
        status_title: Человекочитаемый статус.
        reason: Пояснение статуса.
        evidence: Основание.
        superseded: Прежние основания (если значение менялось).
        rejected: Отклонённые кандидаты с причинами.
        method: Способ получения значения.
    """

    field: FieldName
    title: str
    value: str | None
    display: str
    status: FieldStatus
    status_title: str
    reason: str | None = None
    evidence: EvidenceOut | None = None
    superseded: list[EvidenceOut] = Field(default_factory=list)
    rejected: list[RejectedCandidateOut] = Field(default_factory=list)
    method: str = "rule"


class RejectedCandidateOut(BaseModel):
    """Отклонённый кандидат в ответе API.

    Attributes:
        value: Отклонённое значение.
        reason: Причина отбрасывания.
        evidence: Откуда было взято значение.
    """

    value: str
    reason: str
    evidence: EvidenceOut | None = None


class ProposalOut(BaseModel):
    """Несогласованное предложение в ответе API.

    Attributes:
        filename: Файл с предложением.
        description: Что предлагается изменить.
        applicability: Применимость.
        reason: Почему не применено.
        evidence: Основание.
    """

    filename: str
    description: str
    applicability: Applicability
    reason: str
    evidence: EvidenceOut | None = None


class ResolutionOut(BaseModel):
    """Итог по договору в ответе API.

    Attributes:
        contract_no: Номер договора.
        supplier: Поставщик.
        fields: Действующие условия.
        proposals: Несогласованные предложения.
        applied_amendments: Применённые допсоглашения.
        warnings: Предупреждения.
        needs_review: Требует ли ручной проверки.
    """

    contract_no: str
    supplier: str | None
    fields: list[FieldValueOut]
    proposals: list[ProposalOut]
    applied_amendments: list[str]
    warnings: list[str]
    needs_review: bool


class DocumentReportOut(BaseModel):
    """Отчёт по загруженному документу в ответе API.

    Атрибуты:
        filename: Имя файла.
        kind: Тип документа по содержанию.
        kind_title: Человекочитаемое название типа.
        signed: Подписан ли документ обеими сторонами.
        contract_no: Номер договора, найденный в тексте.
        effective_date: Дата вступления в силу.
        role: Роль документа в разборе.
        role_title: Человекочитаемое название роли.
        linked_contract_no: Договор, с которым документ связан.
        detail: Описание результата обработки.
        reason: Причина, по которой условия не применены.
        notes: Замечания классификатора.
    """

    filename: str
    kind: DocumentKind
    kind_title: str
    signed: bool
    contract_no: str | None = None
    effective_date: date | None = None
    role: DocumentRole
    role_title: str
    linked_contract_no: str | None = None
    detail: str
    reason: str | None = None
    notes: list[str] = Field(default_factory=list)


class TableRow(BaseModel):
    """Строка таблицы договоров.

    Attributes:
        contract_no: Номер договора.
        supplier: Поставщик.
        amount: Сумма (отображение).
        amount_status: Статус суммы.
        deadline: Срок поставки (отображение).
        deadline_status: Статус срока.
        penalty: Ставка неустойки (отображение).
        penalty_status: Статус ставки неустойки.
        penalty_basis: Файл-основание ставки.
        penalty_anchor: Ссылка для перехода к абзацу со ставкой.
        penalty_quote: Точная цитата, из которой взята ставка.
        penalty_reason: Пояснение статуса ставки.
        amount_basis: Файл-основание суммы.
        deadline_basis: Файл-основание срока.
        amount_anchor: Ссылка для перехода к абзацу с суммой.
        deadline_anchor: Ссылка для перехода к абзацу со сроком.
        amount_quote: Точная цитата, из которой взята сумма.
        deadline_quote: Точная цитата, из которой взят срок.
        amount_reason: Пояснение статуса суммы (например, почему «нет данных»).
        deadline_reason: Пояснение статуса срока.
        rejected: Отклонённые кандидаты с причинами.
        applied_amendments: Применённые допсоглашения.
        needs_review: Требует ли ручной проверки.
        amount_superseded: Прежние основания суммы (если значение менялось).
        deadline_superseded: Прежние основания срока (если значение менялось).
        warnings: Предупреждения о неоднозначностях.
    """

    contract_no: str
    supplier: str | None
    amount: str
    amount_status: FieldStatus
    deadline: str
    deadline_status: FieldStatus
    amount_basis: str | None = None
    deadline_basis: str | None = None
    amount_anchor: str | None = None
    deadline_anchor: str | None = None
    amount_quote: str | None = None
    deadline_quote: str | None = None
    amount_reason: str | None = None
    deadline_reason: str | None = None
    penalty: str = "нет данных"
    penalty_status: FieldStatus = FieldStatus.MISSING
    penalty_basis: str | None = None
    penalty_anchor: str | None = None
    penalty_quote: str | None = None
    penalty_reason: str | None = None
    rejected: list[RejectedCandidateOut] = Field(default_factory=list)
    applied_amendments: list[str] = Field(default_factory=list)
    needs_review: bool = False
    warnings: list[str] = Field(default_factory=list)
    amount_superseded: list[EvidenceOut] = Field(default_factory=list)
    deadline_superseded: list[EvidenceOut] = Field(default_factory=list)


class UploadResult(BaseModel):
    """Результат загрузки комплекта документов.

    Attributes:
        documents: Сколько файлов принято.
        contracts: Сколько договоров найдено.
        check_date: Дата проверки.
        rows: Строки таблицы.
        document_reports: Отчёт по каждому загруженному файлу.
        proposals: Несогласованные предложения по всему комплекту — включая
            те, у которых нет базового договора.
    """

    documents: int
    contracts: int
    check_date: date
    rows: list[TableRow]
    document_reports: list[DocumentReportOut] = Field(default_factory=list)
    proposals: list[ProposalOut] = Field(default_factory=list)
