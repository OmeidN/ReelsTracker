PY := .venv/bin/python
PIP := .venv/bin/pip
B := cd backend &&
# Newest Python >= 3.11 on PATH (macOS ships 3.9 as `python3`).
# Override with: make install PYTHON=/path/to/python3.12
PYTHON ?= $(shell for p in python3.13 python3.12 python3.11 python3; do \
	command -v $$p >/dev/null 2>&1 && $$p -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null && echo $$p && break; done)

.PHONY: install seed reset-db dev api web build sync schedule test auth-youtube auth-instagram auth-tiktok

install:            ## create the venv and install backend + frontend deps
	@if [ -z "$(PYTHON)" ]; then \
		echo "Python 3.11+ is required (found: $$(python3 --version 2>&1))."; \
		echo "On macOS: install Python 3.13 from https://www.python.org/downloads/macos/"; \
		echo "(or brew install python@3.12), open a new Terminal, then run: make install"; \
		exit 1; fi
	@echo "Using $(PYTHON) ($$($(PYTHON) --version))"
	$(PYTHON) -m venv --clear .venv
	$(PIP) install --upgrade pip
	$(PIP) install -r backend/requirements.txt
	cd frontend && npm install

seed:               ## wipe the database and fill it with fake data
	$(B) ../$(PY) -m app.seed

reset-db:           ## wipe the database (empty, ready for real data)
	rm -f data/reels.db
	$(B) ../$(PY) -c "from app.db import init_db; init_db()"
	@echo "Empty database at data/reels.db"

dev:                ## backend on :8000 + frontend on :5173 (open http://localhost:5173)
	$(MAKE) -j2 api web

api:
	$(B) ../.venv/bin/uvicorn app.main:app --reload --port 8000

web:
	cd frontend && npm run dev

build:              ## build the frontend; then `make api` serves everything on :8000
	cd frontend && npm run build

sync:               ## run every configured platform sync once
	$(B) ../$(PY) -m app.sync

schedule:           ## keep running and sync once a day at SYNC_TIME
	$(B) ../$(PY) -m app.sync --schedule

auth-youtube:       ## sign in with Google and store the YouTube refresh token in .env
	$(B) ../$(PY) -m app.auth youtube

auth-instagram:     ## paste an Instagram token from the Meta App Dashboard and store it in .env
	$(B) ../$(PY) -m app.auth instagram

auth-tiktok:        ## authorize your TikTok account for the TikTok for Business app; tokens go to .env
	$(B) ../$(PY) -m app.auth tiktok

test:
	$(B) ../.venv/bin/pytest -q
