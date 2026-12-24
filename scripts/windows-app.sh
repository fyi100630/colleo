#!/bin/sh
# Runs the Windows app from this checkout on Linux, with the client's fake
# backends: its windows, pages and dialogues, never this screen or this mouse.
#   ELECTRON=/path/to/electron scripts/windows-app.sh [--settings]
# It also stands in for bin\colleo-windows.exe: scripts/windows-app.sh client ...
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
case "${1:-}" in
  client)
    shift
    case "${1:-}" in
      app) shift; exec "$ROOT/clients/target/debug/colleo-windows" app --fake "$@" ;;
      apps) echo "${COLLEO_FAKE_APPS:-[]}"; exit 0 ;;
    esac
    exit 2 ;;
  brain) shift; exec "$ROOT/.venv/bin/python" -m colleo.cli serve --host 127.0.0.1 "$@" ;;
  speech-model | update | browser | rooms) exec "$ROOT/.venv/bin/python" -m colleo.cli "$@" ;;
  --light-browser) exec "${ELECTRON:-electron}" --no-sandbox "$ROOT/clients/windows/app/shell" "$@" ;;
  script) shift; exec "$ROOT/.venv/bin/python" -I "$@" ;;
  pdf) exit 1 ;;
esac
export COLLEO_BROWSER_ONE=1 COLLEO_CHANNEL=port COLLEO_WEBKIT="$ROOT/scripts/windows-app.sh"
COLLEO_APPRUN="$ROOT/scripts/windows-app.sh" COLLEO_APP_PYTHON="${COLLEO_APP_PYTHON:-$ROOT/.venv/bin/python}" \
  exec "${ELECTRON:-electron}" "$ROOT/clients/windows/app/shell" "$@"
