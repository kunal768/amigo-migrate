# Amigo. Needs Docker, uv and Node (npm). Run `make help` for the list.
.DEFAULT_GOAL := help
SHELL := /bin/bash

help: ## Show the targets
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

frontend/node_modules/.package-lock.json: frontend/package-lock.json
	cd frontend && npm ci --no-audit --no-fund --loglevel=error

frontend/dist/index.html: frontend/node_modules/.package-lock.json $(shell find frontend/src frontend/index.html frontend/public -type f 2>/dev/null)
	cd frontend && npm run build --silent

ui: frontend/dist/index.html ## Build the web UI

deps: ## Install Python dependencies
	uv sync --quiet

demo: deps ui ## Start the databases, the server and a sabotaged demo run (no model needed)
	uv run python scripts/demo.py

demo-reset: ## Stop and remove the demo: databases, volumes and demo state
	docker compose down -v --remove-orphans
	rm -rf .demo

test: deps ## Python tests (full ~1.1M-row seed; ~10 minutes)
	uv run pytest -q

test-ui: frontend/node_modules/.package-lock.json ## UI unit tests (Vitest)
	cd frontend && npx vitest run

e2e: deps ui ## Browser tests: run detail, screenshots + axe, the M5 gate (Playwright)
	cd frontend && npx playwright test

package: ui ## Build the wheel (with the UI inside) into dist/ and check it installs and serves
	scripts/check_package.sh && AMIGO_REQUIRE_UI=1 uv build --wheel

image: ## Build the Docker image and check it (needs Docker)
	scripts/check_package.sh --docker

go-checker: ## Build the Go checker into dist-go/amigo-check (needs Go)
	cd checker-go && go build -o ../dist-go/amigo-check .

gates: deps ## Check the seed and the API end to end (scripts/check_seed.sh, scripts/check_api.sh)
	scripts/check_seed.sh && scripts/check_api.sh

record: deps ui ## Re-record the two demo videos into docs/media/
	cd frontend && npm run record && cd .. && scripts/convert_recordings.sh

bench-load: ## Load the four MigrationBench datasets from scratch (downloads Pagila and Chinook, ~4 MB)
	bench/datasets/demo-planted/load.sh && bench/datasets/chinook/load.sh && bench/datasets/pagila-mongo/load.sh

bench-reference: deps ## Check every MigrationBench reference contract with its hand-written transforms
	uv run python bench/check_reference.py demo-planted pagila chinook pagila-mongo

docs: ## Preview the docs site at http://127.0.0.1:8001 (mkdocs.yml)
	uv run --group docs mkdocs serve -a 127.0.0.1:8001

docs-build: ## Build the docs site into site/, failing on broken links
	uv run --group docs mkdocs build --strict

.PHONY: help ui deps demo demo-reset test test-ui e2e gates record package image go-checker bench-load bench-reference docs docs-build
