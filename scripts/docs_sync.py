#!/usr/bin/env python3
"""Гейт согласованности чисел в README и отчёта по метрикам.

Зачем. В наработке ``finance_academy`` числа в презентации расходились с
документами («на слайде 1 461, в документах 1 193, в тестах 1 466»), и
решением стал единый источник чисел ``canon.py`` плюс гейт, который падает
при расхождении. Здесь тем же способом README не может разойтись с
``reports/eval.json``: все метрики подставляются в README скриптом, а
``--check`` валидирует, что в README стоят именно актуальные значения.

Запуск::

    uv run python scripts/docs_sync.py --readme README.md --eval reports/eval.json
    uv run python scripts/docs_sync.py --readme README.md --eval reports/eval.json --check
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

#: Маркер блока метрик в README. Между маркерами числа генерируются.
BEGIN_MARKER = "<!-- METRICS:BEGIN -->"
END_MARKER = "<!-- METRICS:END -->"

#: Метрики, которые попадают в README (прочие — в полный отчёт).
#: Метрики, попадающие в таблицу README.
#:
#: Записка для Product Owner ограничена двумя страницами, поэтому в README
#: идёт четыре ключевые метрики — по одной на каждый критерий оценки:
#: корректность, доказуемость, работа со статусом и отсутствие выдумки.
#: Полный набор (27 метрик) — в ``reports/EVAL.md``.
REPORTED_METRICS = (
    "M1.1 Field accuracy (micro)",
    "M2.1 Citation verifiability",
    "M3.3 False-apply rate (неподписанных применено)",
    "M4.2 Non-hallucination rate",
)

#: Человекочитаемые подписи для README.
TITLES = {
    "M1.1 Field accuracy (micro)": "Точность извлечения полей (micro)",
    "M1.3 По полю «penalty_rate»": "Точность извлечения ставки неустойки",
    "M1.5 «Договор целиком верен»": "Договоров с полностью верной строкой",
    "M2.1 Citation verifiability": "Цитат, дословно найденных в исходнике",
    "M3.3 False-apply rate (неподписанных применено)": "Неподписанных документов, применённых как изменение",
    "M3.5 Документы без потерь": "Загруженных документов с явным отчётом об обработке",
    "M3.6 Реестр виден при частичном комплекте": (
        "Документов с явным отчётом, когда нет базовых договоров"
    ),
    "M4.2 Non-hallucination rate": "Значений, взятых из текста документов",
    "M5.1 Naive baseline accuracy": "Точность наивного baseline (контроль)",
    "M6.1 Golden QA (4 вопроса)": "Верных ответов на 4 вопроса пользователя",
}


def _format_value(value: float) -> str:
    """Отформатировать значение метрики для README.

    Args:
        value: Значение метрики.

    Returns:
        Отображаемая строка.
    """
    if isinstance(value, float) and value < 1:
        return f"{value * 100:.1f}%"
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.3f}"


def build_block(payload: dict[str, Any]) -> str:
    """Собрать блок метрик для README.

    Args:
        payload: Содержимое ``reports/eval.json``.

    Returns:
        Текст блока между маркерами.
    """
    values = payload.get("values", {})
    targets = payload.get("targets", {})
    status = payload.get("status", {})

    lines = [
        BEGIN_MARKER,
        "",
        "| Метрика | Значение | Цель | Статус |",
        "|---|---:|---:|:---:|",
    ]
    for name in REPORTED_METRICS:
        if name not in values:
            continue
        target = targets.get(name)
        target_text = "—" if target is None else _format_value(target)
        lines.append(
            f"| {TITLES.get(name, name)} | {_format_value(values[name])} | "
            f"{target_text} | {status.get(name, '—')} |"
        )
    # Число метрик берём из отчёта, а не из константы: иначе гейт ломается
    # при каждой новой метрике (так уже было с 24 -> 25).
    total_metrics = len(values)
    # Русские числительные: 1 метрика, 2-4 метрики, 5-20 метрик, 21 метрика.
    tail = total_metrics % 100
    if 11 <= tail <= 14:
        metric_word = "метрик"
    elif tail % 10 == 1:
        metric_word = "метрика"
    elif 2 <= tail % 10 <= 4:
        metric_word = "метрики"
    else:
        metric_word = "метрик"
    lines.extend(
        [
            "",
            f"_Полный отчёт ({total_metrics} {metric_word}, 6 слоёв): "
            "[`reports/EVAL.md`](reports/EVAL.md). "
            "Метрики посчитаны скриптом `make eval`; значения выше — из "
            "`reports/eval.json`, гейт `make docs-check` следит за их согласованностью._",
            "",
            END_MARKER,
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Точка входа гейта.

    Args:
        argv: Аргументы командной строки.

    Returns:
        Код возврата (0 — согласованно, 1 — расхождение).
    """
    parser = argparse.ArgumentParser(description="Сверка чисел README с отчётом по метрикам")
    parser.add_argument("--readme", default="README.md")
    parser.add_argument("--eval", default="reports/eval.json")
    parser.add_argument(
        "--check",
        action="store_true",
        help="только проверить, не переписывая README",
    )
    args = parser.parse_args(argv)

    readme_path = Path(args.readme)
    eval_path = Path(args.eval)

    if not eval_path.is_file():
        print(f"Отчёт не найден: {eval_path}. Сначала выполните `make eval`.", file=sys.stderr)
        return 2

    payload = json.loads(eval_path.read_text(encoding="utf-8"))
    block = build_block(payload)

    if not readme_path.is_file():
        print(f"README не найден: {readme_path}", file=sys.stderr)
        return 2

    text = readme_path.read_text(encoding="utf-8")
    if BEGIN_MARKER not in text or END_MARKER not in text:
        print(
            f"В README нет блока метрик: вставьте маркеры {BEGIN_MARKER} и {END_MARKER}.",
            file=sys.stderr,
        )
        return 2

    pattern = re.compile(
        re.escape(BEGIN_MARKER) + r".*?" + re.escape(END_MARKER),
        re.DOTALL,
    )

    if args.check:
        current = pattern.search(text)
        if current is None or current.group(0) != block:
            print(
                "Числа в README разошлись с reports/eval.json.\n"
                "Выполните `make docs-sync`, чтобы обновить README.",
                file=sys.stderr,
            )
            return 1
        print("Числа в README согласованны с отчётом по метрикам.")
        return 0

    updated = pattern.sub(lambda _: block, text)
    readme_path.write_text(updated, encoding="utf-8")
    print(f"README обновлён: {len(REPORTED_METRICS)} метрик вставлено.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
