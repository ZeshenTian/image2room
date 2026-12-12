# Contributing to image2room

Thanks for your interest in contributing to **image2room**!

## License Boundary (Important)

This repository maintains a strict process-level license boundary:

- **MIT License** (`LICENSE`): Everything in `packages/`, `engine/pipeline/`, `engine/node_tools/`, `apps/studio/`, `scripts/`, `docs/`, and `tests/`.
- **GPL-3.0-or-later** (`engine/blender_worker/LICENSE`): Only Blender worker scripts inside `engine/blender_worker/`.

**Rule**: Never import `bpy` or `bmesh` outside `engine/blender_worker/`. All communication between the MIT pipeline and the GPL Blender worker happens exclusively via `subprocess` + JSON/file paths. This invariant is enforced automatically in CI (`tests/test_pipeline.py` and `scripts/audit_oss_hygiene.py`).

## Local Setup

```bash
bash scripts/install.sh
```

## Running Checks Before Opening a PR

```bash
.venv/bin/pytest -q
.venv/bin/python scripts/audit_oss_hygiene.py
npm --prefix apps/studio run build
```

## Public Demo Assets Policy

Any sample room added under `apps/studio/public/demos/` must:

1. Use verified **CC0 1.0** source photographs with an accompanying `LICENSE_SOURCE.txt` (source URL, author, CC0 1.0 link, SHA256).
2. Stay within the `< 4.0 MB` GLB bundle and `<= 64 MB` decoded VRAM budgets.
3. Pass Gate 1 (BVH physics & walkability), Gate 2 (glTF-Validator + UV0/UV1), and Gate 5 (60 FPS WebGL).
