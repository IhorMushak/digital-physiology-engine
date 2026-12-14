FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

# Install dependencies first (cached layer): uv.lock is committed, so the
# install is reproducible and does not need network resolution.
COPY pyproject.toml uv.lock ./
COPY src ./src

RUN pip install --no-cache-dir uv && uv sync --frozen --no-dev

# Runtime assets that live outside the python package
COPY config ./config
COPY static ./static

RUN useradd -m app \
    && mkdir -p /app/data \
    && chown -R app:app /app

USER app

EXPOSE 8000

CMD ["uvicorn", "dpe.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header", "--ws-ping-interval", "20", "--ws-ping-timeout", "20"]
