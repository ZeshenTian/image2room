# Acceptance checks

[First Room](../README.md#rebuild-first-room) is a local developer exercise.
A showcase needs all five checks below and a separate [rights review](ASSETS.md).
A build, a successful browser load or the flag `all_pass` on a subset cannot certify a showcase.

| Gate | Evidence and threshold |
| --- | --- |
| 1 · Physics | [Blender BVH](../engine/blender_worker/gate1_bvh.py) reports no penetrations, floating objects or cutoff zones, at least 1.5 m² walkable with a 0.50 m capsule and a clear path of at least 1 m. |
| 2 · Model | [Static analysis](../engine/node_tools/gate2_glb_static.mjs) finds a nonempty GLB, zero glTF errors, no collapsed UV0/UV1 triangles and UV1 on all primitives. The GLB plus day map must be at most 4 MiB. Estimated decoded texture memory including the day map must be at most 64 MiB. This budget excludes the evening map and other runtime costs. |
| 3 · Structure | [Visual diagnostics](../engine/pipeline/qa/gate3_visual.py) compare a camera-matched render with the source. Inspect the Canny overlay, SSIM and LPIPS together and record visible differences. There is no automatic pass threshold. Requires additional local dependencies and model weights. |
| 4 · Review | [Independent review](../engine/pipeline/qa/gate4_vlm_review.py) requires the camera view, top cutaway and reverse view of this build. Require a mean of at least 7.5/10 and every dimension at least 5/10. This separate review can send images to a paid provider. Never reuse a score from another build. |
| 5 · Hardware | [WebGL walkthrough](../engine/node_tools/gate5_webgl_qa.mjs) requires hardware Metal, forward motion, a clear spawn, at least 55 average FPS, 1–150 draw calls and zero WebGL, console or page errors per viewport. Desktop 1440 × 900 and simulated mobile 390 × 844 at 2× use the same desktop GPU. [Studio E2E](../apps/studio/e2e/studio.spec.mjs) also checks movement after closing drawers. |

## Which checks actually run

- The normal build runs 1 and 2. It checks that the UV1 area fits one shared atlas
  (a necessary condition that cannot rule out every overlap). It decodes both lightmaps and rejects black images,
  mismatched sizes or identical pixels. Read `gate_pass` in `gate1.json` and `gate2.json`.
- `image2room verify` reruns 1 if `room.blend` is present, runs 2 and runs 5 with a full
  Playwright Chromium install. Missing inputs or skip flags can omit gates. Inspect the named results.
- [CI](../.github/workflows/ci.yml) checks a clean source tree, the asset register, Python contracts
  including keyless layout and v1 reads, locked Node installs and the Studio build.
  CI does not execute the five gates or browser tests.
- Use [local commands](../RUNBOOK.md#local-checks) for hardware and download tests.
  `npm run e2e:roundtrip` selects First Room from Local Studio, rejects a demo fallback, walks,
  switches lighting, edits the chair, undoes and redoes, then captures both downloads.
  It also exercises three unchanged demo scenes through static Studio. It compares full JSON with the
  expected v1 edit, validates glTF, decodes both models independently and compares all named furniture
  within 1 cm and 0.1°. The edited mesh must move with its anchor.

Keep test inputs, versions, raw gate results, screenshots, warnings and skip reasons together.
Record real phone results and independent human trials separately. Historical metrics in the
[demo manifest](../apps/studio/public/demos/rooms.json) describe earlier assets only.

## Optional structural diagnostics

After building First Room, set `BLENDER_BIN` to the Blender executable in your shell.
These diagnostics run separately from Studio. The first metric run downloads AlexNet
weights unless they are already cached. The following versions worked together on
Apple silicon with Python 3.11. Keep PyTorch's restricted weight loader enabled.

```bash
room=artifacts/studio-rooms/first-room
views=artifacts/first-room-views
"$BLENDER_BIN" -b --factory-startup --python-exit-code 1 \
  --python engine/blender_worker/render_views.py -- --blend "$room/room.blend" \
  --out-cam "$views/camera.png" --out-top "$views/top.png" \
  --out-reverse "$views/reverse.png" --samples 24 --width 960
python3.11 -m venv .venv-metric
.venv-metric/bin/python -m pip install torch==2.10.0 torchvision==0.25.0 \
  torchmetrics==1.9.0 scikit-image==0.26.0 opencv-python-headless==5.1.0.95
TORCH_FORCE_WEIGHTS_ONLY_LOAD=1 .venv-metric/bin/python engine/pipeline/qa/gate3_visual.py \
  --ref apps/studio/public/demos/cozy-bedroom/before.jpg --cand "$views/camera.png" \
  --out-json "$views/gate3.json" --out-overlay "$views/overlay.png" --device cpu
```

Green edges come from the photo, red edges from the render and yellow marks exact
overlaps. Check that the reverse camera has a clear view and compare the floor plan,
openings and furniture placement. The three renders do not constitute a Gate 4 review.
