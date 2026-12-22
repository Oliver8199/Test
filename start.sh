#!/bin/sh
# Mac / Linux 用。初回は必要な部品を入れるため数分かかる
cd "$(dirname "$0")" || exit 1
[ -x .venv/bin/python ] || python3 -m venv .venv || exit 1
.venv/bin/python -c "import flask, openpyxl" 2>/dev/null || .venv/bin/python -m pip install -q -r requirements.txt || exit 1
exec .venv/bin/python run.py
