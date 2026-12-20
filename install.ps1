# One-click Windows installer for lceda-mcp-bridge (Antigravity & DeepSeek Harness)
param(
    [switch]$SkipAntigravity,
    [switch]$InstallDshSkill
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvDir = Join-Path $RepoRoot ".venv"
$PyExe = Join-Path $VenvDir "Scripts\python.exe"
$PipExe = Join-Path $VenvDir "Scripts\pip.exe"
$ServerPy = Join-Path $RepoRoot "server.py"
$EextPath = Join-Path $RepoRoot "eext\lceda-ai-bridge.eext"

Write-Host "=== Setting up lceda-mcp-bridge in $RepoRoot ===" -ForegroundColor Cyan

if (-not (Test-Path $PyExe)) {
    Write-Host "[1/4] Creating Python virtual environment..."
    python -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "Failed to create Python venv." }
} else {
    Write-Host "[1/4] Existing .venv found, reusing."
}

Write-Host "[2/4] Installing Python dependencies..."
& $PipExe install mcp starlette uvicorn websockets pillow pyyaml
if ($LASTEXITCODE -ne 0) { throw "pip install failed." }

Write-Host "[3/4] Building EasyEDA Pro extension (.eext)..."
if (Get-Command node -ErrorAction SilentlyContinue) {
    & $PyExe (Join-Path $RepoRoot "eext\build_eext.py")
    if ($LASTEXITCODE -ne 0) { throw "build_eext.py failed." }
} else {
    Write-Warning "Node.js not found; using prebuilt $EextPath"
}

if (-not $SkipAntigravity) {
    Write-Host "[4/4] Installing Antigravity plugin..."
    $AgDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\lceda"
    $AgRules = Join-Path $AgDir "rules"
    $AgSkill = Join-Path $AgDir "skills\lceda"
    New-Item -ItemType Directory -Force -Path $AgRules, $AgSkill | Out-Null

    Copy-Item -Force (Join-Path $RepoRoot "antigravity-plugin\plugin.json") (Join-Path $AgDir "plugin.json")
    (Get-Content (Join-Path $RepoRoot "antigravity-plugin\rules\AGENTS.md") -Raw -Encoding UTF8).Replace("<PATH_TO_LCEDA_MCP>", $RepoRoot) |
        Set-Content (Join-Path $AgRules "AGENTS.md") -Encoding UTF8
    (Get-Content (Join-Path $RepoRoot "antigravity-plugin\skills\lceda\SKILL.md") -Raw -Encoding UTF8).Replace("<PATH_TO_LCEDA_MCP>", $RepoRoot) |
        Set-Content (Join-Path $AgSkill "SKILL.md") -Encoding UTF8

    $McpObj = @{
        mcpServers = @{
            "lceda-mcp" = @{
                command = $PyExe
                args = @($ServerPy)
            }
        }
    }
    $McpObj | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $AgDir "mcp_config.json") -Encoding UTF8
    Write-Host "  Installed Antigravity plugin to $AgDir" -ForegroundColor Green
}

if ($InstallDshSkill) {
    $DshSkillDir = Join-Path $env:USERPROFILE ".dsh\skills\lceda"
    New-Item -ItemType Directory -Force -Path $DshSkillDir | Out-Null
    (Get-Content (Join-Path $RepoRoot "antigravity-plugin\skills\lceda\SKILL.md") -Raw -Encoding UTF8).Replace("<PATH_TO_LCEDA_MCP>", $RepoRoot) |
        Set-Content (Join-Path $DshSkillDir "SKILL.md") -Encoding UTF8
    Write-Host "  Installed DeepSeek Harness skill to $DshSkillDir" -ForegroundColor Green
}

Write-Host ""
Write-Host "=== DeepSeek Harness cordis.patch.yml snippet ===" -ForegroundColor Yellow
Write-Host @"
- insert:
    - id: mcp-lceda
      name: "@deepseek-ai/dsh-mcp-client"
      config:
        serverName: lceda
        transport: stdio
        command: '$PyExe'
        args:
          - '$ServerPy'
        toolCallTimeoutMs: 180000
"@

Write-Host ""
Write-Host "=== Next: Import EasyEDA Pro extension (3 steps) ===" -ForegroundColor Cyan
Write-Host "1. Open https://pro.lceda.cn/editor (or EasyEDA Pro desktop client) and sign in."
Write-Host "2. Menu: 高级/设置 -> 扩展管理器 -> 导入 -> select:"
Write-Host "   $EextPath"
Write-Host "3. Enable the extension and turn ON '允许外部交互' (Allow external interaction)."
