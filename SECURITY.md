# Security Policy

## Supported Versions

Security fixes are applied to the `main` branch and latest tagged release (`v1.x`).

## Security Design Principles
- **Local-First Binding**: Both `antigravity-web` (`127.0.0.1:4099`) and `xiaoguo-panel` (`127.0.0.1:8787`) bind strictly to loopback by default.
- **Zero Secrets in Repository**: API keys (`providers.json`), access tokens (`token.txt`), and transcripts live outside the repository in `~/.antigravity-web/` and are enforced by `.gitignore` and Gitleaks CI.
- **Fail-Closed Public Exposure**: When exposed behind a reverse proxy, we provide fail-closed Cloudflare Access JWT verification (`cf_access_jwt_verify.py`) and local PII redaction (`privacy_vault.py`).
- **Read-Only Telemetry**: `xiaoguo-panel` never reads `providers.json`, `token.txt`, or OAuth credentials, and escapes all rendered tooltip/HTML output.

## Reporting a Vulnerability

Please **do not** open a public GitHub Issue for sensitive security vulnerabilities.
Instead, use GitHub's **Private Vulnerability Reporting** under the repository's **Security** tab, providing:
1. Affected component (`apps/antigravity-web`, `apps/xiaoguo-panel`, or `plugins/*`)
2. Minimal reproduction steps or proof of concept
3. Suggested impact and remediation if known

We aim to acknowledge reports within 72 hours and ship a verified fix promptly.
