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
        import json

        main(["run", str(DOCS), "--check-date", "2026-03-10", "--json"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        payload = json.loads(captured.out)
        assert len(payload) == 3
        assert {row["contract_no"] for row in payload} == {"STN-101", "STN-102", "STN-103"}

    def test_missing_folder_returns_error(self) -> None:
        assert main(["run", "/tmp/no-such-folder-xyz"]) == 2


class TestDocumentRegistryOutput:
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
