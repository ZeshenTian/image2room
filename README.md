<div align="center">

# Image2Room

**Turn a single photo into a 3D room you can walk through and edit.**

[![CI](https://github.com/ZeshenTian/image2room/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ZeshenTian/image2room/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/ZeshenTian/image2room?include_prereleases&color=16796f)](https://github.com/ZeshenTian/image2room/releases)
![Python](https://img.shields.io/badge/Python-3.11-3776ab?logo=python&logoColor=white)
![Blender](https://img.shields.io/badge/Blender-4.2_LTS-e87d0d?logo=blender&logoColor=white)
![Three.js](https://img.shields.io/badge/Three.js-WebGL_2-222222?logo=threedotjs)

[Quick start](#quick-start) · [Build a room](#rebuild-first-room) · [Your own photo](#use-your-own-photo) · [How it works](#how-it-works) · [Documentation](#documentation)

<img src="docs/media/modern-living-day.png" width="49%" alt="Modern Living in daylight with a blue sofa and a white chair by the window"> <img src="docs/media/modern-living-evening.png" width="49%" alt="The same living room in evening light">

*Modern Living · Day and evening views captured in Web Studio*

</div>

Image2Room reconstructs a room as a collection of individual 3D objects. Walk around the sofa, move a chair closer to the window, then export the new layout for another project. A single photo leaves some surfaces hidden, so room dimensions and furniture shapes are estimates.

## Quick start

Explore **Modern Living**, **Cozy Bedroom** and **Hotel Suite** with Node.js 22 and a WebGL 2 browser. The three rooms are prebuilt, so you can try the editor without Blender or an API key.

```bash
git clone https://github.com/ZeshenTian/image2room.git
cd image2room
npm --prefix apps/studio ci
npm run studio:dev
```

Open the local URL printed by Vite. Use **WASD** to walk and drag to look around. Select **Before** to compare the room with the source photo.

| In Studio | What you can do |
| --- | --- |
| **Edit** | Select a piece of furniture, change its position or rotation, and undo or redo edits. |
| **Day / Evening** | Compare the same layout under two lighting conditions. |
| **Export GLB** | Take the geometry and materials into a 3D application. Studio keeps the lighting maps separate. |
| **Export Spec** | Save the editable [scene JSON](packages/schema/scene_spec.v1.schema.json) for a later [rebake](examples/first-room/README.md#move-a-chair-and-take-it-with-you). |

Export before switching rooms or refreshing. Studio keeps unsaved edits in memory.

## Rebuild First Room

Build a bedroom from the [included photograph](apps/studio/public/demos/cozy-bedroom/before.jpg). The example supplies [manual annotations for nine objects](examples/first-room/README.md) so you can run the entire build locally **without an API key**.

In addition to Node.js 22, install Python 3.11 and [Blender 4.2 LTS](https://www.blender.org/download/lts/4-2/). Put `blender` on your PATH or set `BLENDER_BIN` to the executable. Run these commands from the repository root in Bash on macOS or Linux.

```bash
bash scripts/install.sh
npm run studio:build
.venv/bin/image2room build apps/studio/public/demos/cozy-bedroom/before.jpg \
  --reuse-proposals examples/first-room/proposals.json \
  --geometry lite --quality fast --out artifacts/studio-rooms/first-room
.venv/bin/image2room studio --host 127.0.0.1 --port 8787 --workspace artifacts/studio-rooms
```

Open [Local Studio](http://127.0.0.1:8787/) and select **Local → First Room**. Keep this server on localhost because it has no authentication.

## Use your own photo

Set the provider and key in your shell. The CLI reads environment variables directly and does not load `.env` automatically.

| Provider | `IMAGE2ROOM_VLM` | API key |
| --- | --- | --- |
| Gemini (default) | `gemini` | `GEMINI_API_KEY` |
| OpenAI | `openai` | `OPENAI_API_KEY` |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` |

**Photo privacy and cost** · This command sends `room.jpg` to your vision provider and may incur charges. Only use photos you have permission to share. Fast mode skips external furniture generation but still calls the vision provider.

```bash
.venv/bin/image2room build room.jpg --geometry lite --quality fast --out artifacts/studio-rooms/my-room
```

Refresh Local Studio to see the new room. Optional [furniture refinement](docs/ARCHITECTURE.md#optional-paths) may send image crops to additional services.

## How it works

1. **Identify objects.** A vision model or a saved annotation file provides furniture locations, dimensions and colors.
2. **Solve the layout.** The [layout solver](engine/pipeline/layout_solver.py) projects those hints into 3D, places objects on supporting surfaces and checks walking space.
3. **Build in Blender.** Blender creates procedural meshes and bakes day and evening lighting. The build compresses the geometry into a GLB.
4. **Edit in the browser.** [Web Studio](apps/studio/) uses Three.js to render the room and keeps each object linked to its scene record.

## Documentation

[Architecture](docs/ARCHITECTURE.md) · [Troubleshooting](RUNBOOK.md) · [Quality checks](docs/ACCEPTANCE.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## License

Project code is licensed under [MIT](LICENSE). Blender workers use [GPL-3.0-or-later](engine/blender_worker/LICENSE). See [asset provenance](docs/ASSETS.md) and [third-party notices](apps/studio/public/THIRD_PARTY_NOTICES.txt) for the bundled content.
