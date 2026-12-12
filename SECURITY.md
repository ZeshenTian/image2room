# Security Policy

## Reporting a Vulnerability

Please do not open public GitHub issues for security vulnerabilities (such as path traversal in the Local Studio server, command injection in Blender subprocess invocation, or credential handling flaws).

Instead, report security issues privately via GitHub Security Advisories on `ZeshenTian/image2room`.

## Security Practices in image2room

- Local Studio (`image2room studio`) binds to `127.0.0.1` by default and validates all room IDs against strict alphanumeric slugs to prevent path traversal.
- API keys (`GEMINI_API_KEY`, `OPENAI_API_KEY`, `MESHY_API_KEY`, `TRIPO_API_KEY`) are read exclusively from environment variables and are never written to `scene_spec.json`, logs, or exported `.glb` bundles.
- `scripts/audit_oss_hygiene.py` runs on every CI build to block accidental key leaks or private paths.
