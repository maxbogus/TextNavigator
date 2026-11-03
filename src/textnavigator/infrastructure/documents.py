"""Приём загруженных документов: байты → канонический текст.

Поддерживаются три формата:

- **TXT** — UTF-8, как раньше;
- **PDF** — текстовый слой через ``pypdf``;
- **DOCX** — абзацы через ``python-docx``.

Формат определяется **magic-байтами**, а не расширением: имя файла задаёт
пользователь, а содержимое — факт. Расширение используется только как
подсказка, чтобы не тратить время на разбор заведомо чужого формата.

Главная тонкость — PDF. Текстовый слой PDF не сохраняет пустые строки и
переносит длинные строки по ширине страницы. Из-за этого пункт договора
может разорваться на две части, а цитата перестаёт дословно совпадать с
исходником — рушится проверяемость значений. Поэтому мягкие переносы
**склеиваются** обратно: строка, которая не начинается с номера пункта,
продолжает предыдущую.

После конвертации извлечённый текст становится **каноническим источником**:
все смещения и цитаты считаются по нему, поэтому «переход к абзацу» и
проверка цитаты работают для PDF так же, как для TXT.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from zipfile import BadZipFile

__all__ = [
    "DocumentFormat",
    "DocumentParseError",
    "ParsedDocument",
    "convert_to_text",
    "detect_format",
]


class DocumentFormat(StrEnum):
    """Поддерживаемые форматы загружаемых документов."""

    TXT = "txt"
    PDF = "pdf"
    DOCX = "docx"


class DocumentParseError(ValueError):
    """Файл не удалось разобрать как документ поддерживаемого формата."""


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """Результат разбора загруженного файла.

    Attributes:
        filename: Отображаемое имя файла.
        format: Формат исходного файла.
        text: Канонический текст документа.
    """

    filename: str
    format: DocumentFormat
    text: str


#: Magic-байты форматов: сигнатура файла, а не его имя.
_PDF_MAGIC = b"%PDF-"
_DOCX_MAGIC = b"PK\x03\x04"

#: Номер пункта в начале строки: «4.1.», «3.».
_CLAUSE_START_RE = re.compile(r"^\s*\d+(?:\.\d+)*\.?\s")

#: Разделители строк: Windows и старые Mac.
_NEWLINES_RE = re.compile(r"\r\n|\r")


def detect_format(payload: bytes) -> DocumentFormat:
    """Определить формат файла по его содержимому.

    Args:
        payload: Байты файла.

    Returns:
        Формат файла.
    """
    if payload.startswith(_PDF_MAGIC):
        return DocumentFormat.PDF
    if payload.startswith(_DOCX_MAGIC):
        return DocumentFormat.DOCX
    return DocumentFormat.TXT


def _unwrap_soft_breaks(text: str) -> str:
    """Склеить мягкие переносы, оставшиеся от вёрстки PDF.

    В PDF длинный пункт переносится по ширине страницы: «2.1 ... составляет
    840 000 рублей, / включая НДС». Без склейки пункт разорвался бы на две
    части, и цитата перестала бы дословно совпадать с исходником.

    Важно отличать перенос от новой строки шапки. Перенос — продолжение
    **внутри пункта**, поэтому склеиваются только строки после строки с
    номером пункта. Строки шапки (до первого пункта) сохраняются как есть.

    Каждый пункт отделяется пустой строкой: в PDF пустых строк нет вообще,
    а нарезка на абзацы опирается именно на них. Без этого заголовок
    договора приклеился бы к первому пункту и потерялся.

    Args:
        text: Текст с разрывами строк.

    Returns:
        Текст со склеенными переносами и восстановленными блоками.
    """
    raw_lines = [line.strip() for line in text.split("\n")]
    raw_lines = [line for line in raw_lines if line]

    # Где начинаются пункты: до первого номера — шапка документа.
    first_clause = next(
        (index for index, line in enumerate(raw_lines) if _CLAUSE_START_RE.match(line)),
        len(raw_lines),
    )

    blocks: list[str] = []
    header = raw_lines[:first_clause]
    if header:
        blocks.append("\n".join(header))

    current: list[str] = []
    for line in raw_lines[first_clause:]:
        if _CLAUSE_START_RE.match(line):
            if current:
                blocks.append(" ".join(current))
            current = [line]
            continue
        if not current:
            # Продолжение без номера пункта: такого в договорах нет, но
            # текст не должен теряться — присоединяем к предыдущему блоку.
            if blocks:
                blocks[-1] = f"{blocks[-1]} {line}"
                continue
            current = [line]
            continue
        current.append(line)
    if current:
        blocks.append(" ".join(current))

    return "\n\n".join(blocks)


def _normalize_text(text: str) -> str:
    """Привести текст к каноническому виду.

    Убираются лишние пробелы в концах строк и нормализуются переводы строк.
    Пустые строки **сохраняются**: по ним нарезка на абзацы понимает, где
    кончается один блок и начинается другой.

    Args:
        text: Исходный текст.

    Returns:
        Нормализованный текст.
    """
    normalized = _NEWLINES_RE.sub("\n", text)
    normalized = "\n".join(line.rstrip() for line in normalized.split("\n"))
    return normalized.strip("\n")


def _pdf_to_text(payload: bytes) -> str:
    """Извлечь текст из PDF.

    Args:
        payload: Байты PDF-файла.

    Returns:
        Текст документа.

    Raises:
        DocumentParseError: PDF не читается или не содержит текста.
    """
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as exc:  # pragma: no cover - зависимость объявлена в pyproject
        raise DocumentParseError("не установлена библиотека pypdf") from exc

    try:
        reader = PdfReader(BytesIO(payload))
        pages = [page.extract_text() or "" for page in reader.pages]
    except (PdfReadError, OSError, ValueError) as exc:
        raise DocumentParseError(f"не удалось прочитать PDF: {exc}") from exc

    text = "\n".join(pages)
    if not text.strip():
        raise DocumentParseError(
            "PDF не содержит текстового слоя (вероятно, это скан): OCR не поддерживается"
        )
    return text


def _docx_to_text(payload: bytes) -> str:
    """Извлечь текст из DOCX.

    Args:
        payload: Байты DOCX-файла.

    Returns:
        Текст документа.

    Raises:
        DocumentParseError: DOCX не читается или не содержит текста.
    """
    try:
        import docx
        from docx.opc.exceptions import PackageNotFoundError
    except ImportError as exc:  # pragma: no cover - зависимость объявлена в pyproject
        raise DocumentParseError("не установлена библиотека python-docx") from exc

    try:
        document = docx.Document(BytesIO(payload))
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
    except (PackageNotFoundError, BadZipFile, KeyError, OSError, ValueError) as exc:
        raise DocumentParseError(f"не удалось прочитать DOCX: {exc}") from exc

    text = "\n".join(paragraphs)
    if not text.strip():
        raise DocumentParseError("DOCX не содержит текста")
    return text


def convert_to_text(filename: str, payload: bytes) -> ParsedDocument:
    """Превратить загруженный файл в канонический текст.

    Args:
        filename: Отображаемое имя файла.
        payload: Байты файла.

    Returns:
        Разобранный документ с текстом и исходным форматом.

    Raises:
        DocumentParseError: Файл не удалось разобрать.
    """
    file_format = detect_format(payload)

    if file_format is DocumentFormat.TXT:
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DocumentParseError(f"файл не в UTF-8: {filename}") from exc
        return ParsedDocument(filename=filename, format=file_format, text=_normalize_text(text))

    raw = _pdf_to_text(payload) if file_format is DocumentFormat.PDF else _docx_to_text(payload)

    # Мягкие переносы склеиваются только для PDF: в TXT и DOCX переносы
    # строк означают структуру документа, и их склейка сломала бы нарезку
    # на пункты.
    if file_format is DocumentFormat.PDF:
        raw = _unwrap_soft_breaks(raw)
    return ParsedDocument(filename=filename, format=file_format, text=_normalize_text(raw))
