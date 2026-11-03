"""Тесты извлечения ставки неустойки: главное — отсечение лимита.

Ключевые ловушки учебных документов:
- «Неустойка ... составляет **0,1%** ... но не более **10%**» — в одном пункте
  две цифры: суточная ставка и потолок. Потолок не является ставкой;
- «Ставка неустойки в тексте договора **не установлена**» — отсутствие
  значения, а не 0%;
- «... в том числе размер неустойки, остаются без изменений» (в ДС) —
  условие прежнее, новой ставки тут нет.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from textnavigator.application.extractors.penalty import extract_penalty
from textnavigator.domain.entities import FieldStatus
from textnavigator.infrastructure.paragraphs import build_paragraphs, split_into_clauses

DOCS = Path(__file__).resolve().parents[2] / "docs"


def clauses_of(name: str) -> list:
    text = (DOCS / name).read_text(encoding="utf-8")
    return split_into_clauses(build_paragraphs(text))


class TestExtractPenalty:
    def test_finds_daily_rate_in_contract(self) -> None:
        """Суточная ставка 0,1% извлекается из пункта 4.1."""
        result = extract_penalty(clauses_of("01_contract.txt"))
        assert result is not None
        assert result.value == Decimal("0.1")
        assert result.status is FieldStatus.ACCEPTED
        assert result.display == "0,1%"

    def test_evidence_points_to_clause_4_1(self) -> None:
        """Основание — пункт 4.1, а не «какой-то абзац»."""
        result = extract_penalty(clauses_of("01_contract.txt"))
        assert result is not None
        assert result.evidence is not None
        assert result.evidence.clause_no == "4.1"
        assert "неустойка" in result.evidence.quote.lower()

    def test_limit_is_rejected_not_taken_as_rate(self) -> None:
        """Лимит «не более 10%» — не ставка; ставка 0,1%."""
        result = extract_penalty(clauses_of("01_contract.txt"))
        assert result is not None
        assert result.value == Decimal("0.1")
        rejected = {candidate.value for candidate in result.rejected}
        assert any("10%" in value for value in rejected)

    def test_rejected_limit_has_reason(self) -> None:
        """Отклонённый лимит объясняет, почему он не ставка."""
        result = extract_penalty(clauses_of("01_contract.txt"))
        assert result is not None
        reasons = [candidate.reason for candidate in result.rejected]
        assert any("не более" in reason or "ограничение" in reason for reason in reasons)

    def test_second_contract_has_its_own_rate(self) -> None:
        """У другого договора своя ставка: 0,05%, а не 0,1%."""
        result = extract_penalty(clauses_of("03_contract.txt"))
        assert result is not None
        assert result.value == Decimal("0.05")
        assert result.display == "0,05%"

    def test_missing_rate_is_missing_not_zero(self) -> None:
        """«Не установлена» — «нет данных», а не 0%."""
        result = extract_penalty(clauses_of("04_contract.txt"))
        assert result is not None
        assert result.value is None
        assert result.status is FieldStatus.MISSING
        assert result.display == "нет данных"

    def test_missing_rate_explains_reason(self) -> None:
        """У «нет данных» есть причина — значение не выглядит выдуманным."""
        result = extract_penalty(clauses_of("04_contract.txt"))
        assert result is not None
        assert result.reason is not None
        assert "не установлена" in result.reason.lower()

    def test_amendment_without_change_gives_no_rate(self) -> None:
        """«Размер неустойки остаётся без изменений» — новой ставки нет."""
        result = extract_penalty(clauses_of("02_amendment_signed.txt"))
        assert result is None or result.value is None

    def test_no_penalty_returns_none(self) -> None:
        """Документ без неустойки не даёт поля."""
        assert extract_penalty([]) is None

    def test_rate_is_decimal_not_float(self) -> None:
        """Ставка считается в Decimal: float дал бы погрешность."""
        result = extract_penalty(clauses_of("03_contract.txt"))
        assert result is not None
        assert isinstance(result.value, Decimal)
        assert not isinstance(result.value, float)

    @pytest.mark.parametrize(
        "text",
        [
            "4.1. Ответственность сторон определяется в соответствии с законодательством.",
            "4.1. НДС начисляется в размере 20% от стоимости поставки.",
        ],
    )
    def test_unrelated_percent_is_not_a_penalty(self, text: str) -> None:
        """Процент без маркера неустойки — не ставка неустойки."""
        result = extract_penalty(split_into_clauses(build_paragraphs(text)))
        assert result is None or result.value is None
