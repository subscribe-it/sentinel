.PHONY: install test lint up down lab

install:
	uv sync --all-packages

test:
	uv run pytest

lint:
	uv run ruff check . && uv run ruff format --check . && uv run mypy libs services

up:
	docker compose -f deploy/compose/docker-compose.yml up -d

down:
	docker compose -f deploy/compose/docker-compose.yml down

lab:
	docker compose -f lab/docker-compose.lab.yml up -d
