# Development Progress — image2room v1.0

- **Phase 1 (Complete)**: Stabilized dual-lightmap pipeline, fixed procedural UV0 collapse guard (`0%` collapsed UVs), upgraded window scenery & parquet sheen, verified `modern-living` through Gate 1–5 (`7.58/10`, `1.95 MB` GLB, `60 FPS`).
- **Phase 2 (Complete)**: Added Tripo v2 `check_balance()` & `balance == 0` graceful fallback tests, built and verified `cozy-bedroom` (`7.50/10`, `0.81 MB` GLB) and 4-view `hotel-suite` (`7.83/10`, `1.21 MB` GLB) with CC0 1.0 provenance, packaged all 3 demos into `apps/studio/public/demos/`.
- **Phase 3 (Complete)**: Built `engine/pipeline/vlm/nl_editor.py`, `engine/pipeline/studio_server.py` (FastAPI + SSE), CLI `edit|studio|verify`, and Three.js `apps/studio/` with real Apple M4 Metal Playwright E2E passing both Static Demo Mode and Local Studio Mode (`0` console errors, 4/4 drawers immediate WASD return).
- **Phase 4 (Complete)**: Added root `package.json`, `.env.example`, `Dockerfile`, `scripts/install.sh`, `scripts/audit_oss_hygiene.py`, `scripts/prepare_public_release.sh`, GitHub Actions CI + Pages workflows, community templates, and v1.0 documentation.
- **Phase 5–6 (Next)**: Record 3 Hero GIFs + OG preview, publish English `README.md` + launch kit, run final `verify:all`, publish clean orphan public repo `ZeshenTian/image2room` with Release `v1.0.0` and live GitHub Pages verification.
