# image2room

**Turn 1 indoor photo (or 3–8 multi-view photos) into a lightweight (`< 4 MB`), editable, 60 FPS WebGL 3D room with dual baked lightmaps.**

[![Live Web Studio Demo](https://img.shields.io/badge/Live%20Demo-GitHub%20Pages-2563eb?style=for-the-badge)](https://zeshentian.github.io/image2room/)
[![License: MIT + GPL-3.0 Worker](https://img.shields.io/badge/License-MIT%20%2B%20GPL--3.0%20Worker-181818?style=for-the-badge)](#license--process-isolation)
[![CI](https://github.com/ZeshenTian/image2room/actions/workflows/ci.yml/badge.svg)](https://github.com/ZeshenTian/image2room/actions/workflows/ci.yml)

<p align="center">
  <img src="docs/media/hero-photo-to-room.gif" alt="Photo to walkable 60 FPS WebGL 3D rooms" width="100%" />
</p>

**[Try the Live Browser Studio (Zero Install, 3 CC0 Rooms) →](https://zeshentian.github.io/image2room/)**

---

## Why `image2room`?

Most photo-to-3D pipelines output either 200 MB uneditable point/splat captures or single floating objects without a walkable room. `image2room` reconstructs a structured, editable `scene_spec.v1.json` contract, solves floor/wall physics, bakes **Day & Evening Cycles lightmaps** via an isolated Blender worker, and exports a clean `< 4 MB` Meshopt-compressed `.glb` that runs at 60 FPS in Three.js.

| Capability | **image2room** | 3D Gaussian Splatting | Generative World Models | Pure Image-to-3D |
|---|---|---|---|---|
| **Typical Web Bundle Size** | **0.8 – 2.2 MB** (`GLB + WebP`) | 50 – 500 MB | Video stream / heavy mesh | 5 – 30 MB per object |
| **Individual Furniture Editing** | **Move / Rotate / Scale / Recolor / Delete / Undo** | Locked splat cloud | Re-generate entire scene | Single object only |
| **Natural-Language Room Edits** | **Schema-validated `ScenePatchOp[]`** | Not supported | Prompt-only re-roll | Not supported |
| **Day ↔ Evening Lighting** | **Dual baked UV1 lightmaps (instant blend)** | Baked into capture time | Re-render required | Static texture |
| **Zero-Collision Walkability** | **BVH Gate 1 + Three.js BVH walk bounds** | Camera rails / clipping | Variable | No room shell |
| **Export Standard** | **Clean `.glb` + `scene_spec.v1.json`** | `.ply` / `.splat` | Proprietary | Object `.glb` |

---

## Interactive Web Studio & Natural-Language Editing

Walk around with `WASD` or touch joystick, switch between **Day** and **Evening** baked lighting in real time, drag/recolor furniture with `TransformControls`, apply natural-language edits with full `Undo / Redo`, drag-and-drop custom `.glb` models, and export `.glb` or `scene_spec.json`.

<p align="center">
  <img src="docs/media/hero-edit-and-rebake.gif" alt="Interactive editing, natural-language room edits, and Day-Evening lighting" width="100%" />
</p>

## Optional 3D Hero Furniture Refinement

`image2room` works **100% free** in `--quality fast` procedural mode. When you want higher-fidelity hero furniture (sofas, armchairs, beds, plants), enable `--quality hero` with **Meshy**, **Tripo**, or a **Custom HTTP** provider—complete with studio-reference cleanup, strict credit caps (`--max-credits`), content-hash caching, and automatic fallback to `fast` if a key is missing or credits hit zero.

<p align="center">
  <img src="docs/media/hero-meshy-refine.gif" alt="Photo crop to studio reference to Meshy 3D asset baked in room" width="100%" />
</p>

---

## Verified Showcase Rooms (CC0 1.0)

Every demo bundled in `apps/studio/public/demos/` uses verified **CC0 1.0** photographs (see each room's `LICENSE_SOURCE.txt`) and passes all 5 automated gates (`Gate 1` BVH physics, `Gate 2` static GLB/VRAM/UVs, `Gate 3` visual sanity, `Gate 4` 3-view blind review `>= 7.5/10`, `Gate 5` real-GPU WebGL QA):

| Demo Room | Input | Gate 1 Physics | GLB / Total Bundle | Decoded VRAM | Gate 4 (3-View Blind) | Gate 5 WebGL |
|---|---|---|---|---|---|---|
| **[Modern Living](https://zeshentian.github.io/image2room/)** | 1 photo (`lite`) | PASS (`0` clip, `6.65 m²`) | **1.95 MB** / 2.14 MB | 43 MB | **7.58 / 10** | **60.0 FPS** (`31 DC`) |
| **[Cozy Bedroom](https://zeshentian.github.io/image2room/)** | 1 photo (`lite`) | PASS (`0` clip) | **0.81 MB** / 0.89 MB | 38 MB | **7.50 / 10** | **60.0 FPS** (`28 DC`) |
| **[Hotel Suite](https://zeshentian.github.io/image2room/)** | 4 photos (`metric`) | PASS (`0` clip, `12.20 m²`) | **1.21 MB** / 1.37 MB | 39 MB | **7.83 / 10** | **60.0 FPS** (`33 DC`) |

> **Honest Testing & Provider Disclosure**
> - **WebGL Hardware Boundary**: Gate 5 & Studio E2E frame rates (`58–60 FPS`, `isSoftware=false`) were measured on Apple M4 headless Metal Chromium (desktop `1280×800` and mobile viewport simulation). Automated real-device iPhone Safari and Android WeChat WebView runs are not yet included in CI.
> - **3D Provider Disclosure**: Showcase hero furniture meshes were generated via the **Meshy v2** adapter. The **Tripo v2** adapter (`engine/pipeline/providers/tripo.py`) is verified by full `upload → submit → poll` contract tests and `balance == 0` automatic fallback tests (`tests/test_providers.py`).

---

## 3-Minute Quickstart

### Prerequisites
- **Python 3.11+**, **Node.js 22+**, and **Blender 4.2 LTS – 5.x** (CPU Cycles + OpenImageDenoise; keep `BLENDER_STUDIO_GPU=0` on Apple Silicon).

### 1. Install
```bash
git clone https://github.com/ZeshenTian/image2room.git
cd image2room
bash scripts/install.sh
cp .env.example .env
# Add GEMINI_API_KEY (or OPENAI_API_KEY / OPENROUTER_API_KEY) to .env
```

### 2. Build Your First Room
```bash
# Single photo, free procedural fast mode
.venv/bin/image2room build path/to/room.jpg --out artifacts/my-room --geometry lite --quality fast

# Optional: refine hero furniture with Meshy or Tripo (strict credit budget guard)
.venv/bin/image2room build path/to/room.jpg --out artifacts/my-room --geometry lite --quality hero --provider meshy --max-credits 90
```

### 3. Edit with Natural Language or Launch Local Web Studio
```bash
# Natural-language edit + lightmap re-bake
.venv/bin/image2room edit artifacts/my-room --prompt "Paint the walls sage green and rotate the armchair toward the sofa" --rebake

# Launch full Local Studio (photo upload, SSE progress, visual editing, 3D refine & rebake)
npm run studio:build
.venv/bin/image2room studio --host 127.0.0.1 --port 8787
```

---

## Architecture

```mermaid
flowchart LR
  Photo["1 Photo (lite) or 3-8 Photos (metric)"] --> VLM["VLM Semantic Extraction<br/>engine/pipeline/vlm/"]
  VLM --> Solver["Geometry & Physics Solver<br/>layout_solver.py"]
  Solver --> Spec["scene_spec.v1.json<br/>Pydantic + JSON Schema"]
  Spec --> Hero["3D Asset Routing<br/>Meshy / Tripo / Custom / Fast"]
  Hero --> Blender["Blender Worker (GPL-3.0)<br/>Subprocess ONLY · zero bpy in MIT"]
  Blender --> Opt["Meshopt + WebP + Gate 1-5<br/>engine/node_tools/"]
  Opt --> Studio["Three.js Web Studio<br/>apps/studio/ (Static & Local)"]
  Studio -->|"ScenePatchOp[]"| Spec
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md), and [RUNBOOK.md](RUNBOOK.md) for deep dives.

---

## Provider Plugin Ecosystem

- **Vision LLMs (`IMAGE2ROOM_VLM`)**: `gemini`, `openai`, `openrouter` (configured via environment variables).
- **3D Hero Assets (`--provider`)**:
  - `meshy`: Meshy OpenAPI v2 (`MESHY_API_KEY`)
  - `tripo`: Tripo OpenAPI v2 (`TRIPO_API_KEY`)
  - `custom`: Bring your own HTTP 3D service (`IMAGE2ROOM_ASSET_ENDPOINT`)

---

## License & Process Isolation

- **MIT License** ([LICENSE](LICENSE)): `packages/schema/`, `engine/pipeline/`, `engine/node_tools/`, `apps/studio/`, `scripts/`, `docs/`, `tests/`.
- **GPL-3.0-or-later** ([engine/blender_worker/LICENSE](engine/blender_worker/LICENSE)): `engine/blender_worker/` Blender automation scripts.
- **Process Boundary**: Zero `import bpy` exists outside `engine/blender_worker/`. All Blender calls execute in isolated subprocesses over JSON and file paths—verified automatically on every commit by `tests/test_pipeline.py` and `scripts/audit_oss_hygiene.py`.
