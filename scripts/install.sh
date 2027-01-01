#!/usr/bin/env bash
# Install local project dependencies on macOS or Linux. No credentials required.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

if ! command -v npm >/dev/null || ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) >= 22 ? 0 : 1)'; then
  echo "Install Node.js 22 or newer with npm, then rerun this script." >&2
  exit 1
fi

echo "=== 1. Python environment ==="
if [[ ! -x .venv/bin/python ]]; then
  if command -v python3.11 >/dev/null; then
    python3.11 -m venv .venv
  elif command -v uv >/dev/null; then
    uv venv .venv --python 3.11
  else
    python3 -m venv .venv
  fi
fi
.venv/bin/python -c 'import sys; sys.version_info >= (3, 11) or sys.exit("Python 3.11+ required in .venv")'
if command -v uv >/dev/null; then
  uv pip install --python .venv/bin/python "pip>=26.2" "setuptools>=84.1" -e ".[studio,dev]"
else
  .venv/bin/python -m pip install --upgrade pip setuptools
  .venv/bin/python -m pip install -e ".[studio,dev]"
fi

echo "=== 2. Locked GLB and Studio dependencies ==="
npm --prefix engine/node_tools ci --no-audit --no-fund
npm --prefix apps/studio ci --no-audit --no-fund

echo "=== 3. Blender availability ==="
.venv/bin/python -c 'from engine.pipeline.blender import discover
import subprocess
try:
    print(subprocess.check_output([discover(), "--version"], text=True).splitlines()[0])
except RuntimeError as error:
    print(f"WARNING: {error} before building rooms.")'
echo "Next: npm run studio:build, then follow Rebuild First Room in README.md."
