# Image2Room

Turn an indoor photo into a walkable 3D room. Move furniture in a browser and take the edits with you as scene JSON and a GLB.

| What you want to do | Where to start | What you need |
| --- | --- | --- |
| Walk through a finished room | [Open the Web Studio preview](https://zeshentian.github.io/image2room/) | A WebGL 2 browser. This loads prebuilt rooms. |
| Build a room on your computer | [Rebuild First Room](#rebuild-first-room) | No account or API key. The example supplies one photo and **manual furniture annotations** in place of live recognition. |
| Start with your own photo | [Use your own photo](#use-your-own-photo) | An online vision provider and a key. The provider receives your image and may charge you, even in fast mode. |

## Rebuild First Room

Start at the root of a fresh checkout containing [the example](examples/first-room/README.md).
Use Python 3.11 with `venv`, Node.js 22 with npm and [Blender 4.2 LTS](https://www.blender.org/download/lts/4-2/).
The commands use Bash and a Unix-style virtual environment. Put `blender` on PATH or set
`BLENDER_BIN` to the executable. The standard macOS app location is detected automatically.
Installation downloads dependencies. The example then runs locally with CPU baking.
You can leave all provider variables unset and skip creating `.env`.

```bash
bash scripts/install.sh
npm run studio:build
.venv/bin/image2room build apps/studio/public/demos/cozy-bedroom/before.jpg \
  --reuse-proposals examples/first-room/proposals.json \
  --geometry lite --quality fast --out artifacts/studio-rooms/first-room
.venv/bin/image2room studio --host 127.0.0.1 --port 8787 --workspace artifacts/studio-rooms
```

Keep the terminal running and open [Local Studio](http://127.0.0.1:8787/).
The build checks the [photo](apps/studio/public/demos/cozy-bedroom/before.jpg) against the
[annotations](examples/first-room/proposals.json), estimates the room, solves nine furniture placements,
builds procedural meshes, bakes day and evening lighting in Blender and compresses the GLB with Meshopt.
Expect an approximate layout. The example uses no furniture from the prebuilt demos.

In `artifacts/studio-rooms/first-room/` look for `scene_spec.json`, `room.glb`, `camera.json`,
`lightmap_day.webp` and `lightmap_evening.webp`. Check `gate_pass` in both `gate1.json` and
`gate2.json`. Preserve this directory. To try a different annotation, build into a fresh location.

## Move a chair and take it with you

1. Open the room selector at the top left and choose **First Room** with the **Local** label.
   If only the demos appear, check the [local room list](http://127.0.0.1:8787/api/rooms).
   It should contain `first-room` with `source` set to `local`. The local build keeps your input photo outside the viewer.
2. Walk with **W A S D**, drag to look around and toggle **Day / Evening**. Look down a little to see the chair.
3. Select **Edit**, choose `reading_chair` in **Furniture**, set **X (m)** to `-0.75` and press Enter.
   Try **Undo** and **Redo**. Leave the chair at `-0.75` to keep the walkway open.
4. Select **Export Spec** and **Export GLB**. The downloads are `first-room_scene_spec.json`
   and `first-room_edited.glb`. Export before reloading or switching rooms. Browser edits are in memory.

To check the downloaded JSON from the repository root, use the following if your browser saves to `~/Downloads`.

```bash
.venv/bin/python - <<'PY'
from pathlib import Path
from packages.schema.models import Scene
room = Scene.model_validate_json((Path.home() / "Downloads/first-room_scene_spec.json").read_bytes())
chair = next(item for item in room.furniture if item.id == "reading_chair")
print(chair.position_world_m, chair.yaw_deg)
assert abs(chair.position_world_m[0] + 0.75) < 0.01
PY
```

The JSON is a [v1 scene](packages/schema/scene_spec.v1.schema.json) in meters, with Z up.
Use a local glTF viewer that supports WebP and quantized meshes to reopen the GLB.
The `reading_chair` node uses Three.js coordinates `(X, Z, −Y)` and has the same X.
The GLB contains geometry and materials. The Studio lighting switch uses separate lightmaps.
Studio has no JSON import button. To update the shadows and open the saved edit in Studio,
run this in a second terminal at the repository root. First Room uses procedural furniture,
so the downloaded JSON is enough. Use a fresh folder to preserve the original.

```bash
mkdir artifacts/studio-rooms/moved-chair &&
  cp "$HOME/Downloads/first-room_scene_spec.json" artifacts/studio-rooms/moved-chair/scene_spec.json &&
  .venv/bin/image2room rebake artifacts/studio-rooms/moved-chair
```

After the bake finishes, reload Studio, select **Moved Chair** under **Local** and check the chair's X.
Use another folder name throughout if `moved-chair` already exists.
The [runbook](RUNBOOK.md) includes an automated browser download and independent Three.js readback check.

## Use your own photo

Only use images you have permission to send. For live recognition choose `IMAGE2ROOM_VLM`
(`gemini` by default, `openai` or `openrouter`) and supply the corresponding `GEMINI_API_KEY`,
`OPENAI_API_KEY` or `OPENROUTER_API_KEY` in the process environment. [Variable names](.env.example)
are a reference. The CLI does not load `.env` automatically.

For a single authorized image saved as `room.jpg`, the following **calls the configured vision service**.

```bash
.venv/bin/image2room build room.jpg --geometry lite --quality fast --out artifacts/studio-rooms/my-room
```

`fast` skips external 3D furniture generation. Only matching `--reuse-proposals` skips photo recognition.
Online language edits and review can also incur charges. Detailed furniture and refinement may send
image crops to Meshy, Tripo or a configured provider and consume credits. These optional workflows
are outside the keyless example. See [architecture](docs/ARCHITECTURE.md) for the boundaries.

## Get help or contribute

- [Troubleshoot a build](RUNBOOK.md) or [report a reproducible bug](https://github.com/ZeshenTian/image2room/issues/new?template=bug_report.md).
  Start with the [offline template](.github/ISSUE_TEMPLATE/bug_report.md). Omit private photos, secrets and full logs.
- [Make a first contribution](CONTRIBUTING.md) or [suggest a feature](.github/ISSUE_TEMPLATE/feature_request.md).
  Follow [private reporting instructions](SECURITY.md) for security issues.
- [Quality checks](docs/ACCEPTANCE.md) distinguish local build checks, hardware tests and showcase review.
  [Scope](docs/PRD.md) and [status](docs/PROGRESS.md) describe current limits.

Project code uses the [MIT license](LICENSE) with [GPL-3.0-or-later Blender workers](engine/blender_worker/LICENSE).
See [third-party notices](apps/studio/public/THIRD_PARTY_NOTICES.txt) and the [asset inventory](docs/ASSETS.md)
before reuse. This version replaces earlier demo models and lighting with procedural builds.
The online preview may still show an earlier release.
