# Short commands for daily work. Run "make help" to see them all.
.PHONY: help env up down reset logs ps health psql data migrate sources ingest incremental pipeline transform transforms dbt validate retry runs checkpoints freshness quality quarantine clock schedule test test-unit lint keys admin users web metabase alerts reprocess demo-users e2e demo-video benchmark ci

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
	rm -rf data/raw/*/

logs:            
	docker compose logs -f

ps:              
	docker compose ps

health:          
	@curl -s localhost:8000/health; echo

psql:            
	docker compose exec postgres sh -c 'psql -U $$POSTGRES_USER -d $$POSTGRES_DB'

data:            
	docker compose exec api python -m commercelake.generator --out data/source/csv \
		$(if $(AS_OF),--as-of $(AS_OF))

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

incremental:
	docker compose exec api python -m commercelake.cli ingest $(or $(SOURCE),shop_csv) --incremental

pipeline:
	docker compose exec api python -m commercelake.cli ingest $(or $(SOURCE),shop_csv) --incremental --transform

transform:
	docker compose exec api python -m commercelake.cli transform

transforms:
	docker compose exec api python -m commercelake.cli transforms

dbt:
	docker compose exec api dbt $(or $(ARGS),build) --project-dir dbt --profiles-dir dbt

retry:
	docker compose exec api python -m commercelake.cli retry $(RUN)

checkpoints:
	docker compose exec api python -m commercelake.cli checkpoints

freshness:
	docker compose exec api python -m commercelake.cli freshness

clock:
	@curl -s -X POST -H "X-API-Key: $$(grep ^SHOP_API_KEY .env | cut -d= -f2)" \
		"localhost:$${MOCK_API_PORT:-8001}/_admin/clock$(if $(AS_OF),?as_of=$(AS_OF))"; echo

schedule:
	docker compose --profile scheduler up -d scheduler

validate:       
	docker compose exec api python -m commercelake.cli validate $(or $(SOURCE),shop_csv)

runs:            
	docker compose exec api python -m commercelake.cli runs

quality:         
	docker compose exec api python -m commercelake.cli quality

quarantine:     
	docker compose exec api python -m commercelake.cli quarantine \
		$(if $(DATASET),--dataset $(DATASET)) --limit 30

keys:
	@for n in JWT_SECRET READER_PASSWORD; do \
		echo "$$n=$$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"; done

admin:
	docker compose exec api python -m commercelake.cli create-admin --email $(EMAIL) --name "$(or $(NAME),Admin)"

users:
	docker compose exec api python -m commercelake.cli users

web:            ## the web app: http://localhost:3001
	@echo "Web app: http://localhost:$${WEB_PORT:-3001}  (make demo-users for test logins)"

metabase:       ## connect Metabase to the warehouse + create the dashboards
	docker compose exec api python -m commercelake.bi.metabase

alerts:
	docker compose exec api python -m commercelake.cli alerts

reprocess:      ## re-validate quarantined runs after a rule fix, then rebuild
	docker compose exec api python -m commercelake.cli reprocess $(or $(SOURCE),shop_csv)

demo-users:     ## demo.admin/operator/viewer@example.com, password Demo-Password-2026! (LOCAL ONLY)
	docker compose exec -T api python -m commercelake.cli demo-users

e2e:            ## browser tests (needs the stack + demo users)
	cd frontend && npx playwright test --project=app

demo-video:     ## record the demo walkthrough video into docs/demo/
	cd frontend && npx playwright test --project=demo && \
		cp test-results/demo-*/video.webm ../docs/demo/commercelake-demo.webm

benchmark:      ## measure ingestion, validation, transform and query speed
	docker compose exec api python -m commercelake.benchmark

ci: lint test   ## what CI runs for the backend
	cd frontend && npm run lint && npm run typecheck && npm run build

test:            
	pytest -q

test-unit:      
	pytest -q -m "not integration"

lint:           
	ruff check src tests
