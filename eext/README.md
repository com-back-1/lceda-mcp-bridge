# AI 遥控桥接扩展 (lceda-ai-bridge)

本扩展运行在嘉立创 EDA 专业版（浏览器网页版 `https://pro.lceda.cn/editor` 或桌面客户端）内部，通过 WebSocket 连接本地共享桥接中心 `ws://127.0.0.1:18570/ws/eda`，让 **Antigravity** 和 **DeepSeek Harness 桌面端** 同时具备遥控设计能力。

## 安装与启用步骤

1. 在嘉立创 EDA 专业版顶部菜单打开 **设置 -> 扩展 -> 扩展管理器**（或 **高级 -> 扩展管理器**）。
2. 点击 **导入扩展**，选择 `lceda-ai-bridge.eext`。
3. 在扩展列表中找到 **AI 遥控桥接 (Antigravity & DeepSeek)**，勾选 **启用** 并务必勾选 **允许外部交互**（`Allow interaction with external`）。
4. 在顶部菜单点击 **AI 遥控桥接 -> 连接/重连 AI 桥接** 即可建立连接（扩展激活时也会自动尝试连接）。
