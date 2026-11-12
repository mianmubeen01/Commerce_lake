# Short commands for daily work. Run "make help" to see them all.
.PHONY: help env up down reset logs ps health psql data test lint

help:            ## Show this help
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-8s %s\n", $$1, $$2}'

env:             ## Create .env from .env.example (only if .env does not exist)
	@test -f .env || cp .env.example .env && echo ".env ready"

up: env          ## Build and start all services
	docker compose up -d --build

down:            ## Stop all services (data is kept)
	docker compose down

reset:           ## Stop everything AND delete all data (fresh start)
	docker compose down -v

logs:            ## Follow logs of all services
	docker compose logs -f

ps:              ## Show running services
	docker compose ps

health:          ## Call the API health check
	@curl -s localhost:8000/health; echo

psql:            ## Open a SQL shell in the main database
	docker compose exec postgres sh -c 'psql -U $$POSTGRES_USER -d $$POSTGRES_DB'

data:            ## Generate synthetic source data into data/source/csv
	docker compose exec api python -m commercelake.generator --out data/source/csv

test:            ## Run tests
	pytest -q

lint:            ## Check code style
	ruff check src tests
