# 游戏截图同步 + 可选推送脚本
param(
    [switch]$Push,
    [string]$Message = ""
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$python = "D:\windowsconda\envs\apsk\python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}

Write-Host "==> 正在扫描各盘新截图并生成 WebP..." -ForegroundColor Cyan
& $python "$PSScriptRoot\scripts\sync_screenshots.py"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($Push) {
    git add -A
    $status = git status --porcelain
    if (-not $status) {
        Write-Host "==> 没有检测到新的变化，跳过提交。" -ForegroundColor Green
        exit 0
    }
    if (-not $Message) {
        $Message = "Update screenshots ($(Get-Date -Format 'yyyy-MM-dd'))"
    }
    git commit -m $Message
    git push origin main
    Write-Host "==> 已推送到 GitHub！Pages 将在 1 分钟左右自动更新。" -ForegroundColor Green
} else {
    Write-Host "==> 本地更新完成。如需同时提交并推送到 GitHub，请加参数 -Push" -ForegroundColor Yellow
}
