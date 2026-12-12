## Summary
Describe what changed and why.

## Checklist
- [ ] `pytest -q` passes
- [ ] `python scripts/audit_oss_hygiene.py` passes (0 `import bpy` outside `engine/blender_worker/`)
- [ ] `npm --prefix apps/studio run build` passes
- [ ] Any new demo assets include CC0 1.0 `LICENSE_SOURCE.txt` and stay `<= 4.0 MB`
