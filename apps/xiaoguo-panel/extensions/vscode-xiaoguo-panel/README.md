# Xiaoguo TPS Panel — Antigravity Desktop / VS Code IDE Extension

在 **Antigravity Desktop / IDE（及 VS Code 兼容编辑器）** 中零入侵接入原生入口：

- 左侧活动栏图标（**Xiaoguo TPS** 侧边栏面板）
- 右下角状态栏按钮（**`$(pulse) TPS 看板`**），一点直接在编辑器分栏标签页打开全套 5 Tab 看板
- 自动拉起本机 `127.0.0.1:8787` 看板服务（`--allow-ide-webview`），不修改 `app.asar`、不破坏客户端签名

## 安装方式

1. 本地直接链接测试（假设位于本仓库根目录）：
   ```bash
   ln -s "$(pwd)/extensions/vscode-xiaoguo-panel" "$HOME/.antigravity/extensions/xiaoguo-tps-panel"
   ```
   （若 `xiaoguo-panel` 源码不在同级上两层目录，请在 IDE 设置中填写 `xiaoguoPanel.cliPath` 指向 `bin/xiaoguo-panel.mjs`）
2. 打包分发 `.vsix`：
   ```bash
   cd extensions/vscode-xiaoguo-panel && npx @vscode/vsce package
   ```
