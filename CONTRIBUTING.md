# Contributing to Antigravity Studio

Thank you for your interest in contributing to **Antigravity Studio**!

## Development Setup

### 1. Antigravity Web Studio (`apps/antigravity-web`)
```bash
cd apps/antigravity-web
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt pytest playwright
npm ci
npm run build
```

Run tests before opening a pull request:
```bash
node tests/verify_model_selection.cjs
pytest tests/test_standalone_and_i18n.py tests/test_council_room.py tests/test_phase3b_routes_contracts.py tests/test_phase4b_esm_modules.py -q
```

### 2. Xiaoguo TPS Telemetry Panel (`apps/xiaoguo-panel`)
Requires Node.js `>= 22.5`:
```bash
cd apps/xiaoguo-panel
node --test tests/*.test.mjs
# Optional UI rebuild:
npm ci && npm run verify
```

## Architecture Guidelines
- Keep **zero heavy backend frameworks** (Python stdlib + minimal dependencies) and **zero runtime dependencies** in `xiaoguo-panel`.
- Preserve unidirectional layering: `routes/*` → `services/*` → `relay/*` (never `import server` from routes or services).
- Never commit API keys, `providers.json`, `token.txt`, or local `.env` files. All PRs are automatically scanned by Gitleaks CI.

## Pull Request Process
1. Fork the repository and create a descriptive feature/fix branch.
2. Add or update unit tests for your changes.
3. Ensure all CI checks (`secret-scan`, `web-build-and-tests`, `panel-tests`) pass.
4. Open a pull request describing the motivation, changes, and verification steps.
