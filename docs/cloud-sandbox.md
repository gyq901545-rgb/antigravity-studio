# Cloud-Isolated Sandbox for Claude & AI Coding Agents (BYOK)

`deploy/cloud-sandbox/` provides a hardened, container-isolated deployment template for running **Antigravity Studio** alongside **Claude / Anthropic APIs** (and optional **Claude Code CLI**) on a dedicated cloud VPS — accessible cleanly from any **phone, tablet, or desktop browser** without touching your personal workstation or hopping IPs.

> **BYOK Compliance & Multi-Tenant Boundary**
> - Always Bring Your Own Key / Account (**BYOK**). Never resell or pool shared Anthropic/OpenAI consumer accounts.
> - **One container (or one VPS) per user**: never share a single sandbox container across untrusted tenants.

---

## 4 Layers of Isolation Built In

| Layer | Hardening Mechanism | Why It Matters |
| :--- | :--- | :--- |
| **1. OS & Filesystem Isolation** | Dedicated non-root `agent` user (`uid 1000`), `cap_drop: [ALL]`, `no-new-privileges:true`, isolated Docker `/workspace` volume, `noexec` `/tmp` | Runaway agent shell commands cannot access host `/etc`, `/root`, SSH keys, or your laptop's personal files. |
| **2. Resource Guardrails** | `mem_limit: 2g`, `cpus: 2.0`, `pids_limit: 256` | Prevents fork bombs or memory leaks from taking down the host VPS. |
| **3. Fixed Clean Egress IP** | Optional `FIXED_EGRESS_PROXY` env + static VPS exit IP | All Anthropic/Claude/OpenAI requests originate from one stable exit IP rather than hopping across mobile/VPN nodes. |
| **4. Zero-Port Access Control** | Host binding locked to `127.0.0.1`, optional `cloudflared` tunnel sidecar (`--profile tunnel`), and fail-closed Cloudflare Access origin JWT verification (`cf_access_jwt_verify.py`) | Zero open firewall ports on the VPS; every phone/tablet request is cryptographically verified before reaching the app. |

---

## 3-Minute Deployment

```bash
cd deploy/cloud-sandbox
cp .env.sandbox.example .env.sandbox
# Edit .env.sandbox to configure optional Claude Code install, fixed egress proxy, or Cloudflare Access JWT

# Start hardened sandbox + read-only Xiaoguo TPS Panel (bound strictly to 127.0.0.1)
docker compose -f docker-compose.sandbox.yml up -d --build

# Or start WITH the Cloudflare Tunnel sidecar for instant HTTPS access from phones/tablets:
docker compose -f docker-compose.sandbox.yml --profile tunnel up -d --build
```

Print the auto-generated Web Studio access token:

```bash
docker exec agy-cloud-sandbox cat /data/antigravity-web/token.txt
```

Then open your Studio URL from a phone, tablet, or laptop, click **Providers** in the sidebar, and plug in your **Anthropic (Claude)**, **OpenAI**, **DeepSeek**, or **bf16.ai** API key.

---

## Workspace Backup & Rollback

Because all project files live inside the isolated `sandbox_workspace` volume, creating a portable tar backup takes one command:

```bash
docker run --rm -v cloud-sandbox_sandbox_workspace:/workspace:ro -v "$(pwd)":/backup alpine \
  tar czf /backup/workspace-snapshot-$(date +%Y%m%d-%H%M).tar.gz -C /workspace .
```
