# --- Stage 1: Builder ---
FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
ARG TARGETARCH

WORKDIR /app

COPY pyproject.toml uv.lock ./

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

COPY . .

RUN set -eu; \
    case "$TARGETARCH" in \
        amd64) tailwind_arch=x64 ;; \
        arm64) tailwind_arch=arm64 ;; \
        *) echo "Unsupported Tailwind build architecture: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    python -c "from urllib.request import urlretrieve; urlretrieve('https://github.com/tailwindlabs/tailwindcss/releases/download/v3.4.17/tailwindcss-linux-${tailwind_arch}', '/tmp/tailwindcss')"; \
    chmod +x /tmp/tailwindcss; \
    mkdir -p static/css; \
    /tmp/tailwindcss --config tailwind.config.js --input tailwind.input.css --output static/css/app.css --minify

# --- Stage 2: Runtime ---
FROM python:3.14-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv
COPY . .
COPY --from=builder /app/static/css/app.css /app/static/css/app.css

RUN SECRET_KEY=build-only python manage.py collectstatic --noinput \
    && chmod +x /app/entrypoint.sh

EXPOSE 8002

ENTRYPOINT ["/app/entrypoint.sh"]
