# Image2Room architecture

## Local example

1. [The CLI](../engine/pipeline/cli.py) checks the JPEG and verifies its SHA-256 against the
   supplied [annotations](../examples/first-room/proposals.json). Reusing proposals bypasses vision.
2. [Lite perspective](../engine/pipeline/geometry/lite_perspective.py) estimates an approximate
   level-camera room. [The layout solver](../engine/pipeline/layout_solver.py) projects image hints
   into the room and resolves supports, placement and walkability. The fast route bypasses
   furniture services. [Scene validation](../packages/schema/models.py) preserves extension fields.
3. [The Blender subprocess](../engine/pipeline/blender.py) reads JSON, assembles procedural meshes,
   checks the scene, prepares a shared UV1 atlas and bakes day and evening lightmaps.
   [Node tools](../engine/node_tools/) compress geometry and check the GLB and day map.
4. [Local Studio](../engine/pipeline/studio_server.py) lists rooms in a dedicated workspace.
   Static Studio reads the bundled manifest. [The viewer](../apps/studio/src/viewer/RoomViewer.ts)
   loads a scene and attaches geometry to pivots at the v1 furniture anchors. Scene `(x,y,z)` becomes
   Three.js `(x,z,−y)` with yaw about +Y. Quantized mesh offsets remain below the pivot.
5. [The editor](../apps/studio/src/editor/RoomEditor.ts) maintains an in-memory history.
   Export Spec serializes v1 JSON. Export GLB serializes a snapshot without the editor controls.
   Rebuild or rebake from a separate working copy for new lighting.

## Optional paths

With no saved proposals, the [vision client](../engine/pipeline/vlm/client.py) needs a provider key.
Language edits can send a prompt and scene data. [Detailed asset routing](../engine/pipeline/providers/routing.py)
may send image crops to a configured service. Service fees and output rights depend on that service.
Metric reconstruction is an additional workflow with separate dependencies. None of these is needed
for [First Room](../README.md#rebuild-first-room).

See [asset provenance](ASSETS.md) and [quality checks](ACCEPTANCE.md).
