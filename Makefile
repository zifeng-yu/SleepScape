.PHONY: install run doctor check format browser-install browser-check clean clean-dev firmware-setup firmware-build firmware-check firmware-flash firmware-first-flash firmware-status firmware-configure firmware-collect

install:
	uv sync --locked

run:
	uv run --locked sleepscape serve

doctor:
	uv run --locked sleepscape doctor

check:
	uv run --locked ruff check .
	uv run --locked ruff format --check .
	uv run --locked pytest

format:
	uv run --locked ruff format .

browser-install:
	npm ci --ignore-scripts --no-audit --no-fund
ifneq ($(PLAYWRIGHT_CHANNEL),chrome)
	PLAYWRIGHT_BROWSERS_PATH=.browser-cache npx playwright install chromium
endif

browser-check:
	PLAYWRIGHT_BROWSERS_PATH=.browser-cache npm run test:browser

clean:
	python3 -B tools/clean_workspace.py

clean-dev:
	python3 -B tools/clean_workspace.py --include-dev-deps

firmware-setup:
	uv run --locked python tools/firmware.py setup

firmware-build:
	uv run --locked python tools/firmware.py build

firmware-check:
	uv run --locked python tools/firmware.py check

firmware-flash:
	uv run --locked python tools/firmware.py flash --port "$(PORT)"

firmware-first-flash:
	uv run --locked python tools/firmware.py first-flash --port "$(PORT)"

firmware-status:
	uv run --locked python tools/firmware.py status --port "$(PORT)"

firmware-collect:
	uv run --locked python tools/firmware.py collect --port "$(PORT)" --duration "$(or $(DURATION),180)"

firmware-configure:
	uv run --locked python tools/firmware.py configure --port "$(PORT)"
