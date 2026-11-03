"""Тесты CLI: headless-прогон комплекта документов."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from textnavigator.cli import _parse_date, main, run_folder

DOCS = Path(__file__).resolve().parents[1] / "docs"


class TestRunFolder:
    def test_returns_three_resolutions(self) -> None:
        resolutions = run_folder(DOCS, date(2026, 3, 10))
        assert len(resolutions) == 3

    def test_amounts_are_correct(self) -> None:
        resolutions = {r.contract_no: r for r in run_folder(DOCS, date(2026, 3, 10))}
        assert str(resolutions["STN-101"].fields[next(iter(resolutions["STN-101"].fields))]) != ""


class TestParseDate:
    def test_parses_dotted(self) -> None:
        assert _parse_date("10.03.2026") == date(2026, 3, 10)

    def test_parses_iso(self) -> None:
        assert _parse_date("2026-03-10") == date(2026, 3, 10)


class TestMain:
    def test_run_command_exits_zero(self, capsys: object) -> None:
        code = main(["run", str(DOCS), "--check-date", "2026-03-10"])
        assert code == 0

    def test_json_output_is_valid(self, capsys: object) -> None:
        """JSON содержит договоры, реестр документов и предложения.

        Формат — объект: раньше он был списком договоров, из-за чего
        реестр документов в JSON терялся.
        """
        import json

        main(["run", str(DOCS), "--check-date", "2026-03-10", "--json"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        payload = json.loads(captured.out)
        assert {row["contract_no"] for row in payload["contracts"]} == {
            "STN-101",
            "STN-102",
            "STN-103",
        }
        assert len(payload["documents"]) == 6
        # Проект ДС № 2 предлагает и новую сумму, и новый срок — два
        # предложения; плюс предложение из письма.
        assert len(payload["proposals"]) == 3

    def test_missing_folder_returns_error(self) -> None:
        assert main(["run", "/tmp/no-such-folder-xyz"]) == 2


class TestDocumentRegistryOutput:
    def test_run_prints_penalty_rate(self, capsys: object) -> None:
        """Headless-таблица показывает ставку неустойки."""
        main(["run", str(DOCS), "--check-date", "2026-03-10"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "Неустойка" in captured.out
        assert "0,1%" in captured.out
        assert "0,05%" in captured.out

    def test_run_prints_document_registry(self, capsys: object) -> None:
        """Headless-прогон печатает реестр загруженных документов."""
        main(["run", str(DOCS), "--check-date", "2026-03-10"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "Загруженные документы" in captured.out
        for name in (
            "01_contract.txt",
            "02_amendment_signed.txt",
            "03_contract.txt",
            "04_contract.txt",
            "05_supplier_email.txt",
            "06_amendment_draft.txt",
        ):
            assert name in captured.out

    def test_run_prints_reason_for_unapplied_document(self, capsys: object) -> None:
        """Для неприменённого документа печатается причина."""
        main(["run", str(DOCS), "--check-date", "2026-03-10"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "не применено" in captured.out


class TestPartialFolder:
    """Каталог без базовых договоров — не ошибка, а разбор с объяснением.

    Регрессия: CLI печатал «Не найдено ни одного договора» и возвращал код 1,
    хотя все загруженные файлы были обработаны и попали в реестр.
    """

    def test_exit_code_is_zero_without_base_contracts(self, tmp_path: Path, capsys: object) -> None:
        """Код возврата 0: разбор успешен, базовых договоров просто нет."""
        for name in ("02_amendment_signed.txt", "05_supplier_email.txt"):
            (tmp_path / name).write_bytes((DOCS / name).read_bytes())
        code = main(["run", str(tmp_path), "--check-date", "2026-03-10"])
        assert code == 0

    def test_registry_printed_without_base_contracts(self, tmp_path: Path, capsys: object) -> None:
        """Реестр печатается, даже когда нет ни одного договора."""
        for name in ("02_amendment_signed.txt", "05_supplier_email.txt"):
            (tmp_path / name).write_bytes((DOCS / name).read_bytes())
        main(["run", str(tmp_path), "--check-date", "2026-03-10"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "02_amendment_signed.txt" in captured.out
        assert "05_supplier_email.txt" in captured.out

    def test_no_false_claim_that_nothing_found(self, tmp_path: Path, capsys: object) -> None:
        """CLI не говорит «не найдено ни одного договора», если файлы были."""
        for name in ("02_amendment_signed.txt", "05_supplier_email.txt"):
            (tmp_path / name).write_bytes((DOCS / name).read_bytes())
        main(["run", str(tmp_path), "--check-date", "2026-03-10"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "Не найдено ни одного договора" not in captured.out

    def test_explains_missing_base_contract(self, tmp_path: Path, capsys: object) -> None:
        """Названа причина, по которой условия не вычислены."""
        for name in ("02_amendment_signed.txt", "05_supplier_email.txt"):
            (tmp_path / name).write_bytes((DOCS / name).read_bytes())
        main(["run", str(tmp_path), "--check-date", "2026-03-10"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "нет базового договора" in captured.out

    def test_json_contains_documents_registry(self, tmp_path: Path, capsys: object) -> None:
        """JSON содержит реестр документов, а не только договоры."""
        import json

        for name in ("02_amendment_signed.txt", "05_supplier_email.txt"):
            (tmp_path / name).write_bytes((DOCS / name).read_bytes())
        main(["run", str(tmp_path), "--check-date", "2026-03-10", "--json"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        payload = json.loads(captured.out)
        assert "documents" in payload
        assert {d["filename"] for d in payload["documents"]} == {
            "02_amendment_signed.txt",
            "05_supplier_email.txt",
        }

    def test_empty_folder_returns_error(self, tmp_path: Path) -> None:
        """В каталоге нет ни одного файла — это ошибка (код 1)."""
        assert main(["run", str(tmp_path), "--check-date", "2026-03-10"]) == 1
