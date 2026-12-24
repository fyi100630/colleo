#!/bin/sh
# Runs the Ubuntu app from this checkout: the debug client and the brain in .venv
# in place of the package's AppRun. For work on clients/linux/app.
#   make linux-app
#   scripts/linux-app.sh client ...   scripts/linux-app.sh brain ...
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
case "${1:-}" in
  client) shift; exec "$ROOT/clients/target/debug/colleo-linux" "$@" ;;
  brain) shift; exec "$ROOT/.venv/bin/colleo" serve --host 127.0.0.1 "$@" ;;
  speech-model | update) exec "$ROOT/.venv/bin/colleo" "$@" ;;
  script) shift; exec "$ROOT/.venv/bin/python" -I "$@" ;;
esac
COLLEO_APPRUN="$0" COLLEO_BRAIN_SOURCE="$ROOT/src" exec "${COLLEO_PYTHON:-/usr/bin/python3}" -I "$ROOT/clients/linux/app/colleo_app.py" "$@"
