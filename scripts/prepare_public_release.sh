#!/usr/bin/env bash
# Produce an audited source archive without changing refs or contacting a remote.
set -euo pipefail
if [[ $# -gt 1 || ${1:---dry-run} != --dry-run ]]; then
  echo "Usage: bash scripts/prepare_public_release.sh [--dry-run] (local only)" >&2
  exit 2
fi
cd "$(git rev-parse --show-toplevel)"
if [[ -n "$(git status --porcelain --untracked-files=all)" ]]; then
  echo "Commit or isolate pending changes before packaging HEAD." >&2
  exit 1
fi
python="$PWD/.venv/bin/python"
[[ -x "$python" ]] || python=python3
rev=$(git rev-parse HEAD)
mkdir -p artifacts
stage=$(mktemp -d "$PWD/artifacts/release.XXXXXXXX")
name="image2room-${rev:0:12}"
git archive --prefix="$name/" --format=tar.gz -o "$stage/source.tmp" "$rev"
tar -xzf "$stage/source.tmp" -C "$stage"
"$python" -B "$stage/$name/scripts/audit_oss_hygiene.py" --root "$stage/$name" --public-tree
"$python" -B "$stage/$name/scripts/audit_assets.py" --require-clear
cd "$stage"
mv source.tmp "$name.tar.gz"
"$python" -c 'import hashlib, pathlib, sys
p = pathlib.Path(sys.argv[1])
print(hashlib.sha256(p.read_bytes()).hexdigest(), p.name, sep="  ")' "$name.tar.gz" > SHA256SUMS
echo "Verified $rev in $stage"
cat SHA256SUMS
