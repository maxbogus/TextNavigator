"""ReDoS: регулярные правила не должны зависать на враждебном тексте.

Все регулярные выражения собираются автоматически из модулей с правилами —
чтобы новый экстрактор не мог остаться непроверенным.
"""

from __future__ import annotations

import contextlib
import re
import time
from types import ModuleType

import pytest

from textnavigator.application import classify
from textnavigator.application.extractors import amount, deadline
from textnavigator.infrastructure import dates, money, paragraphs

pytestmark = pytest.mark.security

#: Строки, на которых регулярка может «залипнуть».
HOSTILE = [
    "1" * 50_000 + "x",
    "рублей " * 20_000,
    "а" * 100_000,
    "-" * 50_000,
    ": " * 30_000,
    "1x" * 20_000,
    "<" * 50_000,
    "пункт 1." * 20_000,
    "1 200 000 " * 10_000,
    "поставить " * 20_000,
]

#: Бюджет на один вызов регулярки, мс.
BUDGET_MS = 200


def _module_regexes(*modules: ModuleType) -> list[tuple[str, re.Pattern[str]]]:
    """Собрать все скомпилированные регулярки из модулей.

    Args:
        modules: Модули для сканирования.

    Returns:
        Список пар (имя, регулярка).
    """
    return [
        (f"{module.__name__}.{name}", value)
        for module in modules
        for name, value in vars(module).items()
        if isinstance(value, re.Pattern)
    ]


REGEXES = _module_regexes(amount, deadline, classify, dates, money, paragraphs)


class TestRedos:
    def test_regexes_were_collected(self) -> None:
        """Регулярки найдены: пустой список означал бы отключённую проверку."""
        assert len(REGEXES) >= 10

    @pytest.mark.parametrize(("name", "pattern"), REGEXES, ids=[n for n, _ in REGEXES])
    def test_regex_is_fast_on_hostile_input(self, name: str, pattern: re.Pattern[str]) -> None:
        """Каждая регулярка обрабатывает враждебную строку быстро."""
        started = time.perf_counter()
        pattern.search(HOSTILE[0])
        elapsed_ms = (time.perf_counter() - started) * 1000
        assert elapsed_ms < BUDGET_MS, f"{name}: {elapsed_ms:.0f} мс"

    @pytest.mark.parametrize("hostile", HOSTILE, ids=[f"case{i}" for i in range(len(HOSTILE))])
    def test_extraction_survives_hostile_document(self, hostile: str) -> None:
        """Экстракция на враждебном тексте не падает и не hangs."""
        started = time.perf_counter()
        clauses = paragraphs.split_into_clauses(paragraphs.build_paragraphs(hostile))
        amount.extract_amount(clauses)
        deadline.extract_deadline(clauses)
        classify.classify_document(hostile, source_name="x.txt")
        elapsed_ms = (time.perf_counter() - started) * 1000
        assert elapsed_ms < 2000, f"{elapsed_ms:.0f} мс"

    def test_money_parser_rejects_garbage_quickly(self) -> None:
        """Разбор суммы на мусоре не занимает много времени."""
        started = time.perf_counter()
        with contextlib.suppress(money.MoneyParseError):
            for hostile in HOSTILE:
                money.parse_money(hostile)
        elapsed_ms = (time.perf_counter() - started) * 1000
        assert elapsed_ms < 2000, f"{elapsed_ms:.0f} мс"
