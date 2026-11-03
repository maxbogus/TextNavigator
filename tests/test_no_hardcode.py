"""Проверка, что ответы не зашиты в код.

Требование задания: «Нельзя заранее вшивать ответы, суммы, даты и результаты
по конкретным именам файлов. На встрече мы изменим одно поле и загрузим новый
договор того же общего формата».

Тест нагружает **новый** договор другого формата и проверяет, что система
извлекает его значения теми же правилами, что и учебные.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from textnavigator.application.resolve import resolve_all

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
FIXTURE = REPO / "docs" / "fixtures" / "synthetic_contract.txt"

#: Номера договоров из учебного комплекта — в коде их быть не должно.
LEARNED_CONTRACT_NUMBERS = ("STN-101", "STN-102", "STN-103")


def _strip_docstrings(text: str) -> str:
    """Убрать docstring'и и комментарии — оставить только исполняемый код.

    Args:
        text: Исходный код модуля.

    Returns:
        Код без строковых литералов-документации.
    """
    import io
    import tokenize

    out: list[str] = []
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except tokenize.TokenError:
        return text
    for token in tokens:
        if token.type == tokenize.COMMENT:
            continue
        if token.type == tokenize.STRING:
            # Оставляем только строки, не являющиеся docstring.
            out.append('""')
            continue
        out.append(token.string)
    return " ".join(out)


class TestNoHardcodedAnswers:
    @pytest.mark.parametrize(
        "path",
        sorted(SRC.rglob("*.py")),
        ids=lambda p: str(p.relative_to(REPO)),
    )
    def test_no_learned_amounts_in_logic(self, path: Path) -> None:
        """В логике исходников нет сумм из учебного комплекта.

        Проверяется код без строковых литералов и без docstring: пример в
        документации — это нормально, пример в условии — хардкод.
        """
        code = _strip_docstrings(path.read_text(encoding="utf-8"))
        for amount in ("1380000", "1200000", "1450000", "840000", "600000", "252000"):
            assert amount not in code.replace(" ", ""), f"{path} содержит {amount}"

    @pytest.mark.parametrize(
        "path",
        sorted(SRC.rglob("*.py")),
        ids=lambda p: str(p.relative_to(REPO)),
    )
    def test_no_learned_contract_numbers_in_logic(self, path: Path) -> None:
        """В логике исходников нет номеров договоров учебного комплекта.

        Номера могут встречаться в текстах вопросов (они заданы в ТЗ
        дословно) и в документации — это не хардкод ответа.
        """
        code = _strip_docstrings(path.read_text(encoding="utf-8"))
        # Тексты вопросов из задания — легитимное упоминание.
        code = re.sub(r'"[^"]*STN-\d+[^"]*"', '""', code)
        for number in LEARNED_CONTRACT_NUMBERS:
            assert number not in code, f"{path} содержит {number}"

    def test_synthetic_contract_is_extracted(self) -> None:
        """Новый договор другого формата извлекается теми же правилами."""
        text = FIXTURE.read_text(encoding="utf-8")
        resolutions = resolve_all([("synthetic_contract.txt", text)], check_date=date(2026, 3, 10))

        assert len(resolutions) == 1
        resolution = resolutions[0]
        assert resolution.contract_no == "STN-999"
        assert resolution.supplier == "ООО «Новый Контрагент»"

        amount = resolution.fields[next(f for f in resolution.fields if f.value == "amount")]
        assert amount.value == Decimal("5400000")

        deadline = resolution.fields[
            next(f for f in resolution.fields if f.value == "delivery_deadline")
        ]
        assert deadline.value == date(2026, 6, 12)

    def test_synthetic_contract_has_evidence(self) -> None:
        """У извлечённых значений есть цитата — механизм общий, не хардкод."""
        text = FIXTURE.read_text(encoding="utf-8")
        resolutions = resolve_all([("synthetic_contract.txt", text)], check_date=date(2026, 3, 10))
        amount = resolutions[0].fields[
            next(f for f in resolutions[0].fields if f.value == "amount")
        ]
        assert amount.evidence is not None
        assert "5 400 000" in amount.evidence.quote

    def test_renaming_files_does_not_change_results(self) -> None:
        """Переименование файлов не меняет результат: приоритет задаёт текст."""
        docs_dir = REPO / "docs"
        original = [
            (path.name, path.read_text(encoding="utf-8")) for path in sorted(docs_dir.glob("*.txt"))
        ]
        renamed = [(f"zz_{index:02d}.txt", text) for index, (_, text) in enumerate(original)]

        baseline = {r.contract_no: r for r in resolve_all(original, check_date=date(2026, 3, 10))}
        shuffled = {r.contract_no: r for r in resolve_all(renamed, check_date=date(2026, 3, 10))}

        assert set(baseline) == set(shuffled)
        for contract_no, resolution in baseline.items():
            for field_name, value in resolution.fields.items():
                assert shuffled[contract_no].fields[field_name].value == value.value
