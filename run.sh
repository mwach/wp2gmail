#!/bin/bash
# Runs wp2gmail.py inside .venv. Arguments are passed through,
# e.g.  ./run.sh --dry-run   ./run.sh --auth   ./run.sh --loop 180
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
    echo "No .venv environment - run ./setup.sh first" >&2
    exit 1
fi
exec .venv/bin/python wp2gmail.py "$@"
