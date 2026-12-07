# first Python 3.10+ found; override with make setup PYTHON=/path/to/python
PYTHON ?= $(shell command -v python3.11 || command -v python3.12 || command -v python3.13 || command -v python3.10 || echo python3)
PY := .venv/bin/python

.PHONY: setup test eval eval-e2e eval-ablation eval-replay

setup:  ## Python 3.10+ venv with the server and dev/eval dependencies
	$(PYTHON) -m venv .venv
	$(PY) -m pip install -q -r server/requirements-dev.txt

test:  ## unit and integration tests, no network
	$(PY) -m pytest -q

eval:  ## mock-model routing eval, upstream vs fork, no key
	$(PY) evals/run.py

NO_CARDS := OPENPOKE_AGENT_DIRECTORY_OPEN_CARDS=0,OPENPOKE_AGENT_DIRECTORY_MATCHES=0
ALL_NAMES := OPENPOKE_AGENT_DIRECTORY_LIMIT=100000
NO_CHECK := OPENPOKE_AGENT_OWNER_CHECK=0

eval-e2e:  ## mock eval where dispatched agents really run; checks reminders and sends, no key
	$(PY) evals/run.py --policies oracle,name_match --variant e2e --e2e

eval-ablation:  ## mock eval with one part of the fork switched off at a time, no key
	$(PY) evals/run.py --policies oracle,name_match --variant ablation-no-cards --fork-env $(NO_CARDS)
	$(PY) evals/run.py --policies oracle,name_match --variant ablation-all-names --fork-env $(ALL_NAMES)
	$(PY) evals/run.py --policies oracle,name_match --variant ablation-no-check --fork-env $(NO_CHECK)

eval-replay:  ## the recorded live runs (main, Sonnet check, ablations, held-out, end to end), no key
	$(PY) evals/run.py --live anthropic:claude-haiku-5-5 --sizes 10,1000 --replay
	$(PY) evals/run.py --live anthropic:claude-sonnet-4-6 --sizes 1000 --conditions summarized --replay
	$(PY) evals/run.py --live anthropic:claude-haiku-5-5 --sizes 1000 --conditions summarized --replay --variant ablation-no-cards --fork-env $(NO_CARDS)
	$(PY) evals/run.py --live anthropic:claude-haiku-5-5 --sizes 1000 --conditions summarized --replay --variant ablation-all-names --fork-env $(ALL_NAMES)
	$(PY) evals/run.py --live anthropic:claude-haiku-5-5 --sizes 1000 --conditions summarized --replay --variant ablation-no-check --fork-env $(NO_CHECK)
	$(PY) evals/run.py --live anthropic:claude-haiku-5-5 --sizes 10,1000 --cases holdout --replay --variant holdout
	$(PY) evals/run.py --live anthropic:claude-haiku-5-5 --sizes 10,1000 --replay --variant e2e --e2e
	$(PY) evals/run.py --live anthropic:claude-haiku-5-5 --sizes 10,1000 --cases holdout --replay --variant holdout/e2e --e2e
	$(PY) evals/run.py --live anthropic:claude-sonnet-4-6 --sizes 1000 --conditions summarized --replay --variant e2e --e2e
