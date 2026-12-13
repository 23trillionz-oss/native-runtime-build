#!/usr/bin/env bash
set -euo pipefail
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)"
PYTHON="${1:?usage: install-test-deps.sh /path/to/v11-python-wrapper target-dir}"
TARGET="${2:?usage: install-test-deps.sh /path/to/v11-python-wrapper target-dir}"
"$PYTHON" "$ROOT/verify-inputs.py" --wheels-only
mkdir -p "$TARGET"
PYTHONDONTWRITEBYTECODE=1 "$PYTHON" -m pip install \
  --no-index --find-links "$ROOT/wheelhouse" --require-hashes \
  --target "$TARGET" -r "$ROOT/requirements-stage12-test.lock"
PYTHONPATH="$TARGET" PYTHONDONTWRITEBYTECODE=1 "$PYTHON" - <<'PY'
import google.protobuf
import httpx
import pytest
import websockets
print("locked Linux test dependency imports: PASS")
print("protobuf", google.protobuf.__version__)
print("pytest", pytest.__version__)
print("httpx", httpx.__version__)
print("websockets", websockets.__version__)
PY
