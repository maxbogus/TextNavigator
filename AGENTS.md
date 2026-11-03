# AGENTS.md — TextNavigator

> Правила работы для любого ИИ-агента (Cline, Claude Code, Aider).
> Прочитать до любых изменений. Затем — `docs/ASSUMPTIONS.md`, чтобы понять,
> какие допущения заложены в извлечение.

---

## Что это за проект

Локальный прототип для специалиста по закупкам: из комплекта TXT-документов
(договоры, допсоглашения, письма) строит таблицу действующих условий на дату
проверки — **номер, поставщик, сумма, срок поставки** — и даёт проверяемое
основание каждого значения: имя файла, точную цитату и переход к абзацу.

| Атрибут | Значение |
|---|---|
| Источник требований | `reqs.md` (тестовое задание Product Owner) |
| Данные | `docs/01..06_*.txt` — 6 учебных документов, проверочная дата 10.03.2026 |
| Золотой эталон | `docs/fixtures/eval_gold.yaml` (задан вручную, независим от кода) |
| Стек | Python 3.11+, uv, FastAPI, Jinja2, SQLite (в плане), pydantic v2, httpx |
| Инструменты | ruff (линт+формат), mypy --strict, pytest |
| LLM | локальный ollama (`qwen2.5:3b`) — **только fallback**, выключен по умолчанию |
| Quality gate | `make check` = ruff + mypy + pytest + eval + сверка чисел README |
| Запуск | `make run` (веб на 127.0.0.1:8000), `make demo` (headless в stdout) |

## Структура

```
src/textnavigator/
  domain/entities.py         Доменные сущности: FieldValue, Evidence, Resolution, Proposal
  infrastructure/
    paragraphs.py             Нарезка на блоки и пункты + точные смещения в тексте
    dates.py / money.py       Разбор русских дат и денег (Decimal)
    llm.py                    Клиент ollama: circuit breaker, кэш, верификация цитаты
  application/
    classify.py               Классификация документа по СОДЕРЖАНИЮ (не по имени файла)
    extractors/               РЕЕСТР полей: base, amount, deadline
    resolve.py                Резолвер авторитета: что действует на дату проверки
    queries.py                Ответы на 4 вопроса + свободный текстовый запрос
  presentation/
    api.py, schemas.py        HTTP-слой
    templates/                Jinja2: таблица, исходный документ с подсветкой
  cli.py, config.py           Headless-прогон и настройки
scripts/
  eval.py                     6 слоёв метрик -> reports/EVAL.md + reports/eval.json
  docs_sync.py                Гейт: числа README == отчёт по метрикам
tests/                        358 тестов (unit / integration / security)
docs/
  ASSUMPTIONS.md              Реестр допущений A-01…
  AI_REPORT.md                Отчёт о вайбкодинге
  EVAL.md                     Как считаются метрики
  fixtures/                   Золотой эталон и синтетический договор
```

## Ключевые правила, нарушение которых ломает систему

1. **Правила — источник истины.** LLM не участвует в выборе того, какой
   документ действующий. Резолвер (`resolve.py`) работает **до** модели.
2. **Тип документа определяется по содержанию.** Имя файла и дата загрузки
   не влияют на приоритет. Это проверяется тестом `test_no_hardcode.py`.
3. **Неподписанный документ не может изменить условия.** Проект ДС и письмо
   попадают в панель предложений. Проверяется метрикой M3.3 (false-apply = 0).
4. **«Нет данных» лучше догадки.** Отсутствие значения — это состояние с
   причиной, а не пустая ячейка.
5. **Значение без цитаты не показывается.** Цитата — часть значения, а не
   украшение.
6. **LLM-ответ проходит верификацию цитаты.** Не нашёл цитату дословно —
   значение отбрасывается.

## Команды

```bash
make install        # uv sync --extra dev
make test           # pytest
make lint typecheck # ruff + mypy --strict
make eval           # пересчитать метрики -> reports/
make docs-sync      # влить метрики в README
make docs-check     # гейт: числа README == отчёт
make check          # полный гейт
make run            # веб-приложение
make demo           # headless-прогон
make help           # все цели
```

## Gotchas

- `docs/01..06_*.txt` — это **входные данные**, а не результат. Правки в них
  меняют ожидаемые значения в `docs/fixtures/eval_gold.yaml`.
- `reports/` в `.gitignore`: артефакты `make eval` пересоздаются.
- `uv.lock` коммитится; `.venv` — нет.
- `TN_CHECK_DATE` меняет дату проверки; `TN_LLM_ENABLED=1` включает модель.
- Ошибка `ValueError: too many values to unpack` в тестах API — формат
  загрузки файлов в httpx: `("files", (name, bytes, mime))`.
