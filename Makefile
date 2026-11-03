# ============================================================================
# TextNavigator — Makefile
# Tooling: uv (Python) + ruff (lint/format) + mypy (types) + pytest (tests)
# ============================================================================

SHELL := /usr/bin/env bash
.DEFAULT_GOAL := help

UV ?= uv
PY ?= python3
HOST ?= 127.0.0.1
PORT ?= 8000

# Docker
DOCKER ?= docker
IMAGE ?= textnavigator:local
DOCKER_PORT ?= 8000
#: Именованный volume с базой SQLite: переживает пересборку образа.
DOCKER_VOLUME ?= textnavigator-data

.PHONY: help install run serve demo test test-unit test-integration test-security \
        lint format typecheck eval eval-control docs-sync docs-check check clean \
        docker-build docker-run docker-up docker-down docker-logs docker-db-reset

# ---------------------------------------------------------------------------
# HELP
# ---------------------------------------------------------------------------
help: ## Показать список целей
	@printf "\n\033[1mTextNavigator — проверка условий договоров поставки\033[0m\n"
	@printf "Tooling: \033[36muv\033[0m + ruff + mypy + pytest\n\n"
	@printf "Использование: \033[36mmake <цель>\033[0m\n\n"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

# ---------------------------------------------------------------------------
# ЗАВИСИМОСТИ
# ---------------------------------------------------------------------------
install: ## Установить зависимости (uv sync --extra dev)
	$(UV) sync --extra dev

# ---------------------------------------------------------------------------
# ЗАПУСК
# ---------------------------------------------------------------------------
run: serve ## Запустить приложение (http://127.0.0.1:8000)

serve: ## Запустить веб-приложение
	$(UV) run uvicorn textnavigator.presentation.api:app --host $(HOST) --port $(PORT)

demo: ## Прогнать комплект документов без веба (таблица в stdout)
	$(UV) run python -m textnavigator.cli run docs --check-date 2026-03-10

# ---------------------------------------------------------------------------
# КАЧЕСТВО
# ---------------------------------------------------------------------------
lint: ## Линт + проверка форматирования
	$(UV) run ruff check src tests scripts
	$(UV) run ruff format --check src tests scripts

format: ## Автоформатирование
	$(UV) run ruff check --fix src tests scripts
	$(UV) run ruff format src tests scripts

typecheck: ## Проверка типов (mypy strict)
	$(UV) run mypy src scripts

test: ## Тесты (полный набор: unit + integration + security)
	$(UV) run pytest tests

test-unit: ## Модульные тесты
	$(UV) run pytest tests -m "not integration and not security"

test-integration: ## Тесты HTTP-слоя
	$(UV) run pytest tests -m integration

test-security: ## Тесты безопасности
	$(UV) run pytest tests -m security

# ---------------------------------------------------------------------------
# DOCKER
# ---------------------------------------------------------------------------

docker-build: ## Собрать образ textnavigator:local
	$(DOCKER) build -t $(IMAGE) .

docker-run: ## Запустить контейнер в foreground на порту DOCKER_PORT
	$(DOCKER) run --rm -p $(DOCKER_PORT):8000 --name textnavigator \
		-v $(DOCKER_VOLUME):/app/data $(IMAGE)

docker-up: docker-build ## Собрать и запустить в фоне (с volume для базы)
	$(DOCKER) rm -f textnavigator 2>/dev/null || true
	$(DOCKER) run -d -p $(DOCKER_PORT):8000 --name textnavigator \
		-v $(DOCKER_VOLUME):/app/data $(IMAGE)
	@echo "TextNavigator: http://127.0.0.1:$(DOCKER_PORT)"
	@echo "База (SQLite) в volume $(DOCKER_VOLUME)"

docker-down: ## Остановить и удалить контейнер (volume с базой сохраняется)
	$(DOCKER) rm -f textnavigator 2>/dev/null || true

docker-db-reset: ## Удалить volume с базой (данные будут потеряны)
	$(DOCKER) rm -f textnavigator 2>/dev/null || true
	$(DOCKER) volume rm $(DOCKER_VOLUME) 2>/dev/null || true
	@echo "Volume $(DOCKER_VOLUME) удалён."

docker-logs: ## Логи контейнера
	$(DOCKER) logs -f textnavigator

# ---------------------------------------------------------------------------
# МЕТРИКИ И ДОКУМЕНТАЦИЯ
# ---------------------------------------------------------------------------
eval: ## Посчитать метрики качества -> reports/EVAL.md + reports/eval.json
	$(UV) run python scripts/eval.py --docs docs --out reports

eval-control: ## Метрики + контрольный baseline (naive) и проверка деградации
	$(UV) run python scripts/eval.py --docs docs --out reports --control

docs-sync: ## Влить актуальные метрики из reports/eval.json в README
	$(UV) run python scripts/docs_sync.py --readme README.md --eval reports/eval.json

docs-check: ## Убедиться, что числа в README совпадают с отчётом (гейт)
	$(UV) run python scripts/docs_sync.py --readme README.md --eval reports/eval.json --check

check: lint typecheck test eval docs-check ## Полный гейт: линт + типы + тесты + метрики + числа в README

clean: ## Убрать кэши
	find . -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
	rm -rf .pytest_cache .mypy_cache .ruff_cache
