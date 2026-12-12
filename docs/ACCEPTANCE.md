# Quality Gates & Acceptance Criteria (v1.0)

Every room built for public release must pass all five automated quality gates:

| Gate | Tool | Hard Pass Criteria |
|---|---|---|
| **Gate 1 — BVH Physics & Walkability** | `engine/blender_worker/gate1_bvh.py` | `0` interpenetrations, `0` floating objects, walkable 0.50 m capsule area `>= 1.5 m²`, `0` cutoff zones |
| **Gate 2 — Static GLB & VRAM Budget** | `engine/node_tools/gate2_glb_static.mjs` | `room.glb + lightmap_day.webp <= 4.0 MB`, decoded texture VRAM `<= 64 MB`, `0` glTF-Validator errors, `0` collapsed UV0/UV1 triangles, 100% primitives carry UV1 |
| **Gate 3 — Visual Edge & Structural Sanity** | `engine/pipeline/qa/gate3_visual.py` | Camera-matched Canny structural alignment and SSIM/pixel integrity checks |
| **Gate 4 — Independent 3-View VLM Blind Review** | `engine/pipeline/qa/gate4_vlm_review.py` | Evaluated across primary camera, top-down cutaway, and reverse views: `overall_score >= 7.5/10` and every dimension `>= 5.0/10` |
| **Gate 5 — Real-GPU WebGL Walkthrough** | `engine/node_tools/gate5_webgl_qa.mjs` & `apps/studio/e2e/studio.spec.mjs` | Real hardware GPU (`isSoftware=false`), desktop & mobile-sim `avgFps >= 55`, draw calls `<= 150`, `0` WebGL/console/page errors, immediate WASD movement after closing any HUD drawer |

## Verified v1.0 Public Showcase Results

> **Testing Boundary**: WebGL FPS measurements were recorded on Apple M4 headless Metal Chromium (desktop 1280×800 and mobile viewport simulation). Real-device iPhone Safari and Android WeChat WebView automated runs are not included in CI.

| Demo Room | Views | License | Gate 1 | GLB / Bundle | VRAM | Gate 4 (3-View) | Gate 5 (Apple M4 Metal) |
|---|---|---|---|---|---|---|---|
| `modern-living` | 1 | CC0 1.0 | PASS (`6.65 m²`) | `1.95 MB` / `2.14 MB` | `43 MB` | **7.58 / 10** (PASS) | **60.0 FPS** (`31 DC`) |
| `cozy-bedroom` | 1 | CC0 1.0 | PASS | `0.81 MB` / `0.89 MB` | `38 MB` | **7.50 / 10** (PASS) | **60.0 FPS** (`28 DC`) |
| `hotel-suite` | 4 | CC0 1.0 | PASS (`12.20 m²`) | `1.21 MB` / `1.37 MB` | `39 MB` | **7.83 / 10** (PASS) | **60.0 FPS** (`33 DC`) |
