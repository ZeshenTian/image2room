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
