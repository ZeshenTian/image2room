#!/usr/bin/env python3
"""Open-source repository hygiene, license isolation, and public-tree compliance gate."""
from __future__ import annotations

import argparse
import ast
import os
import re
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

PRIVATE_DIRS = {".handoff", "artifacts", ".aws", ".ssh", ".codex", ".agents", "node_modules", ".venv", ".venv-metric", "dist"}
BLENDER_MODULES = {"bpy", "bmesh"}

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
    ("secret_github_token", re.compile(r"\b(?:gh[pousr]_|github[_]pat_)[a-zA-Z0-9_]{20,}")),
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE" + r" KEY-----")),
    ("private_path", re.compile(r"(?:/ho" + r"me/[^/\s]+/|[A-Za-z]:\\+Us" + r"ers\\+)", re.I)),
    ("signed_url", re.compile(r"[?&](?:X-Amz-Signature|access_token|api_key)=[a-zA-Z0-9_.-]{10,}", re.I)),
    ("credential_assignment", re.compile(
        r"""(?im)^[ \t]*(?:export[ \t]+)?[A-Z0-9_]*(?:API_KEY|ACCESS_TOKEN|SECRET_KEY)[ \t]*=[ \t]*["']?[a-z0-9_./+-]{16,}"""
    )),
]

MAX_DEMO_GLB_BYTES = 4 * 1024 * 1024


def audit(root: Path, *, public_tree: bool = False) -> list[str]:
    errors: list[str] = []
    root = root.resolve()

    # Inspect file names before skipping development directories or reading links.
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda _: errors.append("Unreadable directory")):
        directory = Path(dirpath)
        for name in list(dirnames):
            path = directory / name
            rel = path.relative_to(root)
            if path.is_symlink():
                if public_tree:
                    errors.append(f"Forbidden symlink: {rel}")
            elif (name in PRIVATE_DIRS or rel.as_posix() == "docs/research"
                  or name in {"__pycache__", ".pytest_cache"} or name.endswith(".egg-info")
                  or (name == ".git" and directory != root)):
                if public_tree:
                    errors.append(f"Forbidden private directory present in public tree: {rel}")
            elif name not in SKIP_DIRS:
                continue
            dirnames.remove(name)
        for name in filenames:
            path = directory / name
            rel = path.relative_to(root)
            if path.is_symlink():
                if public_tree:
                    errors.append(f"Forbidden symlink: {rel}")
                continue
            if name == ".git":
                continue
            if name != ".env.example" and (name == ".env" or name.startswith(".env.")
                                            or name in {".npmrc", ".netrc", "credentials"}
                                            or path.suffix in {".pem", ".p12", ".key"}):
                if public_tree:
                    errors.append(f"Forbidden local configuration: {rel}")
                continue
            try:
                raw = path.read_bytes()
            except OSError:
                errors.append(f"Unreadable file: {rel}")
                continue
            # Include embedded GLB metadata and minified bundles. Never echo a match.
            if b"\x00" in raw:
                raw = b"\n".join(re.findall(rb"[ -~\t]{7,}", raw))
            content = raw.decode("utf-8", errors="replace")
            for label, pattern in BANNED_PATTERNS:
                if pattern.search(content):
                    errors.append(f"Banned pattern ({label}) in {rel}")

            if path.suffix != ".py" or rel.parts[:2] == ("engine", "blender_worker"):
                continue
            try:
                tree = ast.parse(raw)
            except (SyntaxError, ValueError):
                errors.append(f"Python syntax error in {rel}")
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    modules = [node.module]
                else:
                    continue
                for module in modules:
                    top = module.partition(".")[0]
                    if top in BLENDER_MODULES:
                        errors.append(f"GPL isolation violation ({top}) outside blender_worker: {rel}")

    # Source notices are required metadata, not proof of redistribution rights.
    demos_dir = root / "apps" / "studio" / "public" / "demos"
    if demos_dir.is_dir() and not any(p.is_symlink() for p in (demos_dir, *demos_dir.parents)):
        demo_subs = [d for d in sorted(demos_dir.iterdir()) if not d.is_symlink() and d.is_dir()]
        if not demo_subs:
            errors.append("No demo rooms found under apps/studio/public/demos/")
        for sub in demo_subs:
            lic = sub / "LICENSE_SOURCE.txt"
            if lic.is_symlink() or not lic.is_file():
                errors.append(f"Missing LICENSE_SOURCE.txt in {sub.relative_to(root)}")
            else:
                txt = lic.read_text(encoding="utf-8", errors="ignore")
                if "CC0 1.0" not in txt:
                    errors.append(f"LICENSE_SOURCE.txt does not declare CC0 1.0: {lic.relative_to(root)}")
            glb = sub / "room.glb"
            if glb.is_symlink() or not glb.is_file():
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
    print(f"OSS_HYGIENE_CLEAN (public_tree={args.public_tree}, rights review separate)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
