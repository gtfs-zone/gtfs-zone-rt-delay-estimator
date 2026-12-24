# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:python3.13-alpine AS builder

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN apk add --no-cache git

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra live --no-install-project

COPY src/ ./src/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra live

# ---

FROM python:3.13-alpine

WORKDIR /app


RUN addgroup -S bridge && adduser -S bridge -G bridge


COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/src /app/src

ENV PATH="/app/.venv/bin:$PATH"


RUN mkdir -p /app/beat && chown bridge:bridge /app/beat


USER bridge


CMD ["python", "-m", "gtfs_zone_rt_delay_estimator.main"]
