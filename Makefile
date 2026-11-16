# Short commands for daily work. Run "make help" to see them all.
.PHONY: help env up down reset logs ps health psql data migrate sources ingest validate runs quality quarantine test test-unit lint

help:           
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-8s %s\n", $$1, $$2}'

env:           
	@test -f .env || cp .env.example .env && echo ".env ready"

up: env          
	docker compose up -d --build

down:            
	docker compose down

reset:           
	docker compose down -v

logs:            
	docker compose logs -f

ps:              
	docker compose ps

health:          
	@curl -s localhost:8000/health; echo

psql:            
	docker compose exec postgres sh -c 'psql -U $$POSTGRES_USER -d $$POSTGRES_DB'

data:            
	docker compose exec api python -m commercelake.generator --out data/source/csv

migrate:         
	docker compose exec api alembic upgrade head

sources:         
	-docker compose exec api python -m commercelake.cli sources add shop_csv --type csv \
		--config '{"path": "data/source/csv"}'
	-docker compose exec api python -m commercelake.cli sources add shop_api --type api \
		--config '{"base_url": "http://mock-shop-api:8001", "api_key_env": "SHOP_API_KEY"}'
	docker compose exec api python -m commercelake.cli sources test shop_csv
	docker compose exec api python -m commercelake.cli sources test shop_api

ingest:         
	docker compose exec api python -m commercelake.cli ingest $(or $(SOURCE),shop_csv)

validate:       
	docker compose exec api python -m commercelake.cli validate $(or $(SOURCE),shop_csv)

runs:            
	docker compose exec api python -m commercelake.cli runs

quality:         
	docker compose exec api python -m commercelake.cli quality

quarantine:     
	docker compose exec api python -m commercelake.cli quarantine \
		$(if $(DATASET),--dataset $(DATASET)) --limit 30

test:            
	pytest -q

test-unit:      
	pytest -q -m "not integration"

lint:           
	ruff check src tests
