"""Проверка доказуемости цитат.

Критерий задания: «Для суммы и срока давать проверяемое основание: имя файла,
точную цитату и переход к соответствующему абзацу исходного текста».

Тест проверяет на **всех** извлечённых значениях, что цитата дословно
присутствует в указанном пункте, а смещения указывают ровно на неё.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from textnavigator.application.resolve import resolve_all
from textnavigator.domain.entities import FieldName
from textnavigator.infrastructure.paragraphs import (
    build_paragraphs,
    normalize_for_match,
    split_into_clauses,
)

DOCS = Path(__file__).resolve().parents[1] / "docs"
CHECK_DATE = date(2026, 3, 10)


def _documents() -> list[tuple[str, str]]:
    return [(path.name, path.read_text(encoding="utf-8")) for path in sorted(DOCS.glob("*.txt"))]


def _clauses_by_index(text: str) -> dict[int, str]:
    clauses = split_into_clauses(build_paragraphs(text))
    return {clause.index: clause.text for clause in clauses}


class TestCitations:
    def test_every_value_has_evidence(self) -> None:
        """У каждого денежного и срокового условия есть основание."""
        resolutions = resolve_all(_documents(), check_date=CHECK_DATE)
        for resolution in resolutions:
            for field_name in (FieldName.AMOUNT, FieldName.DELIVERY_DEADLINE):
                value = resolution.fields.get(field_name)
                if value is None or value.value is None:
                    continue
                assert value.evidence is not None, (resolution.contract_no, field_name)

    def test_quote_is_verbatim_in_named_clause(self) -> None:
        """Цитата дословно присутствует в указанном пункте."""
        texts = dict(_documents())
        clauses_cache = {name: _clauses_by_index(text) for name, text in texts.items()}

        resolutions = resolve_all(_documents(), check_date=CHECK_DATE)
        checked = 0
        for resolution in resolutions:
            for value in resolution.fields.values():
                if value.evidence is None:
                    continue
                clause_text = clauses_cache[value.evidence.filename][value.evidence.paragraph_index]
                assert normalize_for_match(value.evidence.quote) in normalize_for_match(
                    clause_text
                ), (value.evidence.filename, value.evidence.paragraph_index)
                checked += 1
        # 5 значений с evidence: у STN-103 суммы нет («нет данных»),
        # поэтому прямой цитаты у неё нет — есть отклонённые кандидаты.
        assert checked >= 5, "слишком мало значений проверено"

    def test_span_points_to_quote(self) -> None:
        """Смещения указывают ровно на цитату в исходном тексте."""
        texts = dict(_documents())
        resolutions = resolve_all(_documents(), check_date=CHECK_DATE)
        for resolution in resolutions:
            for value in resolution.fields.values():
                if value.evidence is None:
                    continue
                source = texts[value.evidence.filename]
                fragment = source[value.evidence.start : value.evidence.end]
                assert normalize_for_match(fragment) == normalize_for_match(value.evidence.quote), (
                    value.evidence.filename
                )

    def test_evidence_names_existing_file(self) -> None:
        """В основании указан существующий файл."""
        resolutions = resolve_all(_documents(), check_date=CHECK_DATE)
        for resolution in resolutions:
            for value in resolution.fields.values():
                if value.evidence is None:
                    continue
                assert (DOCS / value.evidence.filename).is_file()

    def test_amended_value_points_to_amendment(self) -> None:
        """Изменённое значение ссылается на допсоглашение, а не на договор."""
        resolutions = {r.contract_no: r for r in resolve_all(_documents(), check_date=CHECK_DATE)}
        amount = resolutions["STN-101"].fields[FieldName.AMOUNT]
        assert amount.evidence is not None
        assert amount.evidence.filename == "02_amendment_signed.txt"

    def test_superseded_value_points_to_original_contract(self) -> None:
        """Прежнее значение ссылается на исходный договор."""
        resolutions = {r.contract_no: r for r in resolve_all(_documents(), check_date=CHECK_DATE)}
        amount = resolutions["STN-101"].fields[FieldName.AMOUNT]
        assert amount.superseded
        assert amount.superseded[0].filename == "01_contract.txt"

    def test_rejected_candidate_has_evidence(self) -> None:
        """Отклонённые значения тоже привязаны к тексту."""
        resolutions = {r.contract_no: r for r in resolve_all(_documents(), check_date=CHECK_DATE)}
        amount = resolutions["STN-102"].fields[FieldName.AMOUNT]
        assert amount.rejected
        for candidate in amount.rejected:
            assert candidate.evidence.filename
            assert candidate.reason

    def test_proposal_has_evidence(self) -> None:
        """Предложения об изменении привязаны к цитате."""
        resolutions = {r.contract_no: r for r in resolve_all(_documents(), check_date=CHECK_DATE)}
        proposals = resolutions["STN-102"].proposals
        assert proposals
        assert proposals[0].evidence is not None
        assert "27.03.2026" in proposals[0].evidence.quote


class TestEvidenceFormatting:
    @pytest.mark.parametrize(
        ("filename", "expected_clause_no", "expected"),
        [
            ("01_contract.txt", "2.1", "01_contract.txt, п. 2.1"),
            ("01_contract.txt", None, "01_contract.txt, абз. 1"),
            ("05_supplier_email.txt", None, "05_supplier_email.txt, абз. 2"),
        ],
    )
    def test_label_is_readable(
        self, filename: str, expected_clause_no: str | None, expected: str
    ) -> None:
        texts = dict(_documents())
        clauses = split_into_clauses(build_paragraphs(texts[filename]))
        if expected_clause_no is None:
            clause = clauses[0] if filename == "01_contract.txt" else clauses[1]
        else:
            clause = next(c for c in clauses if c.clause_no == expected_clause_no)
        from textnavigator.domain.entities import Evidence

        evidence = Evidence(
            document_id="",
            filename=filename,
            paragraph_index=clause.index,
            clause_no=clause.clause_no,
            quote=clause.text,
            start=clause.start,
            end=clause.end,
        )
        assert evidence.label == expected
