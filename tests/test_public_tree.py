"""Synthetic public-tree fixtures contain no credentials or personal files."""
from pathlib import Path

import pytest

from scripts.audit_oss_hygiene import audit


@pytest.mark.parametrize("module", ["bpy", "bmesh"])
@pytest.mark.parametrize("form", ["import {0} as plugin", "from {0} import types",
                                   "import os, {0}.ops", "from {0}.types import Example"])
def test_blender_imports_stay_in_worker(tmp_path, module, form):
    worker = tmp_path / "engine/blender_worker"
    worker.mkdir(parents=True)
    code = form.format(module)
    (worker / "allowed.py").write_text(code)
    (tmp_path / "outside.py").write_text(code)
    errors = audit(tmp_path)
    assert any("outside.py" in e and module in e for e in errors)
    assert not any("allowed.py" in e for e in errors)


def test_audit_never_echoes_secret_or_syntax_source(tmp_path):
    fake = "s" + "k-" + "Q" * 30
    (tmp_path / "config.txt").write_text(fake)
    (tmp_path / "bad.py").write_text(f"if {fake}")
    errors = "\n".join(audit(tmp_path))
    assert "secret_openai_key" in errors and "config.txt" in errors
    assert "bad.py" in errors
    assert fake[:12] not in errors and str(tmp_path) not in errors


@pytest.mark.parametrize("filename", [".env", "sub/.env.local", "sub/.aws/credentials",
                                      "sub/.handoff/note.md", "artifacts/a.txt", "docs/research/a.md",
                                      "sub/__pycache__/user.pyc", "sub/.git/info", "build.egg-info/data"])
def test_public_tree_denies_private_paths(tmp_path, filename):
    target = tmp_path / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("synthetic input")
    (tmp_path / ".env.example").write_text("EXAMPLE_API_KEY=\nANOTHER_LONG_API_KEY=\n")
    errors = audit(tmp_path, public_tree=True)
    assert any(filename in e or
               ("/" in filename and str(Path(filename).parent) in e) for e in errors)
    assert not any(".env.example" in e for e in errors)


def test_public_tree_scans_large_and_binary_files_without_following_links(tmp_path):
    fake = "m" + "sy_" + "T" * 24
    (tmp_path / "big.js").write_text(" " * (2 * 1024 * 1024 + 12) + fake)
    (tmp_path / "room.glb").write_bytes(b"glTF\x00" + fake.encode())
    (tmp_path / "link.py").symlink_to("room.glb")
    errors = "\n".join(audit(tmp_path, public_tree=True))
    assert "room.glb" in errors and "big.js" in errors
    assert "link.py" in errors and "symlink" in errors.lower()
    assert fake[:12] not in errors


def test_all_worker_scripts_have_spdx():
    scripts = list(Path("engine/blender_worker").glob("*.py"))
    assert scripts
    for path in scripts:
        assert path.read_text().startswith("# SPDX-License-Identifier: GPL-3.0-or-later"), path
