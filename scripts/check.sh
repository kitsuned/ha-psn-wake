#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
.venv/bin/ruff check custom_components tests scripts
.venv/bin/ruff format --check custom_components tests scripts
.venv/bin/mypy custom_components
.venv/bin/python -m pytest --cov=custom_components.playstation_cloud_wake --cov-report=term-missing "$@"
