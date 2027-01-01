# First Room

Follow the [setup and build steps](../../README.md#rebuild-first-room) from the repository root.
[The bedroom photograph](../../apps/studio/public/demos/cozy-bedroom/before.jpg) and
[manual annotations](proposals.json) are the only scene inputs. No saved scene, model response,
furniture mesh or baked texture is supplied to the builder.

## How the annotations work

The boxes, anchor points, colors and dimensions were estimated by inspecting the photo.
This is a small interpretation of the room, not a measured floor plan. Some feet are occluded.
The room is estimated at 4.4 m wide, 4.9 m deep and 2.8 m high.

- Image coordinates start at the top left. Both axes run from 0 to 1, with u increasing
  rightward and v downward. Each box is [left, top, right, bottom]. The anchor is on the
  object. The optional ground point estimates contact with the floor.
- Local dimensions are width, depth and height in meters. The solver places wall-mounted
  objects and supported pieces such as the pillows relative to the room or their parent.
- In the editor try moving the small table (`tea_table`) or the chair (`reading_chair`).
  In a copy of the annotations, change the chair's first ground coordinate from 0.40 to
  0.34. Build with that copy into another empty directory and compare its solved X position.
- Scene coordinates are Blender (X, Y, Z), with Z up. The editable Three.js node uses
  (X, Z, −Y) and rotates about +Y. Its origin is the scene anchor. Mesh quantization can
  give the geometry underneath that node a different local origin.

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

The JSON is a [v1 scene](../../packages/schema/scene_spec.v1.schema.json) in meters, with Z up.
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
The [runbook](../../RUNBOOK.md) includes an automated browser download and independent Three.js readback check.

## Provenance

Markus Spiske, [Hotel bedroom windows](https://commons.wikimedia.org/wiki/File:Hotel_bedroom_windows_%28Unsplash%29.jpg),
published on [Unsplash](https://unsplash.com/photos/g5ZIXjzRGds) on 7 October 2015,
Commons file revision 24 August 2017. The file page records
[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).
The project annotations are covered by the [MIT license](../../LICENSE).
This record covers the photo and the new annotations only. See [asset notes](../../docs/ASSETS.md).

| JPEG | SHA-256 |
| --- | --- |
| Original, 4368 × 2912 | `42213b291e85d4e1a45a9ecfe3bd6f53ec2afc3981b50a7bd5444ee7678e56bb` |
| Intermediate, 2048 × 1365 | `649faac0de2bc091a8e097a5c92d394b546d4d6571cb94a6b9b54bcea9481cc2` |
| Bundled before.jpg, 1600 × 1066 | `eda11a90e6c36342752ceeadede9e39ee81090408d9e0bc54f6d808f5928a363` |

Both encodings were reproduced from the [original JPEG](https://upload.wikimedia.org/wikipedia/commons/2/28/Hotel_bedroom_windows_%28Unsplash%29.jpg)
using Pillow 13.0.0. Resize with Lanczos to the intermediate size and save as JPEG at
quality 92. Reopen that JPEG, resize with Lanczos to the bundled size, then save at
quality 88 with optimization enabled. Both hashes match exactly. The original and
intermediate files are unnecessary for the build. Re-encoding the bundled file changes
its digest and the CLI will refuse that mismatch.
