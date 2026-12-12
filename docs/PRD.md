# Product Requirements Document — image2room v1.0

## Goal

Enable developers, designers, and 3D enthusiasts to turn 1 indoor photo (or 3–8 multi-view photos) into an interactive, editable, `< 4 MB` 60 FPS WebGL 3D room in minutes—without heavy multi-hundred-megabyte splat captures or locked-down closed meshes.

## Core Capabilities (v1.0)

1. **Photo-to-Editable-Scene Pipeline**: Extracts room shell geometry, openings, materials, and furniture into a versioned JSON contract (`packages/schema/scene_spec.v1.schema.json`).
2. **Dual Baked Lighting**: Generates both `lightmap_day.webp` and `lightmap_evening.webp` via an isolated Blender Cycles worker so WebGL playback needs zero expensive real-time shadow maps.
3. **Optional AI 3D Hero Furniture**: Supports Meshy v2, Tripo v2, and custom HTTP endpoints with strict credit caps, content-hash caching, and automatic fallback to free procedural geometry when API keys are absent or credits reach zero.
4. **Dual-Mode Three.js Web Studio**:
   - **Static Demo Mode**: Runs on GitHub Pages with 3 curated CC0 1.0 rooms, WASD + touch walkthrough, Day↔Evening lightmap blending, Before/After photo comparison, TransformControls editing, deterministic AI Edit presets, Undo/Redo, and GLB/JSON export.
   - **Local Studio Mode**: Connects to `image2room studio` (FastAPI + SSE) for photo uploads, VLM natural-language edits, single-object 3D refinement, and full Blender re-baking.
