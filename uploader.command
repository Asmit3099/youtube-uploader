#!/bin/sh
# macOS/Linux launcher. Double-click (after `chmod +x uploader.command`) for the menu,
# or run: ./uploader.command <command> ...
cd "$(dirname "$0")" || exit 1
PY=.venv/bin/python
[ -x "$PY" ] || PY=python3
PYTHONPATH="$PWD/src" exec "$PY" -m social_uploader "$@"
