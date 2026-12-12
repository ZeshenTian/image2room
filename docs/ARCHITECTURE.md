# image2room Architecture

## System Overview

`image2room` converts one indoor photograph (or 3–8 multi-view photographs) into a lightweight (`< 4 MB`), physically grounded, editable Three.js WebGL room with dual baked Cycles lightmaps (`Day` & `Evening`).

```mermaid
flowchart LR
  P["Input Photo(s)<br/>1 view (lite) or 3-8 views (metric)"] --> T["Triage & VLM Extraction<br/>engine/pipeline/vlm/"]
  T --> G["Geometry & Physics Solver<br/>lite_perspective / occupancy_shell<br/>+ layout_solver.py"]
  G --> S["scene_spec.v1.json<br/>Pydantic + JSON Schema"]
  S --> A["Optional 3D Hero Providers<br/>Meshy / Tripo / Custom HTTP<br/>(graceful fast fallback)"]
  A --> B["Isolated Blender Worker (GPL-3.0)<br/>Subprocess ONLY · zero bpy in MIT code<br/>build_shell + assemble_and_light + bake_lightmaps"]
  B --> O["GLB Compression & QA<br/>engine/node_tools/<br/>Meshopt + WebP + Gate 1-5"]
  O --> W["Web Studio & Static Demo<br/>apps/studio/ (Three.js + BVH + TransformControls)"]
  W --> E["Natural Language & Visual Edits<br/>ScenePatchOp[] -> Undo/Redo -> Rebake"]
  E --> S
```

## Strict MIT / GPL-3.0 Process Boundary

- **MIT License (`LICENSE`)**: `packages/schema/`, `engine/pipeline/`, `engine/node_tools/`, `apps/studio/`, `scripts/`, `tests/`.
- **GPL-3.0-or-later (`engine/blender_worker/LICENSE`)**: Blender worker scripts that import `bpy` / `bmesh`.
- **Enforcement**: `tests/test_pipeline.py::test_licenses` and `scripts/audit_oss_hygiene.py` AST-scan every Python file outside `engine/blender_worker/` to guarantee zero `import bpy` / `from bpy` statements. All interaction occurs strictly via `subprocess` + JSON/file paths.

## Dual-Mode Web Studio (`apps/studio/`)

1. **Static Demo Mode (GitHub Pages)**: Zero backend required. Skips `/api/health` on public hosts (`0` console errors), loads `apps/studio/public/demos/rooms.json` and pre-baked `< 4 MB` GLB + dual WebP lightmaps, supports 60 FPS walkthrough, Day↔Evening lightmap blending, Before/After photo comparison, TransformControls editing, deterministic AI Edit presets, Undo/Redo, and GLB/JSON export.
2. **Local Studio Mode (`image2room studio`)**: FastAPI + Uvicorn + SSE server (`127.0.0.1:8787`) enabling photo uploads, live SSE build progress, VLM natural-language editing (`/api/rooms/{id}/nl-edit`), single-object Meshy/Tripo refinement (`/api/rooms/{id}/refine`), and Blender lightmap re-baking (`/api/rooms/{id}/rebake`).
