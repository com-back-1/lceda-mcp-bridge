# dsh-plugin-lceda

DeepSeek Harness bundle patch for EasyEDA Pro (嘉立创 EDA 专业版) automation via `lceda-mcp`.

Once applied to `~/.dsh/profiles/desktop/cordis.patch.yml` or `~/.dsh/profiles/web/cordis.patch.yml`, DeepSeek Harness exposes all 34 tools under the `mcp__lceda__*` namespace and shares the local WebSocket Bridge Hub (`127.0.0.1:18570`) concurrently with Antigravity.
