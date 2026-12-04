# 渐进式重构 - 阶段0基线记录（2026-12-03）

## 测试基线
- 执行环境：`/opt/agy-py-venv/bin/python3 -m pytest -q`
- 结果：1269 passed, 264 skipped, 2 failed, 32 subtests passed（耗时 80.38s）
- 2 个失败均为**迁移前既有**，非本次摸底操作引入（单独重跑结果一致，非 flaky）：
  1. `tests/test_experience_audit_fixes.py::TestExperienceAuditFixes::test_historical_image_reattached_for_recent_turn_and_session_mutex`
     - 原因：`server.py:8284` 处 `NameError`。需在阶段1拆分涉及该行附近符号时重点核查，不在阶段0修复。
  2. `tests/test_transient_502_retry.py::TestTransient502Retry::test_partial_text_stream_incomplete_auto_stitches_without_error`
     - 原因：分段重试拼接时出现重复文本（业务逻辑 bug，非测试环境问题）。
- **验收标准**：后续每阶段拆分后，失败集合不应扩大（允许这 2 个继续失败，不要求本次重构顺带修复）。

## 敏感数据边界确认
- 运行态状态目录：`resolve_state_dir()` 默认 `~/.antigravity-web`（即 `/root/.antigravity-web`），**不在** `/srv/antigravity-web` 仓库树内。
- 该目录下含真实敏感文件：`providers.json`（中转站 API Key）、`token.txt`、`transcripts.db`、`history.json`、`compress.json`、`agy_slots.json` 等，git 初始化不会追踪到它们。
- 仓库树内发现的 3 个 json（`operation_permissions.json`、`static/manifest.json`、`static/live-arena.json`）均不含真实凭据，可正常纳入版本控制；`operation_permissions.json` 内容涉及权限策略声明，建议后续单独review其安全含义，与本次重构无关。

## 资产引用核实（已纠偏）
- `static/studio/studio-ui.js`、`static/studio/studio.css`：**非死代码，属线上现役核心文件**（实测证据：`index.html:16`、`index.html:8243`、`server.py:77`、`server.py:108-109`，且由 `tests/test_studio_dual_edition.py` 守护），**严禁删改路径**。
- 后续外提 `index.html` L24–551 的 527 行内联 `<style>` 时，统一命名为 `static/base.css`，并严格放在 `static/studio/studio.css` 之后加载，保证级联覆盖顺序 100% 不变。

## 本次已处理
- 历史手工备份 `index.html.bak-xiaoguo`、`index_classic.html.bak-xiaoguo`、`server.py.bak-xiaoguo` 已移出仓库目录至 `/srv/antigravity-workspace/_pre_refactor_backups_20261203/`，不再污染运行目录。
- 新增 `.gitignore`，覆盖缓存/备份/数据库/凭据命名安全网。
