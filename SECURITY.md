# Report security issues privately

For exposed credentials, unsafe file access, unexpected provider calls or other vulnerabilities,
use [GitHub private vulnerability reporting](https://github.com/ZeshenTian/image2room/security/advisories/new)
while signed in. Check [the repository security page](https://github.com/ZeshenTian/image2room/security)
for availability. If the private form is unavailable, request a private channel from the maintainer
without describing the issue publicly. Keep sensitive details out of Issues and pull requests.

Include the affected revision, platform, impact and a minimal reproduction using synthetic data.
Remove credentials, local paths, personal images, room exports, request bodies and full logs.
Revoke exposed keys with their issuer before sharing a report.

## Local use

- Keep Studio on loopback. It is a development server with no user authentication.
  Use a dedicated workspace with trusted files. Stop the process when you finish.
- Run [First Room](README.md#rebuild-first-room) without provider variables. Live recognition can
  send photos, text or image crops to third parties. Set credentials only for the intended process.
  The CLI does not read a dotenv file automatically.
- Review generated files and logs before sharing. Even geometry and materials can disclose a room.
  Automated scanning is a backstop and cannot establish that a file is safe to publish.

For ordinary reproducible defects use the [bug template](.github/ISSUE_TEMPLATE/bug_report.md).
