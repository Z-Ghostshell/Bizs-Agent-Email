FROM python:3.11-slim

COPY --from=ghcr.io/astral-sh/uv:0.10.10 /uv /bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock .python-version README.md alembic.ini ./
COPY vendor ./vendor
COPY hysp_mail ./hysp_mail
COPY alembic ./alembic

RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8000

CMD ["uv", "run", "bizs-agent-email", "server", "start", "--host", "0.0.0.0", "--port", "8000"]
