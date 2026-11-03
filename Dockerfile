# syntax=docker/dockerfile:1
# TextNavigator — веб-приложение для проверки условий договоров.
# Двухстадийная сборка: builder собирает venv через uv, runtime получает
# только готовый venv. Конвенция: mcp-servers/.clinerules/DOCKERFILE_PATTERN.md

# ---- Stage 1: builder ----
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never

# uv закреплён версией — сборка воспроизводима.
RUN pip install --no-cache-dir uv==0.5.7

WORKDIR /app

# Сначала манифесты зависимостей: слой с зависимостями переиспользуется
# при изменении исходников.
# README нужен hatchling при сборке пакета (он указан в pyproject.toml).
COPY pyproject.toml uv.lock README.md ./

# Исходники нужны в builder: hatchling собирает wheel из src/textnavigator.
COPY src ./src

# --frozen — сборка падает, если uv.lock расходится с pyproject.toml;
# --no-dev — в образ попадают только runtime-зависимости.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv venv /app/.venv \
    && uv sync --frozen --no-dev

# Сам проект ставится отдельным wheel: uv sync 0.5.7 ставит его как
# editable-ссылку на /app/src, а в runtime-стадии этого пути нет — модуль
# textnavigator не находился бы. Wheel содержит те же файлы, что и src.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv build --wheel --out-dir /tmp/dist \
    && uv pip install --python /app/.venv/bin/python --no-deps /tmp/dist/*.whl \
    && rm -rf /tmp/dist

# ---- Stage 2: runtime ----
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    TN_HOST=0.0.0.0 \
    TN_PORT=8000 \
    TN_DB_PATH=/app/data/textnavigator.db

# Непривилегированный пользователь: приложение пишет только в каталог
# данных, который монтируется как volume.
RUN groupadd --system -g 1000 app \
    && useradd --system -u 1000 -g 1000 -d /app -s /bin/bash app \
    && mkdir -p /app/data \
    && chown app:app /app/data

WORKDIR /app

# Каталог данных: SQLite-база. Volume переживает пересборку образа.
VOLUME ["/app/data"]

COPY --from=builder /app/.venv /app/.venv
COPY --chown=app:app src ./src
COPY --chown=app:app docs ./docs

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=5 \
    CMD python -c "import urllib.request, sys; \
        sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).status == 200 else 1)"

CMD ["python", "-m", "uvicorn", "textnavigator.presentation.api:app", \
     "--host", "0.0.0.0", "--port", "8000"]
