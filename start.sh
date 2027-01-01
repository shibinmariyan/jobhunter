#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
# Check for a working pip, not just the folder: an interrupted setup leaves a broken .venv.
if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    python3 -m venv --clear .venv
fi
.venv/bin/python -m pip install -r requirements.txt
exec .venv/bin/python job_hunter.py dashboard
