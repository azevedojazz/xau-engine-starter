# XAU Engine — imagem da API (Cloud Run / Antigravity Apps ou local com SQLite/PostgreSQL).
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.5.11 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# dependências primeiro (camada em cache)
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY config ./config
COPY alembic ./alembic
COPY alembic.ini ./
RUN uv sync --frozen --no-dev && mkdir -p /app/data /app/config && chmod 0777 /app/data

ENV PATH="/app/.venv/bin:${PATH}" \
    APP_ENV=prod \
    DATABASE_URL=sqlite:////app/data/xau.db \
    API_HOST=0.0.0.0 \
    API_PORT=8000 \
    PORT=8000

EXPOSE 8000

# create_app controla as migrações conforme AUTO_MIGRATE.
CMD ["sh", "-c", "exec uvicorn --factory xau.main:create_app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log"]
