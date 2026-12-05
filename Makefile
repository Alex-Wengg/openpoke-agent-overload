# first Python 3.10+ found; override with make setup PYTHON=/path/to/python
PYTHON ?= $(shell command -v python3.11 || command -v python3.12 || command -v python3.13 || command -v python3.10 || echo python3)
PY := .venv/bin/python

.PHONY: setup test eval eval-replay

setup:  ## Python 3.10+ venv with the server and dev/eval dependencies
	$(PYTHON) -m venv .venv
	$(PY) -m pip install -q -r server/requirements-dev.txt

test:  ## unit and integration tests, no network
	$(PY) -m pytest -q

eval:  ## mock-model routing eval, upstream vs fork, no key
	$(PY) evals/run.py

eval-replay:  ## the recorded live runs, no key
	$(PY) evals/run.py --live anthropic:claude-haiku-5-5 --sizes 10,1000 --replay
	$(PY) evals/run.py --live anthropic:claude-sonnet-4-6 --sizes 1000 --conditions summarized --replay
