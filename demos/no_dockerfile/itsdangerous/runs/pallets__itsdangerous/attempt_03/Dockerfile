FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_PREFERENCE=only-system

ENV VIRTUAL_ENV=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Install uv (pinned) for reproducible, lockfile-based installs.
RUN pip install --no-cache-dir "uv==0.7.0"

# Copy dependency manifests first to maximize layer caching.
COPY pyproject.toml uv.lock ./

# Pre-install locked dependency groups without the project itself.
RUN uv sync --locked --group tests --no-install-project

# Copy source, tests, and metadata required to build the distribution.
COPY src ./src
COPY tests ./tests
COPY README.md ./
COPY LICENSE.txt ./

# Install the project into the locked environment and build the wheel.
RUN uv sync --locked --group tests \
 && uv build --out-dir /app/dist

# Run as an unprivileged user.
RUN useradd --create-home --uid 10001 app && chown -R app:app /app

USER app

# ItsDangerous is a library (no service/port); default to the test suite.
CMD ["python", "-m", "pytest", "-v", "--tb=short"]