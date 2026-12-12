#!/usr/bin/env bash
# One-command local developer setup for image2room (macOS & Linux).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "=== 1. Setting up Python 3.11+ virtual environment ==="
if command -v uv >/dev/null 2>&1; then
  uv venv .venv --python 3.11 || uv venv .venv
  uv pip install --python .venv/bin/python -e ".[studio,dev]"
else
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -e ".[studio,dev]"
fi

echo "=== 2. Installing Node.js dependencies (GLB QA & Web Studio) ==="
npm --prefix engine/node_tools install --no-audit --no-fund
npm --prefix apps/studio install --no-audit --no-fund

echo "=== 3. Checking Blender 4.2+ installation ==="
if command -v blender >/dev/null 2>&1; then
  blender --version | head -n 1
elif [[ -x "/Applications/Blender.app/Contents/MacOS/Blender" ]]; then
  /Applications/Blender.app/Contents/MacOS/Blender --version | head -n 1
else
  echo "WARNING: Blender 4.2+ not found on PATH. Install Blender 4.2 LTS or 5.x to build/rebake rooms locally."
fi

echo "=== Setup complete! ==="
echo "Next steps:"
echo "  cp .env.example .env"
echo "  .venv/bin/image2room studio      # Launch Local Web Studio at http://127.0.0.1:8787"
