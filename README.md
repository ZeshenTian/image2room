# Image2Room

Build a walkable 3D room from a single indoor photo. Rearrange furniture in your browser, switch between day and evening light, and export the result as a **GLB model** or **scene JSON**.

[First Room](#rebuild-first-room) · [Your own photo](#use-your-own-photo) · [Architecture](docs/ARCHITECTURE.md) · [Troubleshooting](RUNBOOK.md)

## Rebuild First Room

**No API key required.** The example pairs a [bedroom photo](apps/studio/public/demos/cozy-bedroom/before.jpg) with [manual annotations for nine pieces of furniture](examples/first-room/README.md). Image2Room estimates the layout, builds the meshes and bakes the lighting locally in Blender. Dimensions are approximate.

Install Python 3.11, Node.js 22 with npm, and [Blender 4.2 LTS](https://www.blender.org/download/lts/4-2/). Put `blender` on your PATH or set `BLENDER_BIN` to the executable. From the repository root, run in Bash on macOS or Linux:

```bash
bash scripts/install.sh
npm run studio:build
.venv/bin/image2room build apps/studio/public/demos/cozy-bedroom/before.jpg \
  --reuse-proposals examples/first-room/proposals.json \
  --geometry lite --quality fast --out artifacts/studio-rooms/first-room
.venv/bin/image2room studio --host 127.0.0.1 --port 8787 --workspace artifacts/studio-rooms
```

Open [Local Studio](http://127.0.0.1:8787/) and choose **First Room** under **Local**. Keep the server on localhost. It has no authentication.

1. **Walk** with WASD, drag to look around and try **Day / Evening**.
2. **Edit** the room. Select `reading_chair` in **Furniture**, set **X (m)** to `-0.75` and press Enter.
3. **Export Spec** saves the layout. **Export GLB** saves geometry and materials. Export before switching rooms or reloading to keep your edits.

[Reopen an edit and rebake shadows](examples/first-room/README.md#move-a-chair-and-take-it-with-you) to update the lighting. The day and evening lightmaps are separate from the GLB.

## Use your own photo

**Live recognition sends your photo to a vision provider and may incur charges**, even in fast mode. Use a photo you have permission to share.

Set `GEMINI_API_KEY` in your shell for the default provider. For OpenAI or OpenRouter, set `IMAGE2ROOM_VLM` to `openai` or `openrouter` and supply the [matching key](.env.example). The CLI does not load `.env` automatically.

```bash
.venv/bin/image2room build room.jpg --geometry lite --quality fast --out artifacts/studio-rooms/my-room
```

Refresh Local Studio to open the new room. Fast mode skips external 3D furniture generation. [Optional refinement](docs/ARCHITECTURE.md) can send image crops to other providers and use additional credits.

## Project

[Contributing](CONTRIBUTING.md) · [Quality checks](docs/ACCEPTANCE.md) · [Security](SECURITY.md) · [Asset licenses](docs/ASSETS.md)

[MIT](LICENSE) for the project code, [GPL-3.0-or-later](engine/blender_worker/LICENSE) for the Blender workers. See [third-party notices](apps/studio/public/THIRD_PARTY_NOTICES.txt) for bundled content.
