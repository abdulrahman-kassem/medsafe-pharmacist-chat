#!/usr/bin/env bash
# One command to run the pharmacist assistant.
set -euo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-8000}"
PYTHON="${PYTHON:-python3}"

if ! "$PYTHON" -c "import fastapi, uvicorn, multipart" >/dev/null 2>&1; then
  echo "Installing the few packages the app needs…"
  "$PYTHON" -m pip install --quiet -r requirements.txt python-multipart
fi

echo
echo "  مساعد الصيدلي شغال على:  http://127.0.0.1:${PORT}/chat"
echo "  (Ctrl+C للإيقاف)"
echo
exec "$PYTHON" -m medsafe --port "$PORT"
