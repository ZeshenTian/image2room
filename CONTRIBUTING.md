# Contributing to Image2Room

Start with [First Room](README.md#rebuild-first-room). You can work on the solver, editor
and tests without credentials. Use [the runbook](RUNBOOK.md) to isolate failures.

## A first change

In a temporary copy of [the annotations](examples/first-room/proposals.json), replace one
`anchor_uv` array with a single number. Add a parameterized case to
[the keyless tests](tests/test_first_room.py) that checks for the offending item index,
exit status 2 and no generated scene. Leave the shipped example untouched. Run
`.venv/bin/python -m pytest -q tests/test_first_room.py`, then the checks below.

## Before opening a pull request

- Run `npm run test:py`, `npm run audit:oss`, `npm run audit:assets` and `npm run studio:build`.
  Use `npm ci` in both Node packages. Include a matching lockfile with any dependency change.
- For browser, export or geometry changes, also run the [local hardware checks](RUNBOOK.md#local-checks).
  State the actual OS, GPU and viewport. List skipped checks and reasons. A simulated phone viewport
  cannot establish physical device results.
- Keep `scene_spec.v1` readable. Preserve IDs, extension fields and the original sample files.
  Include a regression test for each fix. Update the [example](examples/first-room/README.md)
  if you change the annotation contract.
- Use the [pull request checklist](.github/PULL_REQUEST_TEMPLATE.md). Share only small redacted
  excerpts and public inputs. Use [private reporting](SECURITY.md) for security findings.

[CI](.github/workflows/ci.yml) checks the clean checkout before installing dependencies, then runs
the Python contracts and a TypeScript/Vite build. It does not run Blender, browser QA or remote inference.
For the same strict scan on a separate, reviewed, install-free tree, run
`.venv/bin/python scripts/audit_oss_hygiene.py --root "$CANDIDATE" --public-tree`
from the development checkout. Set `CANDIDATE` to that directory. Include new files and exclude local
configuration, dependencies, captures and build output. Keep local work intact.

## Code and media

Project code outside [the worker](engine/blender_worker/LICENSE) uses [MIT](LICENSE).
Keep `bpy` and `bmesh` imports inside the GPL-3.0-or-later worker. Communicate via subprocesses
and files. Preserve SPDX headers. Third-party materials keep their own terms.

For a demo, document author, work URL, revision, CC0 photo notice, transformations and SHA-256.
Document meshes, textures, generated assets, fonts and derivative media separately. See
[asset review](docs/ASSETS.md). Include the [five showcase checks](docs/ACCEPTANCE.md).
Do not redistribute anything with missing rights evidence or use a private room as a test fixture.
