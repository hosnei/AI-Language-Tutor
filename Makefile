.PHONY: install dev test lint format lock migration backup docker-build docker-up

install:
	python -m pip install -r requirements-dev.lock && python -m pip install --no-deps -e .

dev:
	uvicorn app.main:app --reload --port 8000

test:
	pytest -q

lint:
	ruff check . && ruff format --check .

format:
	ruff format . && ruff check --fix .

# Pin dependencies after editing pyproject.toml (one lock for every OS and CPU).
lock:
	uv pip compile pyproject.toml --universal --python-version 3.11 -q -o requirements.lock
	uv pip compile pyproject.toml --universal --python-version 3.11 --extra dev -q -o requirements-dev.lock

# After changing app/db/tables.py:  make migration m="add xyz to profiles"
migration:
	alembic revision --autogenerate -m "$(m)"

backup:
	python -m app.tools.backup

docker-build:
	docker compose build

docker-up:
	docker compose up --build
