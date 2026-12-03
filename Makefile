.PHONY: up up-dev up-prod down reset eval gate

# Sobe tudo do zero em production (estado inicial: base original, caches vazios).
up:
	docker compose down -v
	test -f .env || cp .env.example .env
	docker compose up -d --build --wait

# Troca só a aplicação para development (captura das mensagens enviadas ao modelo no trace).
up-dev:
	APP_ENV=development docker compose up -d --wait app

# Volta a aplicação para production.
up-prod:
	APP_ENV=production docker compose up -d --wait app

down:
	docker compose down -v

# Roda a suíte (relatório em evals/reports/). Pressupõe ambiente recém-subido com `make up`.
eval:
	python3 evals/run.py

# Roda a suíte e compara item a item com evals/baselines/v1-baseline.json.
gate:
	python3 evals/gate.py
