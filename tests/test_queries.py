"""Тесты ответов на четыре вопроса пользователя из задания."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from textnavigator.application.queries import answer_queries, answer_query
from textnavigator.application.resolve import resolve_all

DOCS = Path(__file__).resolve().parents[1] / "docs"
CHECK_DATE = date(2026, 3, 10)


def resolutions() -> list:
    docs = [(path.name, path.read_text(encoding="utf-8")) for path in sorted(DOCS.glob("*.txt"))]
    return resolve_all(docs, check_date=CHECK_DATE)


class TestAnswerQuestions:
    def test_returns_four_answers(self) -> None:
        answers = answer_queries(resolutions())
        assert len(answers) == 4

    def test_answers_are_keyed_by_question(self) -> None:
        answers = answer_queries(resolutions())
        assert set(answers) == {
            "deadline_stn101",
            "amount_stn102",
            "amount_stn103",
            "early_delivery_with_disagreements",
        }

    def test_deadline_answer_reports_amended_value(self) -> None:
        answer = answer_queries(resolutions())["deadline_stn101"]
        assert "30.04.2026" in answer.text
        assert "STN-101" in answer.text

    def test_deadline_answer_does_not_claim_draft_value(self) -> None:
        """Проект ДС №2 не должен выглядеть как действующий срок."""
        answer = answer_queries(resolutions())["deadline_stn101"]
        assert "10.05.2026" not in answer.text

    def test_amount_stn102_is_total_not_advance(self) -> None:
        answer = answer_queries(resolutions())["amount_stn102"]
        assert "840 000" in answer.text
        assert "252 000" not in answer.text

    def test_amount_stn103_is_no_data(self) -> None:
        answer = answer_queries(resolutions())["amount_stn103"]
        assert "нет данных" in answer.text.lower()

    def test_amount_stn103_does_not_show_budget_limit_as_price(self) -> None:
        answer = answer_queries(resolutions())["amount_stn103"]
        assert "600 000" not in answer.text

    def test_early_delivery_lists_only_stn102(self) -> None:
        answer = answer_queries(resolutions())["early_delivery_with_disagreements"]
        assert "STN-102" in answer.text
        assert "STN-101" not in answer.text

    def test_early_delivery_mentions_unagreed_change(self) -> None:
        answer = answer_queries(resolutions())["early_delivery_with_disagreements"]
        assert "27.03.2026" in answer.text

    def test_each_answer_has_evidence(self) -> None:
        for answer in answer_queries(resolutions()).values():
            assert answer.evidence, answer.key


class TestAnswerQuery:
    def test_free_text_question_about_contract_number(self) -> None:
        answer = answer_query(resolutions(), "Какова сумма договора STN-102?")
        assert answer is not None
        assert "840 000" in answer.text

    def test_free_text_question_about_deadline(self) -> None:
        answer = answer_query(resolutions(), "Какой срок поставки по STN-101?")
        assert answer is not None
        assert "30.04.2026" in answer.text

    def test_unknown_contract_returns_none(self) -> None:
        assert answer_query(resolutions(), "Сумма договора STN-999") is None

    def test_empty_query_returns_none(self) -> None:
        assert answer_query(resolutions(), "") is None
