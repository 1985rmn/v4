.PHONY: bootstrap start status run-backend

bootstrap:
	./scripts/bootstrap.sh

start:
	./scripts/start_v4.sh

status:
	./scripts/status_v4.sh

run-backend:
	PYTHONPATH=. python -m app.main
