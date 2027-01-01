# Image2Room local runbook

Start with [Rebuild First Room](README.md#rebuild-first-room). Run these from the repository root.

## Find the failing step

| Symptom | Check |
| --- | --- |
| Setup fails | Use Python 3.11 with venv and Node 22 with npm. Check network access during install and run `bash scripts/install.sh`. Both npm installs use committed lockfiles. |
| Blender is missing | Use Blender 4.2 LTS. Set `BLENDER_BIN` to its executable in this shell. The install script warns if discovery fails. |
| Cannot read annotations | Keep [proposals.json](examples/first-room/proposals.json) as UTF-8 JSON. Check the file path and the item index in the message. |
| Photo mismatch | Restore the original [JPEG](apps/studio/public/demos/cozy-bedroom/before.jpg). Re-encoding changes its hash. Never replace the digest to silence a mismatch. |
| Asked for a key | Use both `--reuse-proposals examples/first-room/proposals.json` and `--quality fast` with the matching input. Omit the upload and AI controls. |
| No local room | Rebuild Studio. Start the CLI server with the parent workspace, then check [the manifest](http://127.0.0.1:8787/api/rooms) for `source=local`. Use the port you started. |
| Build or GPU gate fails | Inspect the specific `gateN.json`. Keep failed runs separate. Full Chromium, a hardware Metal renderer and loopback access are needed for Gate 5. |
| Black or identical lightmaps | Check the Blender compositor output and rebake both maps with the current workers. A lighting button changing state alone cannot verify a bake. |
| Shadows did not move | Put the exported JSON in a **copy** of the room folder as `scene_spec.json` and run `.venv/bin/image2room rebake` with that copy's path. |
| Rebake stops at Gate 1 | Check `gate1.json` for `walkability.cutoff_zones`. Furniture can block a passage even when the editor shows no overlap. Leave the First Room chair at X = −0.75 m, export again and use a new folder. |

## Local checks

```bash
npm run test:py
npm run audit:oss
npm run audit:assets -- --require-clear
npm run studio:build
engine/node_tools/node_modules/.bin/playwright install chromium --no-shell
.venv/bin/image2room verify artifacts/studio-rooms/first-room
npm run e2e
npm run e2e:roundtrip
```

The browser install downloads full Chromium. The tests start their own loopback servers.
Find [gate definitions](docs/ACCEPTANCE.md) and `artifacts/e2e/roundtrip/roundtrip.json` alongside
screenshots and real downloads. Use `npm run e2e:roundtrip -- artifacts/repeat artifacts/e2e/repeat`
to test a second build under `artifacts/repeat/first-room`. Keep the output separate.

For a bug, start with the [redacted template](.github/ISSUE_TEMPLATE/bug_report.md).
For sensitive issues follow [SECURITY.md](SECURITY.md). See [contributor checks](CONTRIBUTING.md).

## Prepare an update

1. Run the local checks above. Review the source files and asset register, including new derivatives.
2. From a clean commit, run `bash scripts/prepare_public_release.sh`. Keep the archive and
   `SHA256SUMS` together. Check the printed revision against the approved commit.
3. After the update is authorized, use the existing repository history and a new version tag.
   Wait for CI on the exact revision. The demo is a separate manual Pages workflow on main.
   Confirm the demo review and inspect the workflow revision before deployment.
4. After deployment check the room selector, both lighting modes and a download on the live site.
   Compare the served GLB hashes with the release inventory. If needed, revert the update in Git
   and repeat checks. Never redeploy earlier assets without reviewing their rights.
