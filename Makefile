.DEFAULT_GOAL := help

.PHONY: install test lint clean help

install:
	uv sync

test:
	uv run pytest -v

lint:
	@echo "no linter configured yet"

clean:
	rm -rf .pytest_cache
	find . -path ./.venv -prune -o -type d -name __pycache__ -exec rm -rf {} +

help:
	@echo "Available targets:"
	@echo "  install  - Install dependencies with uv sync"
	@echo "  test     - Run test suite with pytest"
	@echo "  lint     - Run linter (placeholder)"
	@echo "  clean    - Remove .pytest_cache and __pycache__ folders"
	@echo "  help     - List available targets"
