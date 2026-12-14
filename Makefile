VENV := $(HOME)/.virtualenvs/nilpath-marketplace
PYTHON := $(VENV)/bin/python
PYTEST := $(VENV)/bin/pytest
BUILDKIT := $(VENV)/bin/nilpath-build
export PYTHONPATH := $(CURDIR)/tools/buildkit/src
export PATH := $(VENV)/bin:$(PATH)

.PHONY: install build check validate test test-static test-static-no-go test-behavioral release

install:
	uv venv $(VENV) --python 3.11 --allow-existing
	uv pip install -r pyproject.toml --python $(PYTHON)
	uv pip install -e tools/buildkit --python $(PYTHON)

build:
	$(BUILDKIT) build

check:
	$(BUILDKIT) validate

test: test-static test-behavioral

test-static: check
	$(PYTEST) tests/ tools/buildkit/tests/ -m "not behavioral" -v

test-static-no-go: check
	NILPATH_TEST_NO_GO=1 $(PYTEST) tests/ tools/buildkit/tests/ -m "not behavioral and not native_compiler" -v

test-behavioral:
	$(PYTEST) tests/test_behavioral.py -m behavioral -v -n auto

release:
	@test -n "$(PLUGIN)" -a -n "$(BUMP)" || { echo "usage: make release PLUGIN=<plugin> BUMP=<major|minor|patch>" >&2; exit 2; }
	$(PYTHON) tools/open_release.py --plugin "$(PLUGIN)" --bump "$(BUMP)"
