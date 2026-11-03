"""Тесты хранилища SQLite: запись при аплоаде, чтение при старте.

Проверяется главное свойство P3: комплект документов, загруженный до
перезапуска сервера, **не теряется** — он читается из базы и снова
показывается в таблице.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from textnavigator.infrastructure.storage import (
    CheckRun,
    DocumentRecord,
    Storage,
    compute_hash,
)
from textnavigator.presentation.api import create_app

DOCS = Path(__file__).resolve().parents[1] / "docs"


def _files() -> list[tuple[str, tuple[str, bytes, str]]]:
    """Собрать загружаемые файлы из учебного комплекта.

    Returns:
        Список кортежей для загрузки в формате httpx.
    """
    return [
        ("files", (path.name, path.read_bytes(), "text/plain"))
        for path in sorted(DOCS.glob("*.txt"))
    ]


def make_record(name: str = "contract.txt", text: str = "Договор") -> DocumentRecord:
    """Собрать запись документа для теста.

    Args:
        name: Имя файла.
        text: Текст документа.

    Returns:
        Запись документа.
    """
    payload = text.encode("utf-8")
    return DocumentRecord(
        filename=name,
        content_hash=compute_hash(payload),
        format="txt",
        text=text,
    )


@pytest.fixture
def storage(tmp_path: Path) -> Storage:
    """Хранилище в временном каталоге.

    Args:
        tmp_path: Временный каталог теста.

    Returns:
        Хранилище с пустой базой.
    """
    return Storage(tmp_path / "data" / "textnavigator.db")


class TestStorage:
    def test_creates_database_and_parent_dir(self, tmp_path: Path) -> None:
        """База и её каталог создаются автоматически."""
        path = tmp_path / "nested" / "dir" / "base.db"
        Storage(path)
        assert path.exists()

    def test_save_and_load_documents(self, storage: Storage) -> None:
        """Документы сохраняются и читаются обратно."""
        storage.save_documents([make_record("a.txt", "Первый"), make_record("b.txt", "Второй")])
        loaded = storage.load_latest_documents()
        assert [item.filename for item in loaded] == ["a.txt", "b.txt"]
        assert loaded[0].text == "Первый"

    def test_empty_database_returns_no_documents(self, storage: Storage) -> None:
        """Пустая база — пустой список, а не ошибка."""
        assert storage.load_latest_documents() == []

    def test_document_text_is_preserved(self, storage: Storage) -> None:
        """Канонический текст сохраняется без изменений."""
        text = "2.1. Общая стоимость поставки составляет 840 000 рублей."
        storage.save_documents([make_record("c.txt", text)])
        assert storage.load_latest_documents()[0].text == text

    def test_hash_is_stable(self) -> None:
        """Хэш одинакового содержимого совпадает."""
        assert compute_hash(b"abc") == compute_hash(b"abc")
        assert compute_hash(b"abc") != compute_hash(b"abd")

    def test_checkrun_is_saved_with_fields(self, storage: Storage) -> None:
        """Запуск сверки сохраняется вместе с извлечёнными условиями."""
        run_id = storage.save_checkrun(
            check_date=date(2026, 3, 10),
            documents=["a.txt", "b.txt"],
            fields=[
                (
                    "STN-101",
                    "amount",
                    "1380000",
                    "1 380 000 ₽",
                    "accepted",
                    "a.txt",
                    "2.1",
                    "цитата",
                ),
                ("STN-101", "penalty_rate", "0.1", "0,1%", "accepted", "a.txt", "4.1", "цитата 2"),
            ],
        )
        assert run_id > 0
        runs = storage.list_checkruns()
        assert len(runs) == 1
        assert runs[0].check_date == date(2026, 3, 10)
        assert runs[0].documents == ("a.txt", "b.txt")

    def test_checkruns_are_ordered_newest_first(self, storage: Storage) -> None:
        """История сверок: новые первыми."""
        storage.save_checkrun(date(2026, 3, 1), ["a.txt"], [])
        storage.save_checkrun(date(2026, 3, 10), ["a.txt"], [])
        runs = storage.list_checkruns()
        assert runs[0].check_date == date(2026, 3, 10)
        assert runs[1].check_date == date(2026, 3, 1)

    def test_limit_is_respected(self, storage: Storage) -> None:
        """История ограничивается по размеру."""
        for day in range(1, 6):
            storage.save_checkrun(date(2026, 3, day), ["a.txt"], [])
        assert len(storage.list_checkruns(limit=2)) == 2

    def test_data_survives_reopen(self, storage: Storage, tmp_path: Path) -> None:
        """База переживает переоткрытие — как перезапуск процесса."""
        storage.save_documents([make_record("a.txt", "Договор")])
        storage.save_checkrun(date(2026, 3, 10), ["a.txt"], [])

        reopened = Storage(tmp_path / "data" / "textnavigator.db")
        assert [item.filename for item in reopened.load_latest_documents()] == ["a.txt"]
        assert len(reopened.list_checkruns()) == 1

    def test_fields_are_stored_with_evidence(self, storage: Storage) -> None:
        """Условия сохраняются с основанием: без цитаты значение бесполезно."""
        import sqlite3

        storage.save_checkrun(
            date(2026, 3, 10),
            ["a.txt"],
            [("STN-101", "amount", "1380000", "1 380 000 ₽", "accepted", "a.txt", "2.1", "цитата")],
        )
        with sqlite3.connect(storage.path) as connection:
            row = connection.execute(
                "SELECT contract_no, field, filename, clause_no, quote FROM fields"
            ).fetchone()
        assert row == ("STN-101", "amount", "a.txt", "2.1", "цитата")

    def test_missing_value_is_stored_as_null(self, storage: Storage) -> None:
        """«Нет данных» сохраняется как NULL, а не как строка."""
        import sqlite3

        storage.save_checkrun(
            date(2026, 3, 10),
            ["a.txt"],
            [("STN-103", "amount", None, "нет данных", "missing", None, None, None)],
        )
        with sqlite3.connect(storage.path) as connection:
            row = connection.execute("SELECT value, status FROM fields").fetchone()
        assert row == (None, "missing")


class TestAppPersistence:
    """Загрузка сохраняется в базу и восстанавливается после перезапуска."""

    def test_upload_writes_to_storage(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """После аплоада комплект лежит в базе."""
        monkeypatch.setenv("TN_DB_PATH", str(tmp_path / "tn.db"))
        client = TestClient(create_app())
        client.post("/api/upload", files=_files())

        with sqlite3.connect(tmp_path / "tn.db") as connection:
            count = connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        assert count == 6

    def test_state_survives_restart(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """После перезапуска сервера таблица восстановлена из базы."""
        monkeypatch.setenv("TN_DB_PATH", str(tmp_path / "tn.db"))
        first = TestClient(create_app())
        first.post("/api/upload", files=_files())

        second = TestClient(create_app())
        rows = second.get("/api/table").json()
        assert len(rows) == 3
        assert {row["contract_no"] for row in rows} == {"STN-101", "STN-102", "STN-103"}

    def test_restored_values_are_correct(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Восстановленные значения совпадают с исходными."""
        monkeypatch.setenv("TN_DB_PATH", str(tmp_path / "tn.db"))
        TestClient(create_app()).post("/api/upload", files=_files())

        rows = TestClient(create_app()).get("/api/table").json()
        by_contract = {row["contract_no"]: row for row in rows}
        assert by_contract["STN-101"]["amount"] == "1 380 000 ₽"
        assert by_contract["STN-102"]["penalty"] == "0,05%"
        assert by_contract["STN-103"]["amount"] == "нет данных"

    def test_checkrun_history_is_exposed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """История сверок доступна через API."""
        monkeypatch.setenv("TN_DB_PATH", str(tmp_path / "tn.db"))
        client = TestClient(create_app())
        client.post("/api/upload", files=_files())

        runs = client.get("/api/checkruns").json()
        assert len(runs) >= 1
        assert runs[0]["check_date"] == "2026-03-10"
        assert "01_contract.txt" in runs[0]["documents"]

    def test_storage_disabled_without_db_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Без ``TN_DB_PATH`` приложение работает в памяти, как раньше."""
        monkeypatch.delenv("TN_DB_PATH", raising=False)
        client = TestClient(create_app())
        assert client.post("/api/upload", files=_files()).status_code == 200
        assert client.get("/api/checkruns").json() == []

    def test_fields_are_saved_with_evidence(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """В базу пишутся значения с цитатами, а не только идентификаторы."""
        monkeypatch.setenv("TN_DB_PATH", str(tmp_path / "tn.db"))
        TestClient(create_app()).post("/api/upload", files=_files())

        with sqlite3.connect(tmp_path / "tn.db") as connection:
            rows = connection.execute(
                "SELECT field, filename, quote FROM fields "
                "WHERE field = 'amount' AND contract_no = 'STN-101'"
            ).fetchall()
        assert rows
        assert rows[0][1] is not None
        assert rows[0][2] is not None
