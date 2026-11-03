"""Доменные сущности прототипа.

Ключевая идея (взята из наработок ``komanda-2``): значение условия — это не
строка в таблице, а **объект с источником и статусом**. Только так можно
отличить «договор говорит 840 000» от «мы предположили 840 000».
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum

__all__ = [
    "Analysis",
    "Applicability",
    "DocumentKind",
    "DocumentMeta",
    "DocumentReport",
    "DocumentRole",
    "Evidence",
    "FieldName",
    "FieldStatus",
    "FieldValue",
    "Proposal",
    "RejectedCandidate",
    "Resolution",
]


class DocumentKind(StrEnum):
    """Тип документа по его содержанию (не по имени файла)."""

    CONTRACT = "contract"
    AMENDMENT = "amendment"
    LETTER = "letter"
    UNKNOWN = "unknown"

    @property
    def title_ru(self) -> str:
        """Человекочитаемое название типа документа."""
        return {
            DocumentKind.CONTRACT: "Договор",
            DocumentKind.AMENDMENT: "Дополнительное соглашение",
            DocumentKind.LETTER: "Письмо",
            DocumentKind.UNKNOWN: "Неизвестный документ",
        }[self]


class FieldName(StrEnum):
    """Имя извлекаемого условия договора.

    Реестр расширяемый: новое условие добавляется одним значением и одним
    экстрактором, без изменения резолвера и интерфейса.
    """

    AMOUNT = "amount"
    DELIVERY_DEADLINE = "delivery_deadline"
    SUPPLIER = "supplier"
    PENALTY_RATE = "penalty_rate"

    @property
    def title_ru(self) -> str:
        """Человекочитаемое название поля."""
        return {
            FieldName.AMOUNT: "Сумма договора",
            FieldName.DELIVERY_DEADLINE: "Срок поставки",
            FieldName.SUPPLIER: "Поставщик",
            FieldName.PENALTY_RATE: "Ставка неустойки",
        }[self]


class FieldStatus(StrEnum):
    """Статус извлечённого значения.

    Три состояния (как в ``gigaschool``: accepted / review / missing):
    различать «нашли», «нашли, но сомневаемся» и «не нашли» принципиально —
    иначе «нет данных» невозможно отличить от нуля.
    """

    ACCEPTED = "accepted"
    REVIEW = "review"
    MISSING = "missing"

    @property
    def title_ru(self) -> str:
        """Человекочитаемое название статуса."""
        return {
            FieldStatus.ACCEPTED: "подтверждено",
            FieldStatus.REVIEW: "требует проверки",
            FieldStatus.MISSING: "нет данных",
        }[self]


class Applicability(StrEnum):
    """Применимость документа как изменения условий договора."""

    APPLIES = "applies"
    DOES_NOT_APPLY = "does_not_apply"
    NEEDS_REVIEW = "needs_review"

    @property
    def title_ru(self) -> str:
        """Человекочитаемое название статуса применимости."""
        return {
            Applicability.APPLIES: "применяется",
            Applicability.DOES_NOT_APPLY: "не применяется",
            Applicability.NEEDS_REVIEW: "требует проверки",
        }[self]


@dataclass(frozen=True, slots=True)
class Evidence:
    """Проверяемое основание значения: где именно в исходнике оно взято.

    Attributes:
        document_id: Идентификатор документа-источника.
        filename: Отображаемое имя файла.
        paragraph_index: Номер абзаца в документе.
        clause_no: Номер пункта, если абзац пронумерован.
        quote: Точная цитата из документа.
        start: Смещение цитаты в тексте документа.
        end: Смещение конца цитаты в тексте документа.
    """

    document_id: str
    filename: str
    paragraph_index: int
    clause_no: str | None
    quote: str
    start: int
    end: int

    @property
    def label(self) -> str:
        """Краткая метка основания для интерфейса."""
        if self.clause_no is not None:
            return f"{self.filename}, п. {self.clause_no}"
        return f"{self.filename}, абз. {self.paragraph_index + 1}"


@dataclass(frozen=True, slots=True)
class RejectedCandidate:
    """Кандидат, отброшенный правилами, — с причиной отбрасывания.

    Показывается пользователю: «почему 600 000 не стали суммой договора» —
    это и есть доверие к системе.

    Attributes:
        value: Отброшенное значение (строка).
        reason: Почему значение отброшено.
        evidence: Откуда было взято значение.
    """

    value: str
    reason: str
    evidence: Evidence


@dataclass(frozen=True, slots=True)
class FieldValue:
    """Извлечённое условие договора со статусом и основанием.

    Attributes:
        field: Какое условие извлечено.
        value: Значение в машинном виде (``Decimal`` для денег, ``date`` для дат).
        display: Отображение значения для интерфейса.
        status: Статус значения.
        evidence: Основание (цитата + якорь).
        reason: Пояснение статуса (почему «нет данных» или «требует проверки»).
        superseded: Значения, заменённые документом, с их основаниями.
        rejected: Отброшенные кандидаты с причинами.
        method: Способ получения (``rule`` / ``llm``).
        base_clause_no: Номер пункта **базового договора**, к которому
            относится значение. Нужен, чтобы второе допсоглашение понимало:
            «пункт 2.1 договора» переписывает именно сумму, а не срок. При
            замене значения ссылка на базовый пункт не теряется.
    """

    field: FieldName
    value: Decimal | date | str | None
    display: str
    status: FieldStatus
    evidence: Evidence | None = None
    reason: str | None = None
    superseded: tuple[Evidence, ...] = ()
    rejected: tuple[RejectedCandidate, ...] = ()
    method: str = "rule"
    base_clause_no: str | None = None


@dataclass(frozen=True, slots=True)
class DocumentMeta:
    """Метаданные документа, определённые по его содержанию.

    Attributes:
        document_id: Стабильный идентификатор документа.
        filename: Отображаемое имя файла.
        kind: Тип документа.
        signed: Подписан ли документ обеими сторонами.
        contract_no: Номер договора, к которому относится документ.
        supplier: Поставщик по договору.
        effective_date: Дата вступления в силу (для подписанных ДС).
        document_date: Дата самого документа.
        parties: Участники (для связывания писем с договором).
        confidence: Уверенность в классификации (0..1).
        notes: Замечания по классификации.
    """

    document_id: str
    filename: str
    kind: DocumentKind
    signed: bool
    contract_no: str | None
    supplier: str | None
    effective_date: date | None
    document_date: date | None
    parties: tuple[str, ...]
    confidence: float
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Proposal:
    """Несогласованное предложение об изменении условий.

    Attributes:
        document_id: Документ, содержащий предложение.
        filename: Имя файла.
        contract_no: Договор, к которому относится предложение.
        description: Что предложено изменить.
        applicability: Применимость предложения.
        reason: Почему оно не применено.
        evidence: Основание (цитата).
    """

    document_id: str
    filename: str
    contract_no: str | None
    description: str
    applicability: Applicability
    reason: str
    evidence: Evidence | None = None


class DocumentRole(StrEnum):
    """Роль загруженного документа в разборе комплекта.

    Нужен для того, чтобы пользователь видел **судьбу каждого файла**:
    таблица строится по договорам, поэтому часть документов попадает
    не в строки таблицы, а в применённые ДС или в предложения.
    """

    BASE_CONTRACT = "base_contract"
    APPLIED_AMENDMENT = "applied_amendment"
    PROPOSAL = "proposal"
    NEEDS_REVIEW = "needs_review"
    UNLINKED = "unlinked"
    UNRECOGNIZED = "unrecognized"
    MISSING_BASE = "missing_base"
    DUPLICATE_BASE = "duplicate_base"

    @property
    def title_ru(self) -> str:
        """Человекочитаемое название роли."""
        return {
            DocumentRole.BASE_CONTRACT: "базовый договор",
            DocumentRole.APPLIED_AMENDMENT: "применённое допсоглашение",
            DocumentRole.PROPOSAL: "предложение (не применено)",
            DocumentRole.NEEDS_REVIEW: "требует проверки",
            DocumentRole.UNLINKED: "не связан с договором",
            DocumentRole.UNRECOGNIZED: "не распознан",
            DocumentRole.MISSING_BASE: "договор не в комплекте",
            DocumentRole.DUPLICATE_BASE: "дубль базового договора",
        }[self]


@dataclass(frozen=True, slots=True)
class DocumentReport:
    """Отчёт по одному загруженному документу.

    Атрибуты:
        filename: Имя файла.
        kind: Тип документа по содержанию.
        signed: Подписан ли документ обеими сторонами.
        contract_no: Номер договора, найденный в тексте.
        effective_date: Дата вступления в силу (если установлена).
        role: Роль документа в разборе.
        linked_contract_no: Договор, с которым документ связан.
        detail: Человекочитаемое описание результата обработки.
        reason: Причина, по которой условия не применены (если применимо).
        notes: Замечания классификатора.
    """

    filename: str
    kind: DocumentKind
    signed: bool
    contract_no: str | None
    effective_date: date | None
    role: DocumentRole
    linked_contract_no: str | None
    detail: str
    reason: str | None = None
    notes: tuple[str, ...] = ()


@dataclass(slots=True)
class Analysis:
    """Результат разбора комплекта: условия и реестр документов.

    Атрибуты:
        resolutions: Итоги по договорам (строки таблицы).
        documents: Отчёт по каждому загруженному документу.
        proposals: Все предложения по комплекту — включая те, у которых нет
            базового договора (такие договоры не дают строки таблицы, но
            предложение всё равно нужно показать пользователю).
        check_date: Дата проверки.
    """

    resolutions: list[Resolution] = field(default_factory=list)
    documents: list[DocumentReport] = field(default_factory=list)
    proposals: list[Proposal] = field(default_factory=list)
    check_date: date | None = None


@dataclass(slots=True)
class Resolution:
    """Итог по одному договору: действующие условия и предложения.

    Attributes:
        contract_no: Номер договора.
        supplier: Поставщик.
        base_document: Базовый договор.
        amendments: Применённые допсоглашения (по возрастанию даты вступления в силу).
        fields: Действующие значения условий.
        proposals: Несогласованные предложения (проекты, письма).
        needs_review: Требует ли разбор ручной проверки.
        warnings: Предупреждения о неоднозначностях.
    """

    contract_no: str
    supplier: str | None
    base_document: DocumentMeta | None
    amendments: list[DocumentMeta] = field(default_factory=list)
    fields: dict[FieldName, FieldValue] = field(default_factory=dict)
    proposals: list[Proposal] = field(default_factory=list)
    needs_review: bool = False
    warnings: list[str] = field(default_factory=list)
