---
title: Antigravity Studio
emoji: ⚖️
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
license: gpl-3.0
---

# Antigravity Studio — ModelScope Studio (魔搭创空间) Deployment

Deploy **Antigravity Studio** directly to **ModelScope Studio (魔搭创空间)** using the Docker SDK in **Standalone Relay Mode** (`AGY_STANDALONE_RELAY=1`, port `7860`, zero CLI dependency).

## Features Ready Out of the Box on ModelScope Studio
- **Multi-Protocol Relay Gateway**: Plug in **ModelScope API-Inference** (`https://api-inference.modelscope.cn/v1`), **AMD Token Factory**, **Cloudflare Workers AI**, OpenAI, Anthropic, or DeepSeek directly from the in-app **Providers** modal.
- **Live AG-UI Multi-Model Council Room**: Run 2–5 models in parallel (independent drafts → anonymized cross-review → chair synthesis) with real-time streaming and mid-discussion user interjection.
- **Glass Theme Studio & Dock Mascots**: 15 open-source themes, lossless wallpaper upload, custom avatars, 5 transparent mascots, and KaTeX/mhchem math rendering.

## Quick Deploy Steps (魔搭创空间部署步骤)

1. Create a new **Docker SDK** Studio on [ModelScope Studios](https://modelscope.cn/studios).
2. Clone your Studio Git repo and copy this repository into it, placing `deploy/modelscope-studio/Dockerfile` at the Studio root (or point Studio build to `deploy/modelscope-studio/Dockerfile` with repo root as build context).
3. Copy the YAML frontmatter at the top of this file into the Studio root `README.md`.
4. (Recommended) Set a custom access token in ModelScope Studio **Secrets / Environment Variables**:
   - `AGY_WEB_TOKEN`: your private login passphrase for the web UI
   - `AGY_STANDALONE_RELAY`: `1`
5. Push to the ModelScope Studio repo — once built, open the Studio URL and add your ModelScope / AMD / OpenAI-compatible API key in **⇄ Relay / 中转站**!
