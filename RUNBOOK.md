# image2room Developer & QA Runbook

## 1. Quick Local Setup

```bash
bash scripts/install.sh
cp .env.example .env
```

Requirements:
- Python 3.11+
- Node.js 22+
- Blender 4.2 LTS or 5.x (CPU Cycles + OpenImageDenoise; keep `BLENDER_STUDIO_GPU=0` on Apple Silicon)

## 2. Common Commands

### Build a Room from Photos (CLI)
```bash
# Single photo, free procedural fast mode
.venv/bin/image2room build path/to/room.jpg --out artifacts/my-room --geometry lite --quality fast

# Single photo with Meshy / Tripo 3D hero furniture (bounded credit cap)
.venv/bin/image2room build path/to/room.jpg --out artifacts/my-room --geometry lite --quality hero --provider meshy --max-credits 90

# Multi-view (3-8 photos) with metric shell reconstruction
.venv/bin/image2room build view_01.jpg view_02.jpg view_03.jpg view_04.jpg --out artifacts/my-suite --geometry metric --quality hero --provider meshy --max-credits 120
```

### Edit, Refine & Re-bake
```bash
# Natural-language edit (schema-validated ScenePatchOp[])
.venv/bin/image2room edit artifacts/my-room --prompt "Paint walls warm sage green and rotate the armchair toward the sofa" --rebake

# Refine a single hero object via Meshy or Tripo
.venv/bin/image2room refine artifacts/my-room --item sofa_blue --provider meshy --images path/to/room.jpg --max-credits 40

# Re-bake Day & Evening lightmaps after editing scene_spec.json
.venv/bin/image2room rebake artifacts/my-room --bake-samples 48

# Run Gate 1, Gate 2, and Gate 5 verification on any room directory
.venv/bin/image2room verify artifacts/my-room
```

### Launch Local Web Studio
```bash
npm run studio:build
.venv/bin/image2room studio --host 127.0.0.1 --port 8787
```

## 3. Full Verification Command (CI + Real-GPU E2E + Public Export Dry-Run)

```bash
npm run verify:all > artifacts/last.log 2>&1; \
echo "EXIT=$?"; \
grep -E "(PASS|FAIL|passed|failed|Score|Overall|MB|FPS|ERROR|CLEAN)" artifacts/last.log | tail -n 40
```

## 4. Clean Orphan Public Release

```bash
# Dry-run: export tracked HEAD, run strict OSS hygiene audit, build single-commit orphan repo
bash scripts/prepare_public_release.sh --dry-run

# Publish to GitHub (only after 100% PASS on verify:all)
bash scripts/prepare_public_release.sh --publish
```
