#!/usr/bin/env bash
set -euo pipefail
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
python_bin="${AGENTIC_PYTHON:-$script_dir/../.venv/bin/python}"
if [[ ! -x "$python_bin" ]]; then
  echo 'Create the Python environment first: uv sync --extra test (from agentic/)'
  exit 1
fi
exec "$python_bin" "$script_dir/run_local.py" --skip-build "$@"
