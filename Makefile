.PHONY: install test dev eval types lint

install:
	uv sync --locked
	npm --prefix web ci

types:
	uv run --locked python -m scripts.generate_types

lint:
	uv run --locked ruff check .
	uv run --locked ruff format --check .
	uv run --locked mypy
	npm --prefix web run lint
	npm --prefix web run format:check

test:
	uv run --locked pytest -q
	npm --prefix web run typecheck
	npm --prefix web test

dev:
	uv run --locked python -m scripts.dev

eval:
	uv run --locked python -m scripts.export_predictions
	uv run --locked python claret-outreach/score.py predictions.json
