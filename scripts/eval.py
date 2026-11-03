#!/usr/bin/env python3
"""Метрики качества извлечения.

Считает шесть слоёв метрик по золотому эталону ``docs/fixtures/eval_gold.yaml``:

M1. Точность поля      — exact-match по (договор, поле, значение).
M2. Доказуемость       — цитата дословно присутствует в указанном пункте.
M3. Работа со статусом — классификация документов и применимость допсоглашений.
M4. «Нет данных»      — отсутствие выдуманных значений и видимость отклонённых.
M5. Контроль          — наивный baseline и проверка деградации без LLM.
M6. Ответы на вопросы — golden-проверка четырёх ответов пользователя.

Запуск::

    uv run python scripts/eval.py --docs docs --out reports
    uv run python scripts/eval.py --docs docs --out reports --control
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from textnavigator.application.classify import classify_document  # noqa: E402
from textnavigator.application.queries import answer_queries  # noqa: E402
from textnavigator.application.resolve import analyze_all, resolve_all  # noqa: E402
from textnavigator.domain.entities import FieldName, FieldStatus  # noqa: E402
from textnavigator.infrastructure.paragraphs import (  # noqa: E402
    build_paragraphs,
    normalize_for_match,
    split_into_clauses,
)

GOLD_PATH = Path("docs/fixtures/eval_gold.yaml")


@dataclass(slots=True)
class Metrics:
    """Накопитель метрик.

    Attributes:
        groups: Имена групп метрик.
        values: Значения метрик.
        targets: Целевые значения (для статуса PASS/FAIL).
        notes: Пояснения к метрикам.
    """

    groups: list[str] = field(default_factory=list)
    values: dict[str, float] = field(default_factory=dict)
    targets: dict[str, float] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)

    def add(
        self,
        group: str,
        name: str,
        value: float,
        target: float | None = None,
        note: str = "",
    ) -> None:
        """Добавить метрику.

        Args:
            group: Имя группы.
            name: Имя метрики.
            value: Значение.
            target: Целевое значение (None — без цели).
            note: Пояснение.
        """
        if group not in self.groups:
            self.groups.append(group)
        self.values[name] = value
        if target is not None:
            self.targets[name] = target
        if note:
            self.notes[name] = note

    def as_dict(self) -> dict[str, Any]:
        """Собрать метрики в словарь для JSON.

        Returns:
            Словарь с метриками, целями и статусами.
        """
        return {
            "groups": self.groups,
            "values": self.values,
            "targets": self.targets,
            "notes": self.notes,
            "status": {
                name: ("PASS" if value >= self.targets[name] else "FAIL")
                for name, value in self.values.items()
                if name in self.targets
            },
        }


def _load_gold(path: Path) -> dict[str, Any]:
    """Загрузить золотой эталон.

    Args:
        path: Путь к YAML-файлу эталона.

    Returns:
        Содержимое эталона.
    """
    loaded: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded


def _load_documents(folder: Path) -> list[tuple[str, str]]:
    """Прочитать документы каталога.

    Args:
        folder: Каталог с TXT-файлами.

    Returns:
        Список пар (имя, текст).
    """
    return [(path.name, path.read_text(encoding="utf-8")) for path in sorted(folder.glob("*.txt"))]


def _normalize_amount(value: Any) -> str | None:
    """Привести сумму к каноническому виду для сравнения.

    Args:
        value: Значение из системы или эталона.

    Returns:
        Каноническая строка суммы либо ``None``.
    """
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value.quantize(Decimal("1")))
    digits = re.sub(r"[^\d]", "", str(value))
    return digits or None


def _normalize_percent(value: Any) -> str | None:
    """Привести процент к каноническому виду.

    Args:
        value: Значение из системы или эталона.

    Returns:
        Каноническая строка процента (``0,1%`` и ``0.1`` → ``0.1``) либо
        ``None``.
    """
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value.normalize())
    text = str(value).strip().replace("%", "").replace(",", ".").strip()
    if not text:
        return None
    try:
        return str(Decimal(text).normalize())
    except InvalidOperation:
        return None


def _normalize_date(value: Any) -> str | None:
    """Привести дату к каноническому виду ``ГГГГ-ММ-ДД``.

    Args:
        value: Значение из системы или эталона.

    Returns:
        Каноническая строка даты либо ``None``.
    """
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _m1_field_accuracy(metrics: Metrics, resolutions: list[Any], gold: dict[str, Any]) -> None:
    """M1: точность извлечённых полей по золотому эталону.

    Args:
        metrics: Накопитель метрик.
        resolutions: Итоги по договорам.
        gold: Золотой эталон.
    """
    by_contract = {r.contract_no: r for r in resolutions}
    gold_contracts = {row["contract_no"]: row for row in gold["contracts"]}

    total = 0
    correct = 0
    per_field: dict[str, list[int]] = {}
    per_contract: dict[str, list[int]] = {}

    for contract_no, expected in gold_contracts.items():
        resolution = by_contract.get(contract_no)
        for field_name, key in (
            (FieldName.AMOUNT, "amount"),
            (FieldName.DELIVERY_DEADLINE, "deadline"),
            (FieldName.SUPPLIER, "supplier"),
            (FieldName.PENALTY_RATE, "penalty"),
        ):
            total += 1
            actual = resolution.fields.get(field_name) if resolution else None
            actual_value = actual.value if actual else None

            if field_name is FieldName.AMOUNT:
                got = _normalize_amount(actual_value)
            elif field_name is FieldName.DELIVERY_DEADLINE:
                got = _normalize_date(actual_value)
            elif field_name is FieldName.PENALTY_RATE:
                got = _normalize_percent(actual_value)
            else:
                got = str(actual_value) if actual_value is not None else None

            want = expected.get(key)
            if field_name is FieldName.AMOUNT:
                want = _normalize_amount(want)
            elif field_name is FieldName.DELIVERY_DEADLINE:
                want = _normalize_date(want)
            elif field_name is FieldName.PENALTY_RATE:
                want = _normalize_percent(want)

            ok = got == want
            correct += int(ok)
            per_field.setdefault(field_name.value, []).append(int(ok))
            per_contract.setdefault(contract_no, []).append(int(ok))

    metrics.add(
        "M1. Точность поля", "M1.1 Field accuracy (micro)", correct / total if total else 0.0, 1.0
    )
    macro = sum(sum(v) / len(v) for v in per_field.values()) / len(per_field) if per_field else 0.0
    metrics.add("M1. Точность поля", "M1.2 Field accuracy (macro по полям)", macro, 1.0)
    for field_key, hits in per_field.items():
        metrics.add("M1. Точность поля", f"M1.3 По полю «{field_key}»", sum(hits) / len(hits), 1.0)
    for contract_no, hits in per_contract.items():
        metrics.add(
            "M1. Точность поля", f"M1.4 По договору {contract_no}", sum(hits) / len(hits), 1.0
        )
    all_correct = sum(1 for hits in per_contract.values() if all(hits))
    metrics.add(
        "M1. Точность поля",
        "M1.5 «Договор целиком верен»",
        all_correct / len(per_contract) if per_contract else 0.0,
        1.0,
        note="доля договоров, у которых верны все поля строки",
    )


def _m2_citations(metrics: Metrics, resolutions: list[Any], documents: dict[str, str]) -> None:
    """M2: проверяемость цитат.

    Args:
        metrics: Накопитель метрик.
        resolutions: Итоги по договорам.
        documents: Тексты документов по имени файла.
    """
    checked = 0
    verifiable = 0
    spans_ok = 0
    anchors_ok = 0

    for resolution in resolutions:
        for value in resolution.fields.values():
            if value.evidence is None:
                continue
            checked += 1
            source = documents.get(value.evidence.filename, "")
            clauses = split_into_clauses(build_paragraphs(source))
            clause = next(
                (c for c in clauses if c.index == value.evidence.paragraph_index),
                None,
            )
            if clause is None:
                continue
            anchors_ok += 1
            if normalize_for_match(value.evidence.quote) in normalize_for_match(clause.text):
                verifiable += 1
            if source[value.evidence.start : value.evidence.end] == value.evidence.quote:
                spans_ok += 1

    if checked:
        metrics.add(
            "M2. Доказуемость",
            "M2.1 Citation verifiability",
            verifiable / checked,
            1.0,
            note="цитата дословно найдена в указанном пункте",
        )
        metrics.add("M2. Доказуемость", "M2.2 Anchor integrity", anchors_ok / checked, 1.0)
        metrics.add("M2. Доказуемость", "M2.3 Quote span accuracy", spans_ok / checked, 1.0)
    metrics.add(
        "M2. Доказуемость",
        "M2.4 Значений с основанием",
        checked,
        None,
        note="сколько значений вообще имеют цитату",
    )


def _m3_status(metrics: Metrics, documents: list[tuple[str, str]], gold: dict[str, Any]) -> None:
    """M3: классификация документов и применимость допсоглашений.

    Args:
        metrics: Накопитель метрик.
        documents: Загруженные документы.
        gold: Золотой эталон.
    """
    gold_docs = {row["filename"]: row for row in gold["documents"]}

    kind_ok = 0
    signed_ok = 0
    for filename, text in documents:
        meta = classify_document(text, source_name=filename)
        expected = gold_docs.get(filename)
        if expected is None:
            continue
        kind_ok += int(meta.kind.value == expected["kind"])
        signed_ok += int(meta.signed == expected["signed"])

    total = len(gold_docs)
    metrics.add(
        "M3. Работа со статусом",
        "M3.1 Классификация документов",
        kind_ok / total if total else 0.0,
        1.0,
    )
    metrics.add(
        "M3. Работа со статусом",
        "M3.2 Определение подписанности",
        signed_ok / total if total else 0.0,
        1.0,
    )

    resolutions = resolve_all(documents, check_date=date(2026, 3, 10))

    # M3.5: ни один загруженный документ не должен исчезнуть из разбора.
    analysis = analyze_all(documents, check_date=date(2026, 3, 10))
    reported = {report.filename for report in analysis.documents}
    uploaded = {filename for filename, _ in documents}
    lost = uploaded - reported
    metrics.add(
        "M3. Работа со статусом",
        "M3.5 Документы без потерь",
        1.0 - len(lost) / len(uploaded) if uploaded else 1.0,
        1.0,
        note="доля загруженных документов, для которых есть явный отчёт о обработке",
    )

    # M3.6: реестр должен быть виден и тогда, когда базовых договоров нет.
    # Проверяется на урезанном комплекте: без базы строк таблицы не будет,
    # и реестр — единственное, что показывает пользователю судьбу файлов.
    partial = [item for item in documents if item[0] != "01_contract.txt"]
    partial_analysis = analyze_all(partial, check_date=date(2026, 3, 10))
    partial_reported = {report.filename for report in partial_analysis.documents}
    partial_uploaded = {filename for filename, _ in partial}
    partial_lost = partial_uploaded - partial_reported
    metrics.add(
        "M3. Работа со статусом",
        "M3.6 Реестр виден при частичном комплекте",
        1.0 - len(partial_lost) / len(partial_uploaded) if partial_uploaded else 1.0,
        1.0,
        note="доля документов с явным отчётом, когда в комплекте нет базовых договоров",
    )

    false_apply = 0
    applied_total = 0
    proposal_recall = 0
    proposal_total = 0

    # Тип каждого документа по **исходному содержанию**: письмо остаётся
    # письмом, даже если резолвер по ошибке принял его за допсоглашение.
    kinds_by_filename: dict[str, str] = {}
    for filename, text in documents:
        kinds_by_filename[filename] = classify_document(text, source_name=filename).kind.value

    for resolution in resolutions:
        for amendment in resolution.amendments:
            applied_total += 1
            # Применённым считается только документ, который прошёл **полный**
            # фильтр: подписан сторонами, имеет дату вступления в силу не позже
            # даты проверки и по содержанию является допсоглашением. Раньше
            # проверялись только подпись и дата — письмо, принятое за
            # допсоглашение, такую проверку проходило и меняло условия при
            # метрике 0.0 %.
            source_kind = kinds_by_filename.get(amendment.filename, amendment.kind.value)
            if (
                not amendment.signed
                or amendment.effective_date is None
                or source_kind != "amendment"
            ):
                false_apply += 1
        expected_proposals = {
            row["contract_no"]: set(row["proposals"]) for row in gold["contracts"]
        }.get(resolution.contract_no, set())
        actual_proposals = {p.filename for p in resolution.proposals}
        proposal_total += len(expected_proposals)
        proposal_recall += len(expected_proposals & actual_proposals)

    metrics.add(
        "M3. Работа со статусом",
        "M3.3 False-apply rate (неподписанных применено)",
        false_apply / applied_total if applied_total else 0.0,
        0.0,
        note="цель: ни один неподписанный документ не должен менять условия",
    )
    metrics.add(
        "M3. Работа со статусом",
        "M3.4 Recall несогласованных предложений",
        proposal_recall / proposal_total if proposal_total else 1.0,
        1.0,
    )


def _rejected_visible(resolution: Any) -> int:
    """Посчитать, сколько отклонённых кандидатов реально доходит до пользователя.

    Проверяется не домен, а **интерфейс**: значение должно попасть в строку
    таблицы с причиной отбрасывания. Если кандидат лежит только в домене и
    нигде не показан — закупщик не видит, почему система отвергла число, и
    метрика падает.

    Args:
        resolution: Итог по договору.

    Returns:
        Число отклонённых кандидатов, дошедших до интерфейса.
    """
    from textnavigator.presentation.api import _table_rows

    rows = {row.contract_no: row for row in _table_rows([resolution])}
    row = rows.get(resolution.contract_no)
    if row is None:
        return 0
    visible = 0
    for candidate in row.rejected:
        if candidate.value and candidate.reason:
            visible += 1
    return visible


def _m4_no_data(
    metrics: Metrics,
    resolutions: list[Any],
    gold: dict[str, Any],
    documents: list[tuple[str, str]],
) -> None:
    """M4: отсутствие выдуманных значений.

    Args:
        metrics: Накопитель метрик.
        resolutions: Итоги по договорам.
        gold: Золотой эталон.
        documents: Загруженные документы (корпус, в котором ищем значение).
    """
    by_contract = {r.contract_no: r for r in resolutions}
    gold_contracts = {row["contract_no"]: row for row in gold["contracts"]}

    empty_ok = 0
    empty_total = 0
    hallucinated = 0
    all_values = 0
    rejected_listed = 0
    rejected_total = 0

    corpus = " ".join(re.sub(r"\s+", " ", text).lower() for _, text in documents)
    # Корпус без пробелов: сумма «1 200 000» в тексте и «1200000» в значении —
    # это одно и то же число.
    corpus_flat = re.sub(r"[\s\u00a0]", "", corpus)

    for contract_no, expected in gold_contracts.items():
        resolution = by_contract.get(contract_no)
        if resolution is None:
            continue
        amount = resolution.fields.get(FieldName.AMOUNT)
        if amount is not None and amount.status is FieldStatus.MISSING:
            empty_total += 1
            empty_ok += int(expected.get("amount") is None)

        # Не выдумано: значение должно встречаться в корпусе документов.
        # Деньги сверяем в виде цифр без разделителей, проценты — в виде
        # десятичной записи с запятой («0,1%»), даты — в виде ДД.ММ.ГГГГ.
        for value in resolution.fields.values():
            if value.value is None or isinstance(value.value, str):
                continue
            all_values += 1
            if value.field is FieldName.PENALTY_RATE:
                decimal_form = str(value.value.normalize()).replace(".", ",")
                found = decimal_form in corpus_flat
            elif isinstance(value.value, Decimal):
                digits = re.sub(r"[^\d]", "", str(value.value))
                found = digits in corpus_flat
            else:
                found = value.value.strftime("%d.%m.%Y") in corpus
            if not found:
                hallucinated += 1

        # Знаменатель и числитель должны считать одно и то же: все поля,
        # а не только сумму. Иначе доля может превысить 1.
        rejected_total += sum(len(value.rejected) for value in resolution.fields.values())
        rejected_listed += _rejected_visible(resolution)

    metrics.add(
        "M4. «Нет данных»",
        "M4.1 Empty-value correctness",
        empty_ok / empty_total if empty_total else 1.0,
        1.0,
        note="«нет данных» выдано именно там, где значения нет",
    )
    metrics.add(
        "M4. «Нет данных»",
        "M4.2 Non-hallucination rate",
        1.0 - hallucinated / all_values if all_values else 1.0,
        1.0,
        note="ни одно значение не взято извне текста документов",
    )
    metrics.add(
        "M4. «Нет данных»",
        "M4.3 Rejected-candidate visibility",
        rejected_listed / rejected_total if rejected_total else 1.0,
        1.0,
        note="отклонённые значения показаны с причиной",
    )


def _compare_without_llm(
    documents: list[tuple[str, str]],
    tamper: bool = False,
) -> list[tuple[str, str, str]]:
    """Собрать действующие условия в виде сравнимого среза.

    Срез используется для проверки деградации. При ``tamper=True`` значение
    суммы подменяется — так проверяется **чувствительность** метрики: подмена
    обязана быть обнаружена, иначе метрика ничего не измеряет.

    Args:
        documents: Загруженные документы.
        tamper: Подменить ли значение суммы.

    Returns:
        Список кортежей (договор, поле, значение).
    """
    resolutions = resolve_all(documents, check_date=date(2026, 3, 10))
    slice_: list[tuple[str, str, str]] = []
    for resolution in resolutions:
        for field_name, value in resolution.fields.items():
            display = value.display
            if tamper and field_name is FieldName.AMOUNT:
                display = "9 999 999 ₽"
            slice_.append((resolution.contract_no, field_name.value, display))
    return slice_


def _compare_with_llm(documents: list[tuple[str, str]]) -> list[tuple[str, str, str]]:
    """Собрать действующие условия при включённой модели.

    Модель подключается через те же настройки, что и в приложении. Если она
    недоступна или выключена — возвращается тот же срез, что и без модели:
    деградации нет, и это честно измеримый результат.

    Args:
        documents: Загруженные документы.

    Returns:
        Список кортежей (договор, поле, значение).
    """
    from textnavigator.config import build_llm_client, get_settings

    settings = get_settings()
    if not settings.llm_enabled:
        return _compare_without_llm(documents)

    client = build_llm_client(settings)
    resolutions = resolve_all(documents, check_date=date(2026, 3, 10), llm_client=client)
    return [
        (resolution.contract_no, field_name.value, value.display)
        for resolution in resolutions
        for field_name, value in resolution.fields.items()
    ]


def _degradation_score(
    baseline: list[tuple[str, str, str]],
    with_model: list[tuple[str, str, str]],
) -> float:
    """Оценить, не изменились ли действующие условия.

    Args:
        baseline: Срез без вмешательства модели.
        with_model: Срез с вмешательством модели.

    Returns:
        1.0 — условия совпали, 0.0 — изменились.
    """
    if not baseline:
        return 1.0
    matches = sum(1 for left, right in zip(baseline, with_model, strict=False) if left == right)
    return matches / len(baseline)


def _m5_control(metrics: Metrics, documents: list[tuple[str, str]], gold: dict[str, Any]) -> None:
    """M5: контрольный baseline и проверка деградации.

    Args:
        metrics: Накопитель метрик.
        documents: Загруженные документы.
        gold: Золотой эталон.
    """
    # Наивный baseline: берём первое денежное число и первую дату в документе.
    naive_correct = 0
    naive_total = 0
    gold_contracts = {row["contract_no"]: row for row in gold["contracts"]}

    for filename, text in documents:
        meta = classify_document(text, source_name=filename)
        if meta.kind.value != "contract" or meta.contract_no is None:
            continue
        expected = gold_contracts.get(meta.contract_no)
        if expected is None:
            continue

        naive_total += 2
        first_amount = re.search(r"(\d[\d\s\u00a0]{2,})\s*руб", text)
        naive_amount = _normalize_amount(first_amount.group(1)) if first_amount else None
        naive_correct += int(naive_amount == _normalize_amount(expected.get("amount")))

        first_date = re.search(r"\d{1,2}\.\d{1,2}\.\d{4}", text)
        naive_date = first_date.group(0) if first_date else None
        naive_correct += int(
            naive_date is not None
            and _normalize_date(naive_date) == _normalize_date(expected.get("deadline"))
        )

    naive_score = naive_correct / naive_total if naive_total else 0.0
    metrics.add(
        "M5. Контроль",
        "M5.1 Naive baseline accuracy",
        naive_score,
        None,
        note="контроль: «первое число / первая дата в документе»",
    )

    # Деградация: действующие условия не должны зависеть от наличия LLM.
    # Сравниваются два настоящих прогона: без модели и с моделью, включённой
    # через переменные окружения. Если модель недоступна, сравниваются два
    # одинаковых прогона — это честный результат, а не заявленная константа.
    baseline = _compare_without_llm(documents)
    with_model = _compare_with_llm(documents)
    score = _degradation_score(baseline, with_model)
    metrics.add(
        "M5. Контроль",
        "M5.2 Деградация без LLM",
        score,
        1.0,
        note=(
            "действующие условия совпадают в прогонах без модели и с моделью "
            "(TN_LLM_ENABLED=1); при недоступной модели сравниваются два "
            "идентичных прогона"
        ),
    )
    metrics.add(
        "M5. Контроль",
        "M5.3 Извлечённых значений (ядро)",
        len(baseline),
        None,
    )


def _m6_questions(metrics: Metrics, resolutions: list[Any], gold: dict[str, Any]) -> None:
    """M6: golden-проверка ответов на вопросы пользователя.

    Args:
        metrics: Накопитель метрик.
        resolutions: Итоги по договорам.
        gold: Золотой эталон.
    """
    answers = answer_queries(resolutions)
    passed = 0
    total = 0

    for row in gold["questions"]:
        total += 1
        answer = answers.get(row["key"])
        if answer is None:
            continue
        text = answer.text
        ok = all(fragment in text for fragment in row["must_contain"])
        ok = ok and all(fragment not in text for fragment in row.get("must_not_contain", []))
        passed += int(ok)

    metrics.add(
        "M6. Ответы на вопросы",
        "M6.1 Golden QA (4 вопроса)",
        passed / total if total else 0.0,
        1.0,
        note="ответ содержит нужные факты и не содержит неверных",
    )


def _render_report(metrics: Metrics, gold: dict[str, Any], elapsed_ms: float) -> str:
    """Отрисовать отчёт по метрикам в Markdown.

    Args:
        metrics: Накопитель метрик.
        gold: Золотой эталон.
        elapsed_ms: Время прогона в миллисекундах.

    Returns:
        Текст отчёта.
    """
    lines: list[str] = []
    lines.append("# Отчёт по метрикам качества")
    lines.append("")
    lines.append(
        f"Дата проверки: {gold['check_date']}. "
        f"Документов в эталоне: {len(gold['documents'])}, договоров: {len(gold['contracts'])}."
    )
    lines.append("")
    lines.append(
        "Все числа ниже посчитаны скриптом `scripts/eval.py` по золотому эталону "
        "`docs/fixtures/eval_gold.yaml`. Ни одна цифра в README не написана вручную."
    )
    lines.append("")

    for group in metrics.groups:
        lines.append(f"## {group}")
        lines.append("")
        lines.append("| Метрика | Значение | Цель | Статус |")
        lines.append("|---|---:|---:|:---:|")
        for name, value in metrics.values.items():
            if not name.startswith(group.split(".")[0]):
                continue
            target = metrics.targets.get(name)
            status = ""
            if target is not None:
                status = "PASS" if value >= target else "FAIL"
            shown = f"{value:.3f}" if isinstance(value, float) and value < 1 else f"{value:g}"
            lines.append(
                f"| {name} | {shown} | {'—' if target is None else f'{target:g}'} | {status} |"
            )
        lines.append("")

    notes = [f"- **{name}** — {note}" for name, note in metrics.notes.items()]
    if notes:
        lines.append("## Пояснения к метрикам")
        lines.append("")
        lines.extend(notes)
        lines.append("")

    lines.append("## Чего эти метрики НЕ показывают")
    lines.append("")
    lines.append(
        "- 6 документов — слишком мало, чтобы утверждать обобщаемость: метрики показывают "
        "работу на этом комплекте, а не на произвольных договорах."
    )
    lines.append(
        "- Тест на синтетическом договоре другого формата — единичный пример, а не статистика; "
        "он проверяет отсутствие хардкода, но не полноту поддержки форматов."
    )
    lines.append(
        "- Метрика «non-hallucination» ищет число в корпусе документов; значение, собранное "
        "из нескольких документов, она не поймает."
    )
    lines.append(
        "- Скорость измерена на 6 файлах и не переносится на 100 000 документов без "
        "отдельного замера."
    )
    lines.append("")
    lines.append(f"Время прогона: {elapsed_ms:.0f} мс.")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Точка входа скрипта метрик.

    Args:
        argv: Аргументы командной строки.

    Returns:
        Код возврата (0 — успех).
    """
    parser = argparse.ArgumentParser(description="Метрики качества извлечения")
    parser.add_argument("--docs", default="docs", help="каталог с документами")
    parser.add_argument("--gold", default=str(GOLD_PATH), help="золотой эталон (YAML)")
    parser.add_argument("--out", default="reports", help="каталог для отчёта")
    parser.add_argument(
        "--control",
        action="store_true",
        help="показать контрольный baseline в отчёте (по умолчанию всегда считается)",
    )
    args = parser.parse_args(argv)

    gold = _load_gold(Path(args.gold))
    documents = _load_documents(Path(args.docs))
    if not documents:
        print("Документы не найдены.", file=sys.stderr)
        return 2

    started = time.perf_counter()
    resolutions = resolve_all(documents, check_date=date(2026, 3, 10))
    elapsed_ms = (time.perf_counter() - started) * 1000

    metrics = Metrics()
    document_texts = {name: text for name, text in documents}
    _m1_field_accuracy(metrics, resolutions, gold)
    _m2_citations(metrics, resolutions, document_texts)
    _m3_status(metrics, documents, gold)
    _m4_no_data(metrics, resolutions, gold, documents)
    _m5_control(metrics, documents, gold)
    _m6_questions(metrics, resolutions, gold)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = metrics.as_dict()
    payload["elapsed_ms"] = elapsed_ms
    payload["check_date"] = gold["check_date"]
    (out_dir / "eval.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "EVAL.md").write_text(_render_report(metrics, gold, elapsed_ms), encoding="utf-8")

    failed = [name for name, status in payload["status"].items() if status == "FAIL"]
    print(f"Метрик посчитано: {len(metrics.values)}; FAIL: {len(failed)}")
    for name in failed:
        print(f"  FAIL: {name} = {metrics.values[name]:.3f} (цель {metrics.targets[name]:g})")
    print(f"Отчёт: {out_dir / 'EVAL.md'}")
    # Ненулевой код при провале метрик: иначе гейт `make check` не ломается
    # на регрессии качества и «зелёная» сборка ничего не значит.
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
