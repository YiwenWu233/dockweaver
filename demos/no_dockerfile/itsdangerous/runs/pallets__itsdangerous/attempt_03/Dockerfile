FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build

RUN pip install --no-cache-dir "flit_core<4"

COPY pyproject.toml README.md LICENSE.txt ./
COPY src/ ./src/

RUN python -m flit_core.wheel

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY --from=builder /build/dist/*.whl /tmp/dist/

RUN pip install --no-cache-dir /tmp/dist/*.whl pytest \
    && rm -rf /tmp/dist

RUN useradd --create-home --uid 10001 app \
    && chown -R app:app /app

USER app

CMD ["python3"]