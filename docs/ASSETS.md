# Asset provenance and reuse

The [inventory](asset-inventory.json) records SHA-256 values for the bundled photographs,
annotations, scene and camera data, GLBs and lightmaps. Run `npm run audit:assets -- --require-clear`
to check coverage, hashes and recorded holds. Hashes alone cannot establish ownership.
CI, Pages and the local archive script require this check. From a clean checkout,
`bash scripts/prepare_public_release.sh` audits a copy of HEAD and writes a source archive
and SHA-256 checksum under `artifacts/`. It never publishes or creates tags.

## First Room annotations

The new [placement hints](../examples/first-room/proposals.json) are original project annotations
under [MIT](../LICENSE). They record estimates from inspecting the bundled bedroom photograph.
The keyless build uses the photo for input validation, framing and scale estimation from image metadata
and annotations. It generates procedural geometry and textures locally, without accessing the legacy
model, material cache or a remote service. See [the coordinate and encoding notes](../examples/first-room/README.md).

## Photographs

The following Commons file pages identify each photographer and
[CC0 1.0 dedication](https://creativecommons.org/publicdomain/zero/1.0/).
The bundled images were reproduced byte for byte with Pillow 13.0.0 and Lanczos resampling.
The original demo notices are preserved as historical records. Consult the work pages below
for photographer and revision details.

- **cozy-bedroom** — Markus Spiske, [Hotel bedroom windows](https://commons.wikimedia.org/wiki/File:Hotel_bedroom_windows_%28Unsplash%29.jpg),
  7 October 2015, Commons revision 24 August 2017 at 18:30 UTC. The notice identifies an
  intermediate JPEG. The [three hashes and both resize operations](../examples/first-room/README.md#provenance)
  explain why the shipped 1600 × 1066 image has a different digest.
- **modern-living** — Jarosław Ceborski, [Living room](https://commons.wikimedia.org/wiki/File:Living_room_%28Unsplash%29.jpg),
  3 May 2017, Commons revision 3 September 2017 at 03:26 UTC. The work page supplies the
  attribution missing from the generic notice. Original 5346 × 3568, SHA-256
  `98e196f52a67abb96e04c6a33694d1710ea885797e01ae2d52b7bba9f747893b`.
  Direct resize to 1600 × 1068, JPEG quality 88 with optimization.
- **hotel-suite** — HuiDongXLW RMDa, Ramada Hotel bedroom series, November 2023.
  All four originals match the source notice. Only **view 3** is present as `before.jpg`.
  Its 4000 × 3000 original reproduces that file after a direct resize to 1600 × 1200,
  JPEG quality 88 with optimization.

| View and source | Revision on 5 December 2023 UTC | Original SHA-256 | Included as a photograph |
| --- | --- | --- | --- |
| [1 · Beds](https://commons.wikimedia.org/?curid=141784076) | 19:33:08 | `d6a87d826c9db81f3cd7ada9bf3557c73d9b063d02543c508b7a7724661bfbe0` | No |
| [2 · Paintings](https://commons.wikimedia.org/?curid=141784078) | 19:33:08 | `d8ea460225026f4397e2a0641ba0c84c6ef8e6fa030254913ae0154cf7b6a23d` | No |
| [3 · Balcony and desk](https://commons.wikimedia.org/?curid=141784077) | 19:33:08 | `2ba76467dc1110638010956afc941fab17f9f198b4101c40a8a6bd73e30330f6` | Yes |
| [4 · TV and entryway](https://commons.wikimedia.org/?curid=141784082) | 19:33:11 | `534e95464395942ec571e945c3b310966350b9b8f6377fad6ca6fff9619225c1` | No |

## Procedural demo rooms

The original v1.0.0 binaries, GIFs and social preview are excluded from this release.
Evidence for nine third-party furniture models, embedded textures and derivative media
remains incomplete. This review does not clear earlier releases.

The three replacement rooms use the project layouts. The bedroom now uses a 0.50 m bed surface height, a separate headboard and two pillows.
All external model paths and provider fields were removed before assembly.
The project Blender workers generated the geometry, textures and two lighting maps
with an empty asset directory in Blender 5.3.0, CPU, 48 samples per lighting pass.
To reproduce one room from the repository root after installation, use a fresh directory.

```bash
out=$(mktemp -d)
mkdir "$out/empty"
cp apps/studio/public/demos/cozy-bedroom/scene_spec.json "$out/"
INTERIOR_ASSET_DIR="$out/empty" .venv/bin/image2room rebake "$out"
```

Compare gate reports and rendered output. Encoded bytes may vary across builds.
The workers now use cached materials only when explicitly configured via
`INTERIOR_ASSET_DIR` or the worker's `--asset-dir` option.

## Code, tooling and third parties

- The root [MIT notice](../LICENSE) covers project code outside the
  [GPL-3.0-or-later Blender workers](../engine/blender_worker/LICENSE).
  The pipeline invokes Blender as a subprocess and exchanges JSON and files. Worker scripts
  carry SPDX headers. The [audit](../scripts/audit_oss_hygiene.py) checks direct Python imports
  of `bpy` and `bmesh`. This is an engineering check, not a legal opinion.
- [Studio notices](../apps/studio/public/THIRD_PARTY_NOTICES.txt) accompany the browser files
  and cover Three.js, three-mesh-bvh, the embedded Meshopt decoder and Vite runtime helpers.
  The [Studio](../apps/studio/package-lock.json) and [Node tools](../engine/node_tools/package-lock.json)
  lockfiles identify installed package versions, registries, integrity hashes and license metadata.
- [Python dependencies](../pyproject.toml) install separately. Image input uses Pillow, NumPy and OpenCV.
  Validation uses Pydantic and jsonschema. Local serving uses FastAPI and Uvicorn.
  Blender, Chromium, Python distributions, optional model weights, developer packages and provider
  responses are outside the source distribution. Review their own terms before bundling them.

## Studio screenshots

The two Modern Living PNGs in `docs/media/` are unmodified browser captures from
the project's [round-trip test](../apps/studio/e2e/roundtrip.spec.mjs). They show
the bundled procedural scene in day and evening lighting with Studio's own controls.

## Skill previews

The two reading room PNGs show the walk and top views of the same offline page
generated by `npm start` from [the reading room layout](../skills/image2room/reading-room.json).
Both are local 1360 × 830 Chromium captures of the project's procedural furniture,
surfaces and city backdrop. The page includes the project and Three.js licenses.
[The sample living room layout](living-layout.json) contains project-authored
estimates based on the Modern Living photograph credited above.
