"""Нарезка документа на абзацы и пункты с сохранением смещений в исходном тексте.

Смещения (``start``/``end``) — то, что делает цитату проверяемой: значение
извлекается не из абстрактного «документа», а из конкретного участка исходника,
и по этому участку можно вернуться к тексту.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

__all__ = [
    "Clause",
    "Paragraph",
    "build_paragraphs",
    "normalize_for_match",
    "slice_source",
    "split_into_clauses",
]

#: Номер пункта в начале абзаца: «2.1.», «3.», «1.1.».
_CLAUSE_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)\.?\s")

_QUOTE_TRANSLATION = str.maketrans(
    {
        "«": '"',
        "»": '"',
        "„": '"',
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
        "–": "-",
        "—": "-",
        " ": " ",
    }
)


@dataclass(frozen=True, slots=True)
class Paragraph:
    """Блок текста документа с якорями в исходном тексте.

    Блок — это часть текста между пустыми строками. Он может содержать
    несколько пунктов договора подряд («3.1. ...» и «3.2. ...» без пустой
    строки между ними), поэтому для извлечения блок делится дальше на пункты
    функцией :func:`split_into_clauses`.

    Attributes:
        index: Порядковый номер блока в документе (с нуля).
        text: Текст блока без окружающих пустых строк.
        start: Смещение начала блока в исходном тексте.
        end: Смещение конца блока в исходном тексте.
    """

    index: int
    text: str
    start: int
    end: int

    @property
    def clause_no(self) -> str | None:
        """Номер пункта (``2.1``, ``3``) из начала блока, если он есть."""
        match = _CLAUSE_RE.match(self.text)
        if match is None:
            return None
        return match.group(1)

    @property
    def label(self) -> str:
        """Человекочитаемая метка блока для интерфейса."""
        clause = self.clause_no
        if clause is not None:
            return f"п. {clause}"
        return f"абз. {self.index + 1}"


@dataclass(frozen=True, slots=True)
class Clause:
    """Пункт договора с якорями в исходном тексте.

    Пункт — единица извлечения: именно он цитируется и именно на него
    ссылается допсоглашение («Пункт 2.1 договора изложить в следующей
    редакции»).

    Attributes:
        index: Порядковый номер пункта в документе (с нуля).
        text: Текст пункта.
        start: Смещение начала в исходном тексте.
        end: Смещение конца в исходном тексте.
        block_index: Номер блока, в котором находится пункт.
        clause_no: Номер пункта (``2.1``), если он есть.
    """

    index: int
    text: str
    start: int
    end: int
    block_index: int
    clause_no: str | None = None

    @property
    def label(self) -> str:
        """Человекочитаемая метка пункта для интерфейса."""
        if self.clause_no is not None:
            return f"п. {self.clause_no}"
        return f"абз. {self.block_index + 1}"


def build_paragraphs(text: str) -> list[Paragraph]:
    """Разбить текст на абзацы по пустым строкам.

    Одиночные переводы строк внутри логического абзаца сохраняются: договор
    может содержать список условий, разбитый переводами строк.

    Args:
        text: Полный текст документа.

    Returns:
        Список абзацев с точными смещениями в исходном тексте.
    """
    paragraphs: list[Paragraph] = []
    index = 0
    cursor = 0
    length = len(text)

    while cursor < length:
        # Пропускаем пустые строки между абзацами.
        while cursor < length and text[cursor] in " \t\r\n":
            cursor += 1
        if cursor >= length:
            break

        start = cursor
        # Идём до пустой строки (две новые строки подряд) или конца текста.
        while cursor < length:
            if text[cursor] == "\n" and cursor + 1 < length and text[cursor + 1] == "\n":
                break
            if text[cursor] == "\n" and cursor + 1 == length:
                break
            cursor += 1

        end = cursor
        # Срезаем хвостовые пробелы, сохраняя смещение начала.
        while end > start and text[end - 1] in " \t\r":
            end -= 1

        if end > start:
            paragraphs.append(Paragraph(index=index, text=text[start:end], start=start, end=end))
            index += 1

        # Перешагиваем пустую строку-разделитель.
        while cursor < length and text[cursor] in "\n\r":
            cursor += 1

    return paragraphs


def normalize_for_match(text: str) -> str:
    """Нормализовать текст для сравнения: регистр, пробелы, кавычки.

    Используется, чтобы найти цитату в исходнике, даже если она пришла с
    другими пробелами или типографскими кавычками.

    Args:
        text: Исходный текст.

    Returns:
        Нормализованный текст.
    """
    folded = unicodedata.normalize("NFKC", text)
    folded = folded.translate(_QUOTE_TRANSLATION)
    folded = re.sub(r"\s+", " ", folded)
    return folded.strip().lower()


def slice_source(text: str, start: int, end: int) -> str:
    """Вырезать фрагмент исходного текста по смещениям.

    Args:
        text: Исходный текст.
        start: Начало фрагмента.
        end: Конец фрагмента.

    Returns:
        Фрагмент текста.

    Raises:
        ValueError: Смещения выходят за границы текста.
    """
    if start < 0 or end > len(text) or start > end:
        raise ValueError(f"смещения вне текста: [{start}, {end}) при длине {len(text)}")
    return text[start:end]


def split_into_clauses(blocks: list[Paragraph]) -> list[Clause]:
    """Разделить блоки на пункты договора.

    В учебных документах пункты идут подряд, без пустой строки между ними:
    «3.1. Поставщик обязуется поставить ...» и «3.2. Дата приемки может
    отличаться ...». Если не разделить их, маркеры одного пункта повлияют на
    извлечение из другого — авансовый платеж будет принят за стоимость.

    Args:
        blocks: Блоки текста документа.

    Returns:
        Список пунктов с точными смещениями в исходном тексте.
    """
    clauses: list[Clause] = []
    index = 0

    for block in blocks:
        # Ищем начала пунктов внутри блока: «2.1. » в начале строки.
        starts: list[tuple[int, str]] = []
        offset = 0
        for line in block.text.splitlines(keepends=True):
            stripped = line.lstrip()
            match = _CLAUSE_RE.match(stripped)
            if match is not None:
                starts.append((offset + (len(line) - len(stripped)), match.group(1)))
            offset += len(line)

        if not starts:
            clauses.append(
                Clause(
                    index=index,
                    text=block.text,
                    start=block.start,
                    end=block.end,
                    block_index=block.index,
                    clause_no=None,
                )
            )
            index += 1
            continue

        for position, (relative_start, clause_no) in enumerate(starts):
            if position + 1 < len(starts):
                relative_end = starts[position + 1][0]
            else:
                relative_end = len(block.text)
            text = block.text[relative_start:relative_end].strip()
            if not text:
                continue
            # Смещение абзаца: начало блока + относительное начало пункта.
            leading = len(block.text[relative_start:]) - len(block.text[relative_start:].lstrip())
            absolute_start = block.start + relative_start + leading
            absolute_end = absolute_start + len(text)
            clauses.append(
                Clause(
                    index=index,
                    text=text,
                    start=absolute_start,
                    end=absolute_end,
                    block_index=block.index,
                    clause_no=clause_no,
                )
            )
            index += 1

    return clauses
