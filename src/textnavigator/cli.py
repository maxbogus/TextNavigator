"""Командный интерфейс: прогон комплекта документов без веб-интерфейса.

Нужен для двух вещей: быстрый headless-прогон на демонстрации и запуск в
CI, где поднимать HTTP-сервер неудобно.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

from textnavigator.application.queries import answer_queries
from textnavigator.application.resolve import analyze_all
from textnavigator.config import build_llm_client, get_settings
from textnavigator.domain.entities import Analysis, FieldName

__all__ = ["main", "run_folder"]


def _load_documents(folder: Path) -> list[tuple[str, str]]:
    """Прочитать TXT-документы из каталога.

    Args:
        folder: Каталог с документами.

    Returns:
        Список пар (имя файла, текст).
    """
    documents: list[tuple[str, str]] = []
    for path in sorted(folder.glob("*.txt")):
        documents.append((path.name, path.read_text(encoding="utf-8")))
    return documents


def run_folder(folder: Path, check_date: date, llm_client: Any | None = None) -> list[Any]:
    """Вычислить действующие условия по каталогу документов.

    Args:
        folder: Каталог с TXT-документами.
        check_date: Дата проверки.
        llm_client: Клиент LLM для fallback на пропущенные поля (необязательно).

    Returns:
        Список итогов по договорам.
    """
    return analyze_folder(folder, check_date, llm_client).resolutions


def analyze_folder(folder: Path, check_date: date, llm_client: Any | None = None) -> Analysis:
    """Разобрать каталог документов: условия и реестр документов.

    Args:
        folder: Каталог с TXT-документами.
        check_date: Дата проверки.
        llm_client: Клиент LLM для fallback на пропущенные поля (необязательно).

    Returns:
        Итоги по договорам и отчёт по каждому загруженному файлу.
    """
    return analyze_all(_load_documents(folder), check_date=check_date, llm_client=llm_client)


def _format_table(resolutions: list[Any]) -> str:
    """Отрисовать таблицу условий в текстовом виде.

    Args:
        resolutions: Итоги по договорам.

    Returns:
        Таблица для stdout.
    """
    header = (
        f"{'Договор':<12} {'Поставщик':<26} {'Сумма':<16} {'Срок поставки':<16} "
        f"{'Неустойка':<12} Основание\n"
    )
    separator = "-" * 130 + "\n"
    lines = [header, separator]

    for resolution in resolutions:
        amount = resolution.fields.get(FieldName.AMOUNT)
        deadline = resolution.fields.get(FieldName.DELIVERY_DEADLINE)
        penalty = resolution.fields.get(FieldName.PENALTY_RATE)

        amount_display = amount.display if amount else "нет данных"
        deadline_display = deadline.display if deadline else "нет данных"
        penalty_display = penalty.display if penalty else "нет данных"

        basis = ""
        if amount and amount.evidence:
            basis = amount.evidence.filename
        elif deadline and deadline.evidence:
            basis = deadline.evidence.filename
        elif penalty and penalty.evidence:
            basis = penalty.evidence.filename

        supplier = resolution.supplier or "—"
        lines.append(
            f"{resolution.contract_no:<12} {supplier:<26} {amount_display:<16} "
            f"{deadline_display:<16} {penalty_display:<12} {basis}\n"
        )

        if amount and amount.superseded:
            previous = ", ".join(item.label for item in amount.superseded)
            lines.append(f"{'':<12} └─ ранее действовало: {previous}\n")

    return "".join(lines)


def _format_registry(analysis: Analysis) -> str:
    """Отрисовать реестр загруженных документов.

    Для каждого файла показано, куда он попал: в строку таблицы, в применённое
    допсоглашение, в предложения — и почему условия по нему не применяются.

    Args:
        analysis: Результат разбора комплекта.

    Returns:
        Текстовый блок с реестром документов.
    """
    lines: list[str] = []
    for report in analysis.documents:
        contract = report.linked_contract_no or report.contract_no or "—"
        lines.append(f"  • {report.filename} — {report.role.title_ru} ({contract})\n")
        lines.append(f"      {report.detail}\n")
        if report.reason:
            lines.append(f"      {report.reason}\n")
        for note in report.notes:
            lines.append(f"      {note}\n")
    if not lines:
        return "Документы не загружены.\n"
    return "".join(lines)


def _format_proposals(proposals: list[Any]) -> str:
    """Отрисовать несогласованные предложения.

    Args:
        proposals: Несогласованные предложения по всему комплекту.

    Returns:
        Текст для stdout.
    """
    blocks: list[str] = []
    for proposal in proposals:
        contract = proposal.contract_no or "—"
        blocks.append(f"Договор {contract}:\n")
        blocks.append(f"  • {proposal.description} — {proposal.filename}\n")
        blocks.append(f"    не применено: {proposal.reason}\n")
        if proposal.evidence:
            blocks.append(f"    основание: {proposal.evidence.label}\n")
            blocks.append(f"    «{proposal.evidence.quote[:160]}»\n")
    if not blocks:
        return "Несогласованных предложений не найдено.\n"
    return "\n".join(blocks)


def _format_answers(resolutions: list[Any]) -> str:
    """Отрисовать ответы на вопросы пользователя.

    Args:
        resolutions: Итоги по договорам.

    Returns:
        Текст для stdout.
    """
    lines: list[str] = []
    for answer in answer_queries(resolutions).values():
        lines.append(f"Вопрос: {answer.question}\n")
        lines.append(f"Ответ: {answer.text}\n")
        lines.append("\n")
    return "".join(lines)


def _contract_json(resolution: Any) -> dict[str, Any]:
    """Сериализовать итог по договору для JSON-вывода.

    Args:
        resolution: Итог по договору.

    Returns:
        Словарь с полями договора.
    """
    amount = resolution.fields.get(FieldName.AMOUNT)
    deadline = resolution.fields.get(FieldName.DELIVERY_DEADLINE)
    return {
        "contract_no": resolution.contract_no,
        "supplier": resolution.supplier,
        "amount": amount.display if amount else None,
        "deadline": deadline.display if deadline else None,
        "basis": amount.evidence.filename if amount and amount.evidence else None,
        "proposals": [_proposal_json(item) for item in resolution.proposals],
    }


def _document_json(report: Any) -> dict[str, Any]:
    """Сериализовать отчёт по документу для JSON-вывода.

    Args:
        report: Отчёт по загруженному документу.

    Returns:
        Словарь с ролью документа и причиной.
    """
    return {
        "filename": report.filename,
        "kind": report.kind.value,
        "signed": report.signed,
        "contract_no": report.contract_no,
        "role": report.role.value,
        "role_title": report.role.title_ru,
        "linked_contract_no": report.linked_contract_no,
        "detail": report.detail,
        "reason": report.reason,
        "notes": list(report.notes),
    }


def _proposal_json(proposal: Any) -> dict[str, Any]:
    """Сериализовать предложение для JSON-вывода.

    Args:
        proposal: Несогласованное предложение.

    Returns:
        Словарь с описанием предложения и причиной неприменения.
    """
    return {
        "contract_no": proposal.contract_no,
        "filename": proposal.filename,
        "description": proposal.description,
        "reason": proposal.reason,
    }


def _parse_date(raw: str) -> date:
    """Разобрать дату в формате ``ДД.ММ.ГГГГ`` или ``ГГГГ-ММ-ДД``.

    Args:
        raw: Исходная строка.

    Returns:
        Разобранная дата.

    Raises:
        argparse.ArgumentTypeError: Формат не распознан.
    """
    text = raw.strip()
    parts = text.split(".")
    if len(parts) == 1:
        iso_parts = text.split("-")
        if len(iso_parts) != 3:
            raise argparse.ArgumentTypeError("не удалось разобрать дату: " + repr(raw))
        year, month, day = (int(part) for part in iso_parts)
    else:
        day, month, year = (int(part) for part in parts)
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("дата не существует: " + repr(raw)) from exc


def main(argv: list[str] | None = None) -> int:
    """Точка входа CLI.

    Args:
        argv: Аргументы командной строки.

    Returns:
        Код возврата (0 — успех).
    """
    settings = get_settings()
    parser = argparse.ArgumentParser(
        prog="textnavigator",
        description="Проверка условий договоров поставки по комплекту TXT-документов",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="вычислить условия по каталогу")
    run_parser.add_argument(
        "folder",
        nargs="?",
        default=str(settings.docs_dir),
        help="каталог с TXT-документами (по умолчанию docs/)",
    )
    run_parser.add_argument(
        "--check-date",
        default=settings.check_date.strftime("%d.%m.%Y"),
        help="дата проверки в формате ДД.ММ.ГГГГ (по умолчанию 10.03.2026)",
    )
    run_parser.add_argument(
        "--json",
        action="store_true",
        help="вывести результат в JSON",
    )

    args = parser.parse_args(argv)

    if args.command == "run":
        folder = Path(args.folder)
        if not folder.is_dir():
            print(f"Каталог не найден: {folder}", file=sys.stderr)
            return 2

        try:
            check_date = _parse_date(args.check_date)
        except argparse.ArgumentTypeError as exc:
            print(str(exc), file=sys.stderr)
            return 2

        llm_client = build_llm_client(settings)
        analysis = analyze_folder(folder, check_date, llm_client)
        resolutions = analysis.resolutions

        # Разбор успешен, даже если базовых договоров в комплекте нет: все
        # загруженные файлы обработаны и попали в реестр. Ошибка — только
        # когда в каталоге нет ни одного документа.
        if not analysis.documents:
            print("В каталоге нет ни одного TXT-документа.", file=sys.stderr)
            return 1

        if args.json:
            payload = {
                "check_date": check_date.isoformat(),
                "documents": [_document_json(item) for item in analysis.documents],
                "contracts": [_contract_json(item) for item in resolutions],
                "proposals": [_proposal_json(item) for item in analysis.proposals],
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        print(f"Дата проверки: {check_date:%d.%m.%Y}\n")
        print(
            f"Обработано документов: {len(analysis.documents)}; "
            f"строк в таблице (договоров): {len(resolutions)}; "
            f"несогласованных предложений: {len(analysis.proposals)}\n"
        )
        print("Загруженные документы:\n")
        print(_format_registry(analysis))
        if not resolutions:
            print(
                "\nБазовые договоры не найдены: условия считаются по базовому "
                "договору,\nа в комплекте его нет. Все загруженные документы "
                "обработаны — их судьба\nи причины указаны в реестре выше.\n"
            )
        else:
            print("\nДействующие условия:\n")
            print(_format_table(resolutions))
        print("\nНесогласованные предложения (не применены):\n")
        print(_format_proposals(analysis.proposals))
        print("\nОтветы на вопросы:\n")
        print(_format_answers(resolutions))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
