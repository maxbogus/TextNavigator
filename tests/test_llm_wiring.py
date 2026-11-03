"""Проводка LLM в конвейер: модель подключается, но не может выдумать значение.

Проверяются три свойства:
1. клиент действительно доходит до резолвера (а не остаётся в тестах);
2. значение от модели получает статус «требует проверки», а не «подтверждено»;
3. найденное правилами значение модель не трогает.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from textnavigator.application.resolve import resolve_all
from textnavigator.domain.entities import FieldName, FieldStatus
from textnavigator.infrastructure.llm import LLMClient, LLMSuggestion

REPO = Path(__file__).resolve().parents[1]
DOCS = REPO / "docs"


class _StubLLM(LLMClient):
    """Клиент, который всегда отвечает заранее заданным предложением."""

    def __init__(self, suggestion: LLMSuggestion | None) -> None:
        super().__init__(enabled=True)
        self._suggestion = suggestion
        self.asked: list[str] = []

    def suggest(self, clause_text: str, field_title: str) -> LLMSuggestion | None:
        self.asked.append(clause_text)
        return self._suggestion


def _documents() -> list[tuple[str, str]]:
    return [(path.name, path.read_text(encoding="utf-8")) for path in sorted(DOCS.glob("*.txt"))]


class TestLLMWiring:
    def test_client_reaches_resolver(self) -> None:
        """Резолвер принимает клиента и передаёт его в извлечение полей."""
        client = _StubLLM(
            LLMSuggestion(
                value="1 450 000",
                quote="2.1. Общая стоимость поставки составляет 1 450 000 рублей.",
            )
        )
        resolve_all(_documents(), check_date=date(2026, 3, 10), llm_client=client)
        assert client.asked, "LLM не был вызван ни для одного пункта"

    def test_llm_value_is_review_not_accepted(self) -> None:
        """Значение от модели требует проверки человеком."""
        clause = "2.1. Общая сумма контракта равна 1 450 000 рублями."
        text = (
            "ДОГОВОР ПОСТАВКИ № STN-600\n"
            "Дата: 05.02.2026\n"
            "Статус: подписан обеими сторонами 05.02.2026.\n"
            "\n"
            "1.1. Покупатель: ООО «П». Поставщик: ООО «Поставщик».\n"
            "\n"
            f"{clause}\n"
        )
        client = _StubLLM(LLMSuggestion(value="1 450 000", quote=clause))
        resolutions = resolve_all(
            [("probe.txt", text)],
            check_date=date(2026, 3, 10),
            llm_client=client,
        )
        amount = resolutions[0].fields[FieldName.AMOUNT]
        assert amount.status is FieldStatus.REVIEW
        assert amount.method == "llm"

    def test_llm_does_not_override_found_value(self) -> None:
        """Правила нашли значение — модель его не меняет."""
        text = (
            "ДОГОВОР ПОСТАВКИ № STN-500\n"
            "Дата: 05.02.2026\n"
            "Статус: подписан обеими сторонами 05.02.2026.\n"
            "\n"
            "1.1. Покупатель: ООО «П». Поставщик: ООО «Поставщик».\n"
            "\n"
            "2.1. Общая стоимость поставки составляет 500 000 рублей.\n"
        )
        client = _StubLLM(
            LLMSuggestion(
                value="9 999 999",
                quote="2.1. Общая стоимость поставки составляет 500 000 рублей.",
            )
        )
        resolutions = resolve_all(
            [("probe.txt", text)],
            check_date=date(2026, 3, 10),
            llm_client=client,
        )
        amount = resolutions[0].fields[FieldName.AMOUNT]
        assert amount.status is FieldStatus.ACCEPTED
        assert str(amount.value) == "500000"
        assert amount.method == "rule"
        # Модель могла быть спрошена про другое поле (срок), но предложенное
        # ею значение не должно подменять найденное правилами.
        assert "9 999 999" not in str(amount.value)
        assert amount.evidence is not None
        assert "500 000" in amount.evidence.quote

    def test_disabled_client_is_not_called(self) -> None:
        """Выключенный клиент не вызывается вовсе."""
        client = _StubLLM(LLMSuggestion(value="1", quote="1"))
        client.enabled = False
        resolve_all(_documents(), check_date=date(2026, 3, 10), llm_client=client)
        assert not client.asked
