# Configuration & Public Deployment Security

Copy `.env.example` to `.env` in the repository root and customize as needed.

## Environment Variables Reference

| Variable | Default | Description |
| :--- | :--- | :--- |
| `PORT` | `4099` | Listening port for Antigravity Web Studio |
| `AGY_BIND` | `127.0.0.1` | Bind address (keep `127.0.0.1` behind Nginx/Caddy) |
| `AGY_STATE_DIR` | `~/.antigravity-web` | Local directory for SQLite DBs, `providers.json`, `settings.json`, `token.txt` |
| `AGY_STANDALONE_RELAY` | `0` (auto) | Set `1` to force Standalone Relay Mode without Antigravity CLI |
| `AGY_PROMPT_IDLE_TIMEOUT` | `3600` | Idle timeout in seconds for long-running tasks (`0` = unlimited) |
| `AGY_PROMPT_MAX_TOTAL_TIMEOUT` | `28800` | Maximum total turn duration in seconds (`0` = unlimited) |
| `PANEL_HOST` | `127.0.0.1` | Listening host for Xiaoguo TPS Panel |
| `PANEL_PORT` | `8787` | Listening port for Xiaoguo TPS Panel |
| `XIAOGUO_PANEL_TOKEN` | *(empty)* | Required bearer token if exposing TPS Panel outside loopback |

## Exposing Safely via Cloudflare Access JWT
To access your Studio securely from a tablet or phone over the public internet:
1. Keep `AGY_BIND=127.0.0.1` and proxy via Nginx/Caddy, **Cloudflare Tunnel (`cloudflared`)**, or **Tailscale (`tailscale serve --bg 4099`)**.
2. Enable fail-closed origin JWT verification (`apps/antigravity-web/cf_access_jwt_verify.py`) by setting:
   - `CF_ACCESS_TEAM_DOMAIN=your-team.cloudflareaccess.com`
   - `CF_ACCESS_AUD=<your-cloudflare-access-aud>`
   - `CF_ACCESS_ALLOWED_EMAILS=you@example.com`
3. Every request is verified against Cloudflare's JWKS before reaching application routes.

## Quick Tablet / Phone PWA Checklist
- Open the HTTPS URL on iPad Safari or Android Chrome and tap **Add to Home Screen** for edge-to-edge full-screen layout.
- If using Antigravity CLI (`agy`) on the VPS, use **Account Center** (`🛡️`) in the sidebar to authorize slots directly from your mobile browser without SSH port forwarding.
- Long-running agent turns stay alive on the VPS even if your tablet sleeps or switches networks; reopening the page automatically resumes the live stream.
