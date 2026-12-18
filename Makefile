# fsr-agentic-toolkit -- dev tasks. Mirrors CI (.github/workflows/tests.yml):
# `make test` runs the same pytest CI runs, from a local .venv.
VENV ?= .venv
PY   := $(VENV)/bin/python
# A uv-made venv has no pip (the lab's does not): fall back to `uv pip` against the same interpreter.
PIP_INSTALL := $(shell test -x $(VENV)/bin/pip && echo $(VENV)/bin/pip install || echo uv pip install --python $(VENV)/bin/python)

.PHONY: help install hooks ci test lint fix clean
help: ## Show this help
	@grep -hE '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | sort | \
	  awk 'BEGIN{FS=":.*?## "}{printf "  %-10s %s\n",$$1,$$2}'

$(VENV):
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install --quiet --upgrade pip

install: $(VENV) ## Editable install with dev deps (pytest + ruff) into .venv, plus the pre-push hook
	$(PIP_INSTALL) --quiet --upgrade -e ".[dev]"
	@python3 scripts/install_hooks.py

hooks: $(VENV) ## Install only the pre-push hook (ruff + floor check + pytest), no pip install
	@python3 scripts/install_hooks.py

ci: install ## Everything tests.yml runs, in the locked-ruff .venv: ruff check, floor check, pytest
	$(PY) -m ruff --version | grep -q '^ruff 0.17.2$$' || { echo "ci: ruff must be 0.17.2 (the dev extra pin)" >&2; exit 1; }
	$(PY) -m ruff check .
	$(PY) scripts/check_floors.py
	$(PY) -m pytest -q

test: install ## Run the full test suite (what CI runs)
	$(PY) -m pytest -q

lint: install ## ruff check (also a CI gate)
	$(PY) -m ruff check .

fix: install ## ruff check --fix (safe fixes only)
	$(PY) -m ruff check --fix .

clean: ## Remove the .venv and test/lint caches
	rm -rf $(VENV) .pytest_cache .ruff_cache

.PHONY: docs-reference docs
docs-reference: ## regenerate docs/reference from the tool registry and skills
	.venv/bin/python scripts/gen_reference.py

docs: docs-reference ## build the docs site locally (strict)
	uvx --with mkdocs-material mkdocs build --strict -d site

# Agent evals (evals/README.md). On the lab: make eval-lab [ONLY=goal,goal] [MODEL=litellm/frank-default] [BOX=/soar/92]
EVAL_PY ?= /opt/homelab/agent-mcp/venv/bin/python
MODEL ?= litellm/frank-default
BOX ?= /soar/92
eval-check: ## validate the agent eval goal files
	$(PY) evals/harness.py check

eval-lab: ## run the agent evals on the lab (opencode on Frank against $(BOX))
	$(EVAL_PY) evals/harness.py run $(if $(ONLY),--only $(ONLY)) \
	  --toolkit /opt/homelab/agent-mcp/fsr-mcp-vault.sh --toolkit-env FSR_VAULT_PATH=$(BOX) \
	  --env-file /opt/homelab/code-terminal/opencode.env --opencode $(HOME)/.opencode/bin/opencode --model $(MODEL)
