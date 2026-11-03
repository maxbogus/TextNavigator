"""Хранилище загруженных комплектов документов: SQLite.

Зачем. Пока состояние живёт в памяти процесса, после перезапуска сервера
закупщик теряет загруженный комплект и вынужден загружать его заново. Кроме
того, не видно **истории сверок**: когда одну и ту же дату проверяли и что
тогда изменилось.

Хранилище решает обе задачи и не требует отдельного сервиса: SQLite входит
в стандартную библиотеку Python, а в Docker данные живут в именованном
volume и переживают пересборку образа.

Схема:

- ``documents`` — загруженные файлы: имя, канонический текст, хэш, тип;
- ``checkruns`` — запуски сверки: дата проверки и состав комплекта;
- ``fields`` — извлечённые условия со значениями и цитатами.

Если путь к базе не задан (``TN_DB_PATH`` пуст), хранилище **выключено**:
приложение работает как раньше, в памяти. Это осознанный режим — тесты не
должны зависеть от файловой системы.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

__all__ = ["CheckRun", "DocumentRecord", "Storage", "compute_hash"]

#: Схема базы. Создаётся один раз, идемпотентно.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id      INTEGER NOT NULL,
    filename      TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    format        TEXT NOT NULL,
    text          TEXT NOT NULL,
    uploaded_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS checkruns (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    check_date   TEXT NOT NULL,
    documents    TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS fields (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    checkrun_id    INTEGER NOT NULL REFERENCES checkruns(id) ON DELETE CASCADE,
    contract_no    TEXT NOT NULL,
    field          TEXT NOT NULL,
    value          TEXT,
    display        TEXT NOT NULL,
    status         TEXT NOT NULL,
    filename       TEXT,
    clause_no      TEXT,
    quote          TEXT
);

CREATE INDEX IF NOT EXISTS idx_fields_checkrun ON fields(checkrun_id);
CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(content_hash);
CREATE INDEX IF NOT EXISTS idx_documents_batch ON documents(batch_id);
"""


def compute_hash(payload: bytes) -> str:
    """Вычислить хэш содержимого файла.

    Args:
        payload: Байты файла.

    Returns:
        SHA-256 в hex-форме.
    """
    return hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True, slots=True)
class DocumentRecord:
    """Загруженный документ в хранилище.

    Attributes:
        filename: Имя файла.
        content_hash: Хэш содержимого.
        format: Формат файла.
        text: Канонический текст документа.
    """

    filename: str
    content_hash: str
    format: str
    text: str


@dataclass(frozen=True, slots=True)
class CheckRun:
    """Запуск сверки условий.

    Attributes:
        id: Идентификатор запуска.
        check_date: Дата, на которую считались условия.
        documents: Имена документов комплекта.
        created_at: Время создания записи.
    """

    id: int
    check_date: date
    documents: tuple[str, ...]
    created_at: str


class Storage:
    """Хранилище комплектов документов в SQLite.

    Attributes:
        path: Путь к файлу базы.
    """

    def __init__(self, path: str | Path) -> None:
        """Создать хранилище и подготовить схему.

        Args:
            path: Путь к файлу SQLite.
        """
        self.path = Path(path)
        if not self.path.parent.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        """Открыть соединение с базой.

        Returns:
            Соединение с включёнными внешними ключами.
        """
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        """Создать таблицы, если их ещё нет."""
        with self._connect() as connection:
            connection.executescript(_SCHEMA)

    def save_documents(self, documents: Iterable[DocumentRecord]) -> None:
        """Сохранить загруженный комплект документов.

        Все документы получают общий ``batch_id``: так комплект, загруженный
        одной операцией, читается обратно целиком, а не по одному файлу.

        Args:
            documents: Загруженные документы.
        """
        items = list(documents)
        if not items:
            return
        with self._connect() as connection:
            cursor = connection.execute(
                "SELECT COALESCE(MAX(batch_id), 0) + 1 AS next FROM documents"
            )
            batch_id = int(cursor.fetchone()["next"])
            connection.executemany(
                "INSERT INTO documents (batch_id, filename, content_hash, format, text) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (batch_id, item.filename, item.content_hash, item.format, item.text)
                    for item in items
                ],
            )

    def load_latest_documents(self) -> list[DocumentRecord]:
        """Загрузить документы последнего загруженного комплекта.

        Берётся комплект с самой поздней загрузкой; внутри него — все
        документы этой загрузки.

        Returns:
            Список документов (пустой, если база пуста).
        """
        with self._connect() as connection:
            latest = connection.execute(
                "SELECT batch_id FROM documents ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if latest is None:
                return []
            rows = connection.execute(
                "SELECT filename, content_hash, format, text FROM documents "
                "WHERE batch_id = ? ORDER BY id",
                (latest["batch_id"],),
            ).fetchall()
        return [
            DocumentRecord(
                filename=row["filename"],
                content_hash=row["content_hash"],
                format=row["format"],
                text=row["text"],
            )
            for row in rows
        ]

    def save_checkrun(
        self,
        check_date: date,
        documents: Iterable[str],
        fields: Iterable[tuple[str, str, str | None, str, str, str | None, str | None, str | None]],
    ) -> int:
        """Сохранить запуск сверки и извлечённые условия.

        Args:
            check_date: Дата проверки.
            documents: Имена документов комплекта.
            fields: Кортежи (договор, поле, значение, отображение, статус,
                файл-основание, номер пункта, цитата).

        Returns:
            Идентификатор созданного запуска.
        """
        names = ",".join(documents)
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO checkruns (check_date, documents) VALUES (?, ?)",
                (check_date.isoformat(), names),
            )
            checkrun_id = int(cursor.lastrowid or 0)
            connection.executemany(
                "INSERT INTO fields "
                "(checkrun_id, contract_no, field, value, display, status, filename, clause_no, quote) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(checkrun_id, *row) for row in fields],
            )
        return checkrun_id

    def list_checkruns(self, limit: int = 20) -> list[CheckRun]:
        """Получить историю сверок, новые первыми.

        Args:
            limit: Максимальное число записей.

        Returns:
            Список запусков.
        """
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, check_date, documents, created_at FROM checkruns "
                "ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            CheckRun(
                id=row["id"],
                check_date=date.fromisoformat(row["check_date"]),
                documents=tuple(name for name in row["documents"].split(",") if name),
                created_at=row["created_at"],
            )
            for row in rows
        ]
