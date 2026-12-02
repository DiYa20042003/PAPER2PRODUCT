#!/usr/bin/env bash
# Start Paper2Product and open the browser (Linux, macOS, or Git Bash on Windows).
# Usage: scripts/demo.sh [port]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${1:-8000}"
for candidate in "$ROOT/.venv/bin/python" "$ROOT/backend/.venv/bin/python" \
                 "$ROOT/.venv/Scripts/python.exe" "$ROOT/backend/.venv/Scripts/python.exe"; do
  if [ -x "$candidate" ]; then PYTHON="$candidate"; break; fi
done
PYTHON="${PYTHON:-python3}"
echo "Using $PYTHON"
exec "$PYTHON" "$ROOT/run.py" --port "$PORT"
