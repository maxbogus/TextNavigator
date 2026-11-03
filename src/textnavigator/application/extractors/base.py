"""Базовый класс экстрактора условия договора.

Экстрактор — это **реестр**, а не набор if-ов в резолвере. Новое условие
добавляется одним классом и одной строкой регистрации; резолвер, интерфейс и
eval об этом ничего не знают.

Общий принцип работы (взят из наработок ``gigaschool``: precision-first):
- правила **не угадывают** — если признак не найден, поле получает статус
  «нет данных»;
- отброшенные кандидаты **сохраняются с причиной**, чтобы пользователь видел,
  почему значение не принято;
- цитата берётся **из исходного текста**, а не пересказывается.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import ClassVar

from textnavigator.domain.entities import (
    Evidence,
    FieldName,
    FieldStatus,
    FieldValue,
    RejectedCandidate,
)
from textnavigator.infrastructure.paragraphs import Clause, normalize_for_match

__all__ = ["BaseExtractor", "Candidate", "Clause"]


@dataclass(frozen=True, slots=True)
class Candidate:
    """Кандидат значения, найденный в одном пункте.

    Attributes:
        value: Машинное значение (``Decimal``/``date``/``str``) — по нему
            считаются метрики и сравниваются значения.
        display: Отображение значения для интерфейса.
        quote: Точная цитата из пункта.
        start: Смещение цитаты в тексте документа.
        end: Смещение конца цитаты.
        paragraph_index: Номер пункта в документе.
        confidence: Уверенность экстрактора (0..1).
        reasons_reject: Маркеры, по которым кандидат отвергается.
    """

    value: Decimal | date | str
    display: str
    quote: str
    start: int
    end: int
    paragraph_index: int
    confidence: float = 1.0
    reasons_reject: tuple[str, ...] = ()


class BaseExtractor:
    """Общий каркас экстрактора условия.

    Attributes:
        field: Какое условие извлекает экстрактор.
        field_name: Имя условия (алиас ``field`` оставлен для читаемости).
    """

    field: ClassVar[FieldName]

    def extract(self, clauses: list[Clause]) -> FieldValue | None:
        """Извлечь значение условия из списка абзацев.

        Args:
            clauses: Пункты документа.

        Returns:
            Значение условия либо ``None``, если условие в документе не обсуждается.
        """
        candidates = self.collect(clauses)
        if not candidates:
            return None

        accepted = [candidate for candidate in candidates if not candidate.reasons_reject]
        rejected = [candidate for candidate in candidates if candidate.reasons_reject]

        if not accepted:
            return self._no_value(rejected, clauses)

        best = max(accepted, key=lambda candidate: candidate.confidence)
        rejected_candidates = tuple(
            RejectedCandidate(
                value=candidate.display,
                reason="; ".join(candidate.reasons_reject),
                evidence=self._evidence(candidate, clauses),
            )
            for candidate in rejected
        )

        # Конфликт: два принятых кандидата с **разными** значениями.
        # Требование задания: «Если надежно разрешить ситуацию не удалось,
        # явно показывать необходимость проверки». Молча брать первое — значит
        # выдумать договор, поэтому значение помечается как требующее проверки,
        # а расхождение видно пользователю.
        distinct = {candidate.value for candidate in accepted}
        if len(distinct) > 1:
            others = sorted(
                {candidate.display for candidate in accepted if candidate.value != best.value}
            )
            return FieldValue(
                field=self.field,
                value=best.value,
                display=best.display,
                status=FieldStatus.REVIEW,
                reason=(
                    "в тексте несколько разных значений ("
                    + ", ".join([best.display, *others])
                    + ") — требуется ручная проверка"
                ),
                evidence=self._evidence(best, clauses),
                rejected=rejected_candidates,
            )

        return FieldValue(
            field=self.field,
            value=best.value,
            display=best.display,
            status=FieldStatus.ACCEPTED,
            evidence=self._evidence(best, clauses),
            rejected=rejected_candidates,
        )

    def collect(self, clauses: list[Clause]) -> list[Candidate]:
        """Собрать кандидатов значения по абзацам.

        Args:
            clauses: Пункты документа.

        Returns:
            Список кандидатов.
        """
        raise NotImplementedError

    def _no_value(self, rejected: list[Candidate], clauses: list[Clause]) -> FieldValue:
        """Сформировать результат «нет данных» с объяснением причины.

        Отклонённые кандидаты **не теряются**: именно они объясняют
        пользователю, почему «нет данных» (например, «600 000 ₽ — это лимит
        бюджета, а не стоимость договора»).

        Args:
            rejected: Отклонённые кандидаты с причинами.
            clauses: Пункты документа.

        Returns:
            Значение со статусом «нет данных».
        """
        reason = "значение не найдено в тексте документа"
        if rejected:
            reason = rejected[0].reasons_reject[0]
        rejected_candidates = tuple(
            RejectedCandidate(
                value=candidate.display,
                reason="; ".join(candidate.reasons_reject),
                evidence=self._evidence(candidate, clauses),
            )
            for candidate in rejected
        )
        return FieldValue(
            field=self.field,
            value=None,
            display="нет данных",
            status=FieldStatus.MISSING,
            reason=reason,
            rejected=rejected_candidates,
        )

    def _evidence(self, candidate: Candidate, clauses: list[Clause]) -> Evidence:
        """Собрать основание (цитата + якорь) для кандидата.

        Args:
            candidate: Кандидат значения.
            clauses: Пункты документа.

        Returns:
            Основание со смещениями в исходном тексте.
        """
        clause = clauses[candidate.paragraph_index]
        return Evidence(
            document_id="",
            filename="",
            paragraph_index=candidate.paragraph_index,
            clause_no=clause.clause_no,
            quote=candidate.quote,
            start=candidate.start,
            end=candidate.end,
        )

    @staticmethod
    def _normalize(text: str) -> str:
        """Нормализовать текст для сравнения."""
        return normalize_for_match(text)

    @staticmethod
    def _find_span(text: str, needle: str) -> tuple[int, int]:
        """Найти положение подстроки в тексте с учётом нормализации.

        Args:
            text: Исходный текст.
            needle: Искомая подстрока.

        Returns:
            Пара ``(start, end)`` в исходном тексте.

        Raises:
            ValueError: Подстрока не найдена.
        """
        normalized_text = normalize_for_match(text)
        normalized_needle = normalize_for_match(needle)
        position = normalized_text.find(normalized_needle)
        if position < 0:
            raise ValueError(f"подстрока не найдена: {needle!r}")
        return position, position + len(needle)

    @staticmethod
    def _reject_markers(text: str) -> tuple[str, ...]:
        """Проверить текст на маркеры, по которым значение отвергается.

        Args:
            text: Текст пункта.

        Returns:
            Кортеж причин отбрасывания (пустой — значение принимается).
        """
        return ()
