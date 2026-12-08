.PHONY: install test init run docker-build docker-run audit

install:
	python -m pip install -r requirements.txt

test:
	python -m pytest -q

init:
	python -m app.init_data

run:
	python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log

docker-build:
	docker build -t signalcheck .

docker-run:
	docker run --env-file .env -p 8000:8000 signalcheck

audit:
	python -m pip_audit -r requirements.txt
