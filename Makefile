.PHONY: install test train serve offline offline-serve docker-up
install:
	python -m pip install -r requirements.txt

test:
	python -m pytest -q -rs

train:
	dvc repro

serve:
	REGISTRY_URI=models/serving uvicorn credit_scoring.api:app --host 127.0.0.1 --port 8000

offline:
	python -m credit_scoring.data --source synthetic --output work/offline/data
	python -m credit_scoring.train --data work/offline/data --registry work/offline/registry
	python -m credit_scoring.benchmark --model work/offline/registry/versions/v1 --data work/offline/data/test.csv --native-only --output work/offline/benchmark.json

offline-serve:
	MODEL_ENGINE=torch REGISTRY_URI=work/offline/registry uvicorn credit_scoring.api:app --host 127.0.0.1 --port 8000

docker-up:
	docker compose up --build -d credit-api frontend
