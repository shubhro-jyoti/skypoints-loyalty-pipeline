PY := .venv/bin/python
BIN := .venv/bin
DB := out/skypoints.duckdb

.PHONY: setup test lint demo day1 day2 clean

setup:
	python3 -m venv .venv
	$(BIN)/pip install -q -e '.[dev]'

test:
	$(BIN)/pytest -q

lint:
	$(BIN)/ruff check src tests
	$(BIN)/ruff format --check src tests

day1:
	$(BIN)/skypoints run data/samples --as-of 2024-01-15 --batch-id day1 --db $(DB)

day2:
	$(BIN)/skypoints run data/demo/day2 --as-of 2024-01-16 --batch-id day2 --db $(DB)

demo: clean day1 day2

clean:
	rm -rf out
