"""HTTP-интерфейс приложения.

Сценарий закупщика: загрузить несколько TXT → получить таблицу по договорам →
кликнуть по значению и увидеть исходный абзац → получить ответы на вопросы.

Ключевое требование: «переход к соответствующему абзацу исходного текста».
Поэтому у каждого значения есть якорь ``/document/{id}/paragraph/{n}``, который
открывает исходный документ с подсветкой нужного абзаца.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from textnavigator.application.queries import answer_queries, answer_query
from textnavigator.application.resolve import analyze_all
from textnavigator.config import build_llm_client, get_settings
from textnavigator.domain.entities import (
    Analysis,
    DocumentReport,
    Evidence,
    FieldName,
    FieldStatus,
    Resolution,
)
from textnavigator.infrastructure.documents import DocumentParseError, convert_to_text
from textnavigator.infrastructure.llm import LLMClient
from textnavigator.infrastructure.paragraphs import (
    build_paragraphs,
    split_into_clauses,
)
from textnavigator.infrastructure.storage import DocumentRecord, Storage, compute_hash
from textnavigator.presentation.schemas import (
    DocumentReportOut,
    EvidenceOut,
    FieldValueOut,
    ProposalOut,
    RejectedCandidateOut,
    ResolutionOut,
    TableRow,
    UploadResult,
)

__all__ = ["app", "create_app"]

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent / "templates"


def _evidence_out(evidence: Evidence | None) -> EvidenceOut | None:
    """Преобразовать основание в схему ответа.

    Args:
        evidence: Основание.

    Returns:
        Схема основания с якорем для перехода к абзацу.
    """
    if evidence is None:
        return None
    return EvidenceOut(
        document_id=evidence.document_id,
        filename=evidence.filename,
        paragraph_index=evidence.paragraph_index,
        clause_no=evidence.clause_no,
        quote=evidence.quote,
        label=evidence.label,
        anchor=_anchor(evidence) or "",
    )


def _anchor(evidence: Evidence | None) -> str | None:
    """Собрать ссылку для перехода к абзацу-основанию.

    Args:
        evidence: Основание значения.

    Returns:
        URL вида ``/document/{id}/paragraph/{n}`` либо ``None``.
    """
    if evidence is None:
        return None
    return f"/document/{evidence.document_id}/paragraph/{evidence.paragraph_index}"


def _field_out(value: Any) -> FieldValueOut:
    """Преобразовать значение условия в схему ответа.

    Args:
        value: Значение условия.

    Returns:
        Схема значения.
    """
    return FieldValueOut(
        field=value.field,
        title=value.field.title_ru,
        value=str(value.value) if value.value is not None else None,
        display=value.display,
        status=value.status,
        status_title=value.status.title_ru,
        reason=value.reason,
        evidence=_evidence_out(value.evidence),
        superseded=[
            evidence for item in value.superseded if (evidence := _evidence_out(item)) is not None
        ],
        rejected=[
            RejectedCandidateOut(
                value=candidate.value,
                reason=candidate.reason,
                evidence=_evidence_out(candidate.evidence),
            )
            for candidate in value.rejected
        ],
        method=value.method,
    )


def _resolution_out(resolution: Resolution) -> ResolutionOut:
    """Преобразовать итог по договору в схему ответа.

    Args:
        resolution: Итог по договору.

    Returns:
        Схема итога.
    """
    return ResolutionOut(
        contract_no=resolution.contract_no,
        supplier=resolution.supplier,
        fields=[_field_out(value) for value in resolution.fields.values()],
        proposals=[
            ProposalOut(
                filename=proposal.filename,
                description=proposal.description,
                applicability=proposal.applicability,
                reason=proposal.reason,
                evidence=_evidence_out(proposal.evidence),
            )
            for proposal in resolution.proposals
        ],
        applied_amendments=[item.filename for item in resolution.amendments],
        warnings=resolution.warnings,
        needs_review=resolution.needs_review,
    )


def _document_out(report: DocumentReport) -> DocumentReportOut:
    """Преобразовать отчёт по документу в схему ответа.

    Args:
        report: Отчёт по документу.

    Returns:
        Схема отчёта для интерфейса и API.
    """
    return DocumentReportOut(
        filename=report.filename,
        kind=report.kind,
        kind_title=report.kind.title_ru,
        signed=report.signed,
        contract_no=report.contract_no,
        effective_date=report.effective_date,
        role=report.role,
        role_title=report.role.title_ru,
        linked_contract_no=report.linked_contract_no,
        detail=report.detail,
        reason=report.reason,
        notes=list(report.notes),
    )


def _document_reports(analysis: Analysis) -> list[DocumentReportOut]:
    """Преобразовать реестр документов в список схем.

    Args:
        analysis: Результат разбора комплекта.

    Returns:
        Отчёты по всем загруженным документам.
    """
    return [_document_out(report) for report in analysis.documents]


def _table_rows(resolutions: list[Resolution]) -> list[TableRow]:
    """Собрать строки таблицы по договорам.

    Args:
        resolutions: Итоги по договорам.

    Returns:
        Строки таблицы.
    """
    rows: list[TableRow] = []
    for resolution in resolutions:
        amount = resolution.fields.get(FieldName.AMOUNT)
        deadline = resolution.fields.get(FieldName.DELIVERY_DEADLINE)
        penalty = resolution.fields.get(FieldName.PENALTY_RATE)
        rejected = [
            RejectedCandidateOut(
                value=candidate.value,
                reason=candidate.reason,
                evidence=_evidence_out(candidate.evidence),
            )
            for field in (amount, deadline, penalty)
            if field is not None
            for candidate in field.rejected
        ]
        rows.append(
            TableRow(
                contract_no=resolution.contract_no,
                supplier=resolution.supplier,
                amount=amount.display if amount else "нет данных",
                amount_status=amount.status if amount else FieldStatus.MISSING,
                deadline=deadline.display if deadline else "нет данных",
                deadline_status=deadline.status if deadline else FieldStatus.MISSING,
                amount_basis=amount.evidence.filename if amount and amount.evidence else None,
                deadline_basis=deadline.evidence.filename
                if deadline and deadline.evidence
                else None,
                amount_anchor=_anchor(amount.evidence if amount else None),
                deadline_anchor=_anchor(deadline.evidence if deadline else None),
                amount_quote=amount.evidence.quote if amount and amount.evidence else None,
                deadline_quote=deadline.evidence.quote if deadline and deadline.evidence else None,
                amount_reason=amount.reason if amount else None,
                deadline_reason=deadline.reason if deadline else None,
                penalty=penalty.display if penalty else "нет данных",
                penalty_status=penalty.status if penalty else FieldStatus.MISSING,
                penalty_basis=penalty.evidence.filename if penalty and penalty.evidence else None,
                penalty_anchor=_anchor(penalty.evidence if penalty else None),
                penalty_quote=penalty.evidence.quote if penalty and penalty.evidence else None,
                penalty_reason=penalty.reason if penalty else None,
                rejected=rejected,
                applied_amendments=[item.filename for item in resolution.amendments],
                needs_review=resolution.needs_review,
                warnings=list(resolution.warnings),
                # Прежние значения видны в таблице: пользователь должен видеть,
                # каким документом изменено условие (требование задания).
                amount_superseded=[
                    item
                    for evidence in (amount.superseded if amount else ())
                    if (item := _evidence_out(evidence)) is not None
                ],
                deadline_superseded=[
                    item
                    for evidence in (deadline.superseded if deadline else ())
                    if (item := _evidence_out(evidence)) is not None
                ],
            )
        )
    return rows


async def _read_documents(files: list[UploadFile]) -> list[tuple[str, str]]:
    """Прочитать загруженные файлы с проверкой лимитов и конвертацией.

    Поддерживаются TXT, PDF и DOCX. Файл приводится к каноническому тексту
    (см. :mod:`textnavigator.infrastructure.documents`), и дальше по системе
    идёт именно текст: цитаты и смещения считаются по нему.

    Args:
        files: Загруженные файлы.

    Returns:
        Пары (имя файла, текст).

    Raises:
        HTTPException: 413 — превышены лимиты; 400 — файл не разобран.
    """
    settings = get_settings()
    if len(files) > settings.max_upload_files:
        raise HTTPException(
            status_code=413,
            detail=f"слишком много файлов: {len(files)} (максимум {settings.max_upload_files})",
        )

    documents: list[tuple[str, str]] = []
    for upload_file in files:
        filename = upload_file.filename or "document.txt"
        payload = await upload_file.read()
        if len(payload) > settings.max_upload_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"файл слишком большой: {filename} "
                f"({len(payload)} байт, максимум {settings.max_upload_bytes})",
            )
        try:
            parsed = convert_to_text(filename, payload)
        except DocumentParseError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if len(parsed.text) > settings.max_document_chars:
            raise HTTPException(
                status_code=413,
                detail=f"документ слишком длинный: {filename}",
            )
        documents.append((filename, parsed.text))
    return documents


def _page_context(state: AppState) -> dict[str, Any]:
    """Собрать контекст для HTML-страниц.

    Args:
        state: Состояние приложения.

    Returns:
        Словарь переменных шаблона.
    """
    rows = _table_rows(state.resolutions)
    # Предложения берём из Analysis, а не только из resolutions: предложение
    # по договору, которого нет в комплекте, всё равно нужно показать.
    proposals = [
        {
            "contract_no": proposal.contract_no,
            "filename": proposal.filename,
            "description": proposal.description,
            "reason": proposal.reason,
            "quote": proposal.evidence.quote if proposal.evidence else None,
        }
        for proposal in state.analysis.proposals
    ]
    reports = _document_reports(state.analysis)
    return {
        "rows": rows,
        "proposals": proposals,
        "reports": reports,
        "check_date": state.check_date,
        "documents": sorted(state.documents),
        # has_data — «есть что показать»: загруженные документы. Раньше флаг
        # считался по договорам, и при комплекте без базовых договоров
        # страница прятала реестр целиком.
        "has_data": bool(state.documents),
        "has_contracts": bool(state.resolutions),
        "document_count": len(state.documents),
        "processed_count": len(reports),
        "contract_count": len(state.resolutions),
        "proposal_count": len(proposals),
    }


class AppState:
    """Состояние приложения между запросами.

    Attributes:
        documents: Загруженные документы (имя → текст).
        resolutions: Итоги по договорам.
        check_date: Дата проверки.
        storage: Хранилище SQLite (или ``None``, если оно выключено).
    """

    def __init__(
        self,
        llm_client: LLMClient | None = None,
        storage: Storage | None = None,
    ) -> None:
        self.documents: dict[str, str] = {}
        self.resolutions: list[Resolution] = []
        self.analysis: Analysis = Analysis()
        self.check_date: date = date(2026, 3, 10)
        self.llm_client = llm_client
        self.storage = storage

    def load(self, documents: list[tuple[str, str]], check_date: date) -> None:
        """Загрузить комплект документов и пересчитать условия.

        Args:
            documents: Пары (имя файла, текст).
            check_date: Дата проверки.
        """
        self.documents = dict(documents)
        self.check_date = check_date
        self.analysis = analyze_all(
            documents,
            check_date=check_date,
            llm_client=self.llm_client,
        )
        self.resolutions = self.analysis.resolutions
        self._persist()

    def restore(self) -> bool:
        """Восстановить последний загруженный комплект из хранилища.

        Вызывается при старте приложения: после перезапуска сервера
        закупщик видит ту же таблицу, что и до него.

        Returns:
            ``True``, если комплект был восстановлен.
        """
        if self.storage is None:
            return False
        records = self.storage.load_latest_documents()
        if not records:
            return False
        documents = [(record.filename, record.text) for record in records]
        self.load(documents, self.check_date)
        return True

    def _persist(self) -> None:
        """Записать комплект и результаты сверки в хранилище.

        Ошибка записи не должна ломать работу приложения: база — это
        удобство, а не условие работы. Поэтому исключение ловится и
        логируется, а пользователь продолжает работать с расчётом в памяти.
        """
        if self.storage is None:
            return
        try:
            records = [
                DocumentRecord(
                    filename=filename,
                    content_hash=compute_hash(text.encode("utf-8")),
                    format="txt",
                    text=text,
                )
                for filename, text in self.documents.items()
            ]
            self.storage.save_documents(records)
            self.storage.save_checkrun(
                check_date=self.check_date,
                documents=list(self.documents),
                fields=[
                    (
                        resolution.contract_no,
                        field_name.value,
                        None if value.value is None else str(value.value),
                        value.display,
                        value.status.value,
                        value.evidence.filename if value.evidence else None,
                        value.evidence.clause_no if value.evidence else None,
                        value.evidence.quote if value.evidence else None,
                    )
                    for resolution in self.resolutions
                    for field_name, value in resolution.fields.items()
                ],
            )
        except (OSError, sqlite3.Error) as exc:
            logger.warning("Не удалось сохранить комплект в базе: %s", exc)

    def document_by_id(self, document_id: str) -> tuple[str, str] | None:
        """Найти документ по его идентификатору.

        Args:
            document_id: Идентификатор документа.

        Returns:
            Пара (имя файла, текст) либо ``None``.
        """
        from textnavigator.application.classify import classify_document

        for filename, text in self.documents.items():
            meta = classify_document(text, source_name=filename)
            if meta.document_id == document_id:
                return filename, text
        return None


def create_app() -> FastAPI:
    """Создать приложение FastAPI.

    Returns:
        Приложение с маршрутами.
    """
    settings = get_settings()
    application = FastAPI(
        title="TextNavigator",
        description="Проверка условий договоров поставки с проверяемыми основаниями",
        version="0.1.0",
    )
    storage = Storage(settings.db_path) if settings.db_path else None
    state = AppState(build_llm_client(settings), storage=storage)
    # После перезапуска сервера загруженный комплект восстанавливается из
    # базы: закупщик видит ту же таблицу, что и до перезапуска.
    state.restore()
    application.state.tn = state
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    @application.get("/", response_class=HTMLResponse)
    def index(request: Request) -> Any:
        """Главная страница: таблица условий по загруженным договорам.

        Args:
            request: Объект запроса FastAPI.

        Returns:
            HTML-страница с таблицей.
        """
        state: AppState = application.state.tn
        return templates.TemplateResponse(
            request,
            "index.html",
            _page_context(state),
        )

    @application.get("/questions", response_class=HTMLResponse)
    def questions_page(request: Request) -> Any:
        """Страница ответов на четыре вопроса пользователя.

        Args:
            request: Объект запроса FastAPI.

        Returns:
            HTML-страница с ответами и их основаниями.
        """
        state: AppState = application.state.tn
        answers = answer_queries(state.resolutions)
        return templates.TemplateResponse(
            request,
            "questions.html",
            {
                "answers": list(answers.values()),
                "check_date": state.check_date,
            },
        )

    @application.post("/api/upload", response_model=UploadResult)
    async def upload(
        files: list[UploadFile],
        check_date: str = Form(default=""),
    ) -> UploadResult:
        """Загрузить комплект TXT-документов и пересчитать условия.

        Args:
            files: Загруженные файлы.
            check_date: Дата проверки в формате ``ДД.ММ.ГГГГ`` (необязательно).

        Returns:
            Результат загрузки со строками таблицы.

        Raises:
            HTTPException: 413 — превышены лимиты; 400 — неподдерживаемый формат.
        """
        documents = await _read_documents(files)
        parsed_date = settings.check_date
        if check_date:
            parsed_date = _parse_date(check_date)

        application.state.tn.load(documents, parsed_date)
        state: AppState = application.state.tn
        return UploadResult(
            documents=len(documents),
            contracts=len(state.resolutions),
            check_date=parsed_date,
            rows=_table_rows(state.resolutions),
            document_reports=_document_reports(state.analysis),
            proposals=[
                ProposalOut(
                    filename=proposal.filename,
                    description=proposal.description,
                    applicability=proposal.applicability,
                    reason=proposal.reason,
                    evidence=_evidence_out(proposal.evidence),
                )
                for proposal in state.analysis.proposals
            ],
        )

    @application.post("/upload", response_class=HTMLResponse)
    async def upload_page(
        request: Request,
        files: list[UploadFile] | None = None,
        check_date: str = Form(default=""),
    ) -> Any:
        """Загрузить комплект через форму и вернуть страницу с таблицей.

        Отдельный маршрут от ``/api/upload`` нужен потому, что форма в
        браузере должна привести к **странице с таблицей**, а не к JSON.
        API-маршрут сохранён для программных клиентов.

        Args:
            request: Объект запроса FastAPI.
            files: Загруженные файлы.
            check_date: Дата проверки в формате ``ДД.ММ.ГГГГ`` (необязательно).

        Returns:
            HTML-страница с таблицей условий.

        Raises:
            HTTPException: 413 — превышены лимиты; 400 — неподдерживаемый формат.
        """
        documents = await _read_documents(files or [])
        parsed_date = settings.check_date
        if check_date:
            parsed_date = _parse_date(check_date)

        application.state.tn.load(documents, parsed_date)
        return templates.TemplateResponse(
            request,
            "index.html",
            _page_context(application.state.tn),
        )

    @application.get("/api/checkruns")
    def checkruns() -> list[dict[str, Any]]:
        """История сверок: когда и по какому комплекту проверяли условия.

        Returns:
            Список запусков, новые первыми (пустой список, если хранилище
            выключено).
        """
        state: AppState = application.state.tn
        if state.storage is None:
            return []
        return [
            {
                "id": run.id,
                "check_date": run.check_date.isoformat(),
                "documents": list(run.documents),
                "created_at": run.created_at,
            }
            for run in state.storage.list_checkruns()
        ]

    @application.get("/api/documents")
    def documents() -> list[DocumentReportOut]:
        """Реестр загруженных документов: что с каждым из них произошло.

        Возвращает отчёт по **каждому** загруженному файлу — включая те,
        которые не стали строками таблицы: применённые допсоглашения,
        предложения и документы без номера договора. Для каждого указана
        причина, если условия по нему не применяются.

        Returns:
            Список отчётов по документам.
        """
        state: AppState = application.state.tn
        return _document_reports(state.analysis)

    @application.get("/api/table")
    def table() -> list[TableRow]:
        """Текущая таблица условий по договорам.

        Returns:
            Строки таблицы.
        """
        return _table_rows(application.state.tn.resolutions)

    @application.get("/api/resolutions")
    def resolutions() -> list[ResolutionOut]:
        """Полные итоги по договорам с основаниями и предложениями.

        Returns:
            Список итогов.
        """
        return [_resolution_out(resolution) for resolution in application.state.tn.resolutions]

    @application.get("/api/questions")
    def questions() -> dict[str, Any]:
        """Ответы на четыре вопроса пользователя.

        Returns:
            Словарь «ключ → ответ».
        """
        state: AppState = application.state.tn
        answers = answer_queries(state.resolutions)
        return {
            key: {
                "question": answer.question,
                "text": answer.text,
                "contract_no": answer.contract_no,
                "evidence": [
                    evidence.model_dump()
                    for item in answer.evidence
                    if (evidence := _evidence_out(item)) is not None
                ],
            }
            for key, answer in answers.items()
        }

    @application.get("/api/query")
    def query(q: str) -> dict[str, Any]:
        """Ответить на свободный текстовый запрос.

        Args:
            q: Текст запроса.

        Returns:
            Ответ либо 404, если запрос не распознан.
        """
        state: AppState = application.state.tn
        answer = answer_query(state.resolutions, q)
        if answer is None:
            raise HTTPException(
                status_code=404,
                detail="не удалось распознать запрос: укажите номер договора и условие",
            )
        return {
            "question": answer.question,
            "text": answer.text,
            "contract_no": answer.contract_no,
            "evidence": [
                evidence.model_dump()
                for item in answer.evidence
                if (evidence := _evidence_out(item)) is not None
            ],
        }

    @application.get(
        "/document/{document_id}/paragraph/{paragraph_index}", response_class=HTMLResponse
    )
    def document_paragraph(request: Request, document_id: str, paragraph_index: int) -> Any:
        """Открыть исходный документ с подсветкой нужного абзаца.

        Args:
            request: Объект запроса FastAPI.
            document_id: Идентификатор документа.
            paragraph_index: Номер пункта в документе.

        Returns:
            HTML-страница с исходным текстом и подсветкой.

        Raises:
            HTTPException: 404 — документ или пункт не найден.
        """
        state: AppState = application.state.tn
        found = state.document_by_id(document_id)
        if found is None:
            raise HTTPException(status_code=404, detail="документ не найден")
        filename, text = found

        clauses = split_into_clauses(build_paragraphs(text))
        target = next((c for c in clauses if c.index == paragraph_index), None)
        if target is None:
            raise HTTPException(status_code=404, detail="пункт не найден")

        return templates.TemplateResponse(
            request,
            "document.html",
            {
                "filename": filename,
                "clauses": clauses,
                "target_index": paragraph_index,
                "target_text": target.text,
            },
        )

    @application.get("/api/health")
    def health() -> dict[str, Any]:
        """Состояние приложения.

        Returns:
            Сведения о загруженных документах и настройках.
        """
        state: AppState = application.state.tn
        return {
            "status": "ok",
            "documents": len(state.documents),
            "contracts": len(state.resolutions),
            "check_date": state.check_date.isoformat(),
            "llm_enabled": settings.llm_enabled,
        }

    return application


def _parse_date(raw: str) -> date:
    """Разобрать дату в формате ``ДД.ММ.ГГГГ``.

    Args:
        raw: Исходная строка.

    Returns:
        Разобранная дата.

    Raises:
        HTTPException: 400 — формат не распознан.
    """
    parts = raw.strip().split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=400, detail=f"не удалось разобрать дату: {raw}")
    try:
        day, month, year = (int(part) for part in parts)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"не удалось разобрать дату: {raw}") from exc
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"дата не существует: {raw}") from exc


app = create_app()
