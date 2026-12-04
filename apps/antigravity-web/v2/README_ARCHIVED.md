# `v2/` 目录定位说明（已正式封存 Web/前端平行壳）

经三方架构评审（Gemini 4 Neon High × Gemini 4 Carbon 4c × AWS Quick Smart）收敛决策：

1. **已封存（不再作为独立服务并行维护）**：
   - `v2/app/`（Starlette 平行 HTTP 壳）
   - `v2/web/`（Preact 裸壳前端）
   - `v2/runtimes/`（平行运行时封装）
   - 原因：安卓 1.4GB 容器下维护两套并行 Web 壳会导致功能割裂与认知漂移；现役 `4099` 端口的 `server.py` + Studio `index.html` 已承载全部 58 个 API 与完整工作台能力。

2. **现役后端零件库（持续维护、供主线按需调用）**：
   - `v2/engine/micro_gates.py`：`<30ms` 写入前原子语法门禁 + 跨文件符号变更预警
   - `v2/engine/notify.py`：A1 锁屏安全推送（脱敏 + POST-only 审批链接）
   - `v2/engine/timetravel.py`：Shadow Git 零污染快照工具（按需调用）
   - `v2/ledger/handoff.py`：高低水位 `Stale-Read Elision` 过期读取折叠
   - SQLite WAL 持久层已手术式落地至主线根目录 `transcript_db.py`。
