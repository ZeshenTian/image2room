#!/usr/bin/env bash
# Export a clean, history-free orphan release tree of image2room from HEAD,
# run strict OSS hygiene verification, and optionally publish to GitHub.
set -euo pipefail

MODE="--dry-run"
REPO_SLUG="ZeshenTian/image2room"
TAG="v1.0.0"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run|--publish) MODE="$1"; shift ;;
    --repo) REPO_SLUG="$2"; shift 2 ;;
    --tag) TAG="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done

REPO_ROOT="$(git rev-parse --show-toplevel)"
STAGING="$REPO_ROOT/artifacts/public-release-staging"
PYTHON_BIN="$REPO_ROOT/.venv/bin/python"
[[ -x "$PYTHON_BIN" ]] || PYTHON_BIN="python3"

# Move any previous staging export cleanly to trash or a rotated temp slot instead of destructive deletion
if [[ -e "$STAGING" ]]; then
  TRASH_DIR="$HOME/.Trash"
  if [[ -d "$TRASH_DIR" ]]; then
    mv "$STAGING" "$TRASH_DIR/image2room-staging-$(date +%Y%m%d-%H%M%S)"
  else
    mv "$STAGING" "${STAGING}.prev.$(date +%s)"
  fi
fi
mkdir -p "$STAGING"

# Export tracked files from HEAD only (guarantees untracked .handoff/, artifacts/, docs/research/ are excluded)
git -C "$REPO_ROOT" archive HEAD | tar -x -C "$STAGING"

# Defense in depth: ensure private paths never exist in staging
for p in ".handoff" "artifacts" "docs/research"; do
  if [[ -e "$STAGING/$p" ]]; then
    echo "ERROR: Private path '$p' was tracked in HEAD! Remove it from git index before public release." >&2
    exit 1
  fi
done

echo "=== Running strict OSS hygiene audit on staging tree ==="
"$PYTHON_BIN" "$REPO_ROOT/scripts/audit_oss_hygiene.py" --root "$STAGING" --public-tree

echo "=== Initializing clean single-commit orphan Git repository ==="
git -C "$STAGING" init -b main
git -C "$STAGING" add -A
git -C "$STAGING" commit -m "Initial public release: image2room v1.0.0"
git -C "$STAGING" tag -a "$TAG" -m "image2room $TAG"

COMMIT_COUNT="$(git -C "$STAGING" rev-list --count HEAD)"
echo "CLEAN_ORPHAN_READY: commits=$COMMIT_COUNT tag=$TAG staging=$STAGING"

if [[ "$MODE" == "--dry-run" ]]; then
  echo "Dry-run complete. Re-run with --publish to create/push https://github.com/$REPO_SLUG"
  exit 0
fi

echo "=== Publishing clean repository to https://github.com/$REPO_SLUG ==="
if ! gh repo view "$REPO_SLUG" >/dev/null 2>&1; then
  gh repo create "$REPO_SLUG" \
    --public \
    --description "Turn indoor photos into lightweight (<4 MB), editable, 60 FPS WebGL 3D rooms with dual baked lightmaps and natural-language editing." \
    --homepage "https://zeshentian.github.io/image2room/"
fi

git -C "$STAGING" remote remove origin >/dev/null 2>&1 || true
git -C "$STAGING" remote add origin "https://github.com/$REPO_SLUG.git"
git -C "$STAGING" push -u origin main
git -C "$STAGING" push origin "$TAG"

gh repo edit "$REPO_SLUG" \
  --add-topic threejs \
  --add-topic blender \
  --add-topic 3d-reconstruction \
  --add-topic webgl \
  --add-topic ai-3d \
  --add-topic interior-design || true

echo "PUBLIC_PUSH_COMPLETE: https://github.com/$REPO_SLUG"
