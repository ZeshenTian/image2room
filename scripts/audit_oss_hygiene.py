#!/usr/bin/env python3
"""Open-source repository hygiene, license isolation, and public-tree compliance gate."""
from __future__ import annotations

import argparse
import ast
import os
import re
import sys
from pathlib import Path

SKIP_DIRS = {
    ".git",
    ".venv",
    ".venv-metric",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    "dist",
    "image2room.egg-info",
    ".handoff",
    "artifacts",
}

TEXT_EXTS = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".mjs",
    ".cjs",
    ".json",
    ".md",
    ".yml",
    ".yaml",
    ".sh",
    ".toml",
    ".txt",
    ".html",
    ".css",
    ".env",
    ".example",
    "",
}

# Construct forbidden tokens dynamically so this audit script itself stays 100% clean.
BANNED_PATTERNS = [
    ("legacy_project_ref", re.compile(r"yy" + r"[-_]room", re.IGNORECASE)),
    ("personal_home_path", re.compile(r"/U" + r"sers/")),
    ("local_key_wrapper", re.compile(r"with" + r"-ai-keys")),
    ("commercial_ref", re.compile(r"comm" + r"ercial/|rooms\.comm" + r"ercial", re.IGNORECASE)),
    ("legacy_3dgs_ref", re.compile(r"splat" + r"forge|\.world" + r"\.zip", re.IGNORECASE)),
    ("secret_google_key", re.compile(r"\b" + "AI" + r"za[0-9A-Za-z_-]{20,}")),
    ("secret_openai_key", re.compile(r"\b" + "sk" + r"-[0-9A-Za-z_-]{20,}")),
    ("secret_meshy_key", re.compile(r"\b" + "msy" + r"_[0-9A-Za-z_-]{16,}")),
    ("secret_tripo_key", re.compile(r"\b" + "tsk" + r"_[0-9A-Za-z_-]{16,}")),
]

MAX_DEMO_GLB_BYTES = 4 * 1024 * 1024


def audit(root: Path, *, public_tree: bool = False) -> list[str]:
    errors: list[str] = []
    root = root.resolve()

    if public_tree:
        for forbidden_dir in (".handoff", "artifacts", "docs/research"):
            if (root / forbidden_dir).exists():
                errors.append(f"Forbidden private directory present in public tree: {forbidden_dir}")

    # 1. Check MIT/GPL-3.0 process isolation: no `import bpy` outside engine/blender_worker/
    for py_path in root.rglob("*.py"):
        rel = py_path.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if not public_tree and rel.parts[:2] == ("docs", "research"):
            continue
        if rel.parts[:2] == ("engine", "blender_worker"):
            continue
        try:
            tree = ast.parse(py_path.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError as exc:
            errors.append(f"Python syntax error in {rel}: {exc}")
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "bpy" or alias.name.startswith("bpy."):
                        errors.append(f"GPL isolation violation (`import bpy`) outside blender_worker: {rel}")
            elif isinstance(node, ast.ImportFrom):
                if node.module and (node.module == "bpy" or node.module.startswith("bpy.")):
                    errors.append(f"GPL isolation violation (`from bpy`) outside blender_worker: {rel}")

    # 2. Scan tracked/repo text files for banned strings, private paths, or leaked keys
    for dirpath, dirnames, filenames in os.walk(root):
        dp = Path(dirpath)
        rel_dir = dp.relative_to(root)
        dirnames[:] = [
            d
            for d in dirnames
            if d not in SKIP_DIRS and (public_tree or (rel_dir.parts + (d,))[:2] != ("docs", "research"))
        ]
        for fname in filenames:
            if fname == ".git":
                continue
            fpath = dp / fname
            rel = fpath.relative_to(root)
            if fpath.suffix.lower() not in TEXT_EXTS and fname != "Dockerfile":
                continue
            try:
                if fpath.stat().st_size > 2 * 1024 * 1024:
                    continue
                content = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for label, pat in BANNED_PATTERNS:
                m = pat.search(content)
                if m:
                    errors.append(f"Banned pattern ({label}) in {rel}: matched '{m.group(0)[:24]}'")

    # 3. Verify all public demo rooms carry CC0 1.0 provenance and <= 4 MB GLB
    demos_dir = root / "apps" / "studio" / "public" / "demos"
    if demos_dir.is_dir():
        demo_subs = [d for d in sorted(demos_dir.iterdir()) if d.is_dir()]
        if not demo_subs:
            errors.append("No demo rooms found under apps/studio/public/demos/")
        for sub in demo_subs:
            lic = sub / "LICENSE_SOURCE.txt"
            if not lic.is_file():
                errors.append(f"Missing LICENSE_SOURCE.txt in {sub.relative_to(root)}")
            else:
                txt = lic.read_text(encoding="utf-8", errors="ignore")
                if "CC0 1.0" not in txt:
                    errors.append(f"LICENSE_SOURCE.txt does not declare CC0 1.0: {lic.relative_to(root)}")
            glb = sub / "room.glb"
            if not glb.is_file():
                errors.append(f"Missing room.glb in {sub.relative_to(root)}")
            elif glb.stat().st_size > MAX_DEMO_GLB_BYTES:
                mb = glb.stat().st_size / (1024 * 1024)
                errors.append(f"Demo GLB exceeds 4.0 MB budget ({mb:.2f} MB): {glb.relative_to(root)}")
    else:
        errors.append("Missing apps/studio/public/demos directory")

    # 4. Verify dual license files exist
    if not (root / "LICENSE").is_file():
        errors.append("Missing root MIT LICENSE file")
    if not (root / "engine" / "blender_worker" / "LICENSE").is_file():
        errors.append("Missing engine/blender_worker/LICENSE (GPL-3.0) file")

    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit repository for OSS hygiene & license isolation.")
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--public-tree", action="store_true", help="Enforce strict public-export directory checks.")
    args = ap.parse_args()

    errs = audit(args.root, public_tree=args.public_tree)
    if errs:
        print(f"OSS_HYGIENE_FAIL ({len(errs)} issues):")
        for e in errs:
            print(f"  - {e}")
        return 1
    print(f"OSS_HYGIENE_CLEAN (root={args.root.resolve()}, public_tree={args.public_tree})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
