#!/bin/bash
# Creates the virtual environment (.venv) and installs the libraries into it.
# Run once:  ./setup.sh      (again after requirements.txt changes)
# To force a specific interpreter:  PYTHON=/path/to/python3 ./setup.sh
set -e
cd "$(dirname "$0")"

# A Python is usable if it is 3.9+ and can load pyexpat and ssl (pip needs both;
# some Homebrew builds cannot load pyexpat on older macOS).
usable() {
    "$1" -c 'import sys, pyexpat, ssl; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null
}

# A previous failed run can leave a .venv without pip - recreate it.
if [ -d .venv ] && ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    echo "Removing incomplete .venv..."
    rm -rf .venv
fi

if [ ! -x .venv/bin/python ]; then
    PY=""
    if [ -n "$PYTHON" ]; then
        if ! usable "$PYTHON"; then
            echo "PYTHON=$PYTHON is not usable (needs Python 3.9+ with working pyexpat and ssl)."
            exit 1
        fi
        PY="$PYTHON"
    else
        for cand in python3 "$(uv python find --managed-python 2>/dev/null || true)" /usr/bin/python3; do
            [ -n "$cand" ] || continue
            if usable "$cand"; then
                PY="$cand"
                break
            fi
            command -v "$cand" >/dev/null 2>&1 && echo "Skipping unusable Python: $(command -v "$cand")"
        done
    fi
    if [ -z "$PY" ]; then
        echo "No usable Python 3.9+ found. Install Python: brew install python  (or from python.org)"
        exit 1
    fi
    echo "Creating .venv ($("$PY" --version 2>&1), $(command -v "$PY"))..."
    "$PY" -m venv .venv
fi

.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt
chmod +x run.sh 2>/dev/null || true

echo
echo "Done. Run the script with:  ./run.sh  (e.g. ./run.sh --dry-run)"
