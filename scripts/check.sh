#!/bin/sh
# Lint, format, dead code, dependencies and tests; run by the pre-commit hook and CI.
set -e
uv sync --extra live
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync vulture
uv run --no-sync deptry src
uv run --no-sync pytest -q
