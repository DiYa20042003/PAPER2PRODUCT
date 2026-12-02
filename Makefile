# Convenience targets (Linux/macOS/Git Bash). Windows PowerShell: see README.
PY ?= python

.PHONY: install test cov lint demo docker
install:
	$(PY) -m pip install -r requirements.txt -r requirements-dev.txt
test:
	cd backend && $(PY) -m pytest tests -q
cov:
	cd backend && $(PY) -m pytest tests -q --cov=app --cov=experiments --cov-report=term
lint:
	$(PY) -m ruff check backend run.py scripts && $(PY) -m ruff format --check backend run.py scripts
demo:
	$(PY) run.py
docker:
	docker compose up --build
