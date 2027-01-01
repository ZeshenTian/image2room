<div align="center">

# Image2Room

**Turn a photo or a description into an editable 3D room you can explore offline.**

[![CI](https://github.com/ZeshenTian/image2room/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ZeshenTian/image2room/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/ZeshenTian/image2room?include_prereleases&color=16796f)](https://github.com/ZeshenTian/image2room/releases)
![Node.js](https://img.shields.io/badge/Node.js-22.13%2B-43853d?logo=nodedotjs&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11-3776ab?logo=python&logoColor=white)
![Blender](https://img.shields.io/badge/Blender-4.2_LTS-e87d0d?logo=blender&logoColor=white)
![Three.js](https://img.shields.io/badge/Three.js-WebGL_2-222222?logo=threedotjs)

[简体中文](README.zh-CN.md) · [Install Skill](#install-the-skill) · [Agent guide](docs/CODING_AGENTS.md) · [Quick start](#quick-start) · [Web Studio](#web-studio) · [Blender](#rebuild-first-room)

<img src="docs/media/reading-room.png" width="49%" alt="Walk view of a reading room with a blue sofa, a lamp and an evening skyline"> <img src="docs/media/reading-room-top.png" width="49%" alt="Top view showing the desk, sofa and clear central aisle">

*[Evening Reading Room](skills/image2room/reading-room.json) · Walk and top views from the offline demo*

</div>

## Install the Skill

Run this in your project with Node.js 22.13+ and npm. The [Image2Room Skill](skills/image2room/SKILL.md) uses your coding agent's vision. You can start without Blender or an extra model key.

```sh
npx skills add ZeshenTian/image2room --skill image2room
```

Choose your agent and project when prompted. Open a new session and attach a photo. Start with `$image2room` in **Codex** or `/image2room` in **Claude Code**.

> $image2room Keep the blue sofa and window in this photo. Add a desk on the right and a reading lamp I can switch off. Leave a clear path to the window. Give me the offline page and the editable room.

## Quick start

Build the reading room pictured above without an agent. You’ll need Git, Node.js 22.13+ and npm.

```sh
git clone https://github.com/ZeshenTian/image2room.git
cd image2room
npm start
```

Open the printed **index.html** file in a WebGL 2 browser. Walk with **WASD**, drag to look around and click **Reading Floor Lamp**. Choose **俯视** for the floor plan. Select a piece of furniture, move it 10 cm, then click **保存** to download your edited JSON. The demo writes a new folder under `artifacts/` each time.

## Make your own room

| What you have | Where to start |
| --- | --- |
| A photo | Attach it to a vision-capable agent and describe what to keep or change. The agent estimates dimensions and hidden surfaces. |
| A brief | Give the agent the room size, furniture and walking path. For example, ask for a 4 × 5 m study with a desk facing a window. |
| A saved room | Attach the latest `room.json` and ask for one change. You can also import it with **导入** in the offline page. |
| An agent without Skill support | Ask it to read [SKILL.md](skills/image2room/SKILL.md) in the clone. See [copyable prompts and CLI examples](docs/CODING_AGENTS.md). |

The agent writes a layout. A local solver checks placement and walking space, then Three.js renders procedural furniture. **index.html** contains the entire preview. Keep **room.json** for edits. The Skill's renderer reads a photo only to record its hash. Your host agent handles image interpretation under its own privacy and billing terms.

## Web Studio

For GLB export, try the separate browser editor with three prebuilt rooms. From the clone, run

```sh
npm run studio
```

Open the URL printed by Vite. Try **Before**, **Day / Evening** and **Edit**. Export changes before refreshing. **Export GLB** saves geometry and materials. **Export Spec** saves [scene_spec.json](packages/schema/scene_spec.v1.schema.json) for rebaking. Studio uses separate lighting maps and a different JSON format from the Skill.

<img src="docs/media/modern-living-day.png" width="49%" alt="Modern Living in daylight in Studio"> <img src="docs/media/modern-living-evening.png" width="49%" alt="The same Studio room in evening light">

## Rebuild First Room

For a local Blender build, install Python 3.11 and [Blender 4.2 LTS](https://www.blender.org/download/lts/4-2/) alongside Node. Set `BLENDER_BIN` if Blender is outside your PATH. On macOS or Linux run these commands from the clone. The [bedroom photo and nine annotations](examples/first-room/README.md) let you build without a provider key.

```bash
bash scripts/install.sh
npm run studio:build
.venv/bin/image2room build apps/studio/public/demos/cozy-bedroom/before.jpg \
  --reuse-proposals examples/first-room/proposals.json \
  --geometry lite --quality fast --out artifacts/studio-rooms/first-room
.venv/bin/image2room studio --host 127.0.0.1 --port 8787 --workspace artifacts/studio-rooms
```

Open [Local Studio](http://127.0.0.1:8787/), select **Local → First Room** and [move a chair and rebake](examples/first-room/README.md#move-a-chair-and-take-it-with-you). Keep the unauthenticated server on localhost.

### Use your own photo

The Python CLI can call a vision provider directly. **This sends your photo to that provider and can incur charges**, even in fast mode. Choose an authorized photo and set `IMAGE2ROOM_VLM` and its corresponding key in your shell. The CLI does not load `.env` automatically.

| Provider | IMAGE2ROOM_VLM | Key variable |
| --- | --- | --- |
| Gemini (default) | `gemini` | `GEMINI_API_KEY` |
| OpenAI | `openai` | `OPENAI_API_KEY` |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` |

```bash
.venv/bin/image2room build room.jpg --geometry lite --quality fast --out artifacts/studio-rooms/my-room
```

Refresh Local Studio. Optional [furniture refinement](docs/ARCHITECTURE.md#optional-paths) may send crops to other services.

## Documentation

[Architecture](docs/ARCHITECTURE.md) · [Troubleshooting](RUNBOOK.md) · [Quality checks](docs/ACCEPTANCE.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## License

Project code and the Skill use [MIT](LICENSE). Blender workers use [GPL-3.0-or-later](engine/blender_worker/LICENSE). See [asset provenance](docs/ASSETS.md) and [third-party notices](apps/studio/public/THIRD_PARTY_NOTICES.txt).
