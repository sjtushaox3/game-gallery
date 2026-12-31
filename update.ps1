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
    if ($status) {
        if (-not $Message) {
            $Message = "Update screenshots ($(Get-Date -Format 'yyyy-MM-dd'))"
        }
        git commit -m $Message
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } else {
        Write-Host "==> 没有检测到新的文件变化，将尝试推送已有本地提交..." -ForegroundColor Yellow
    }

    # 自动读取 Windows 系统代理（若已开启），避免 git 直连 GitHub 超时
    $gitProxyArgs = @()
    $inet = Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' -ErrorAction SilentlyContinue
    if ($inet -and $inet.ProxyEnable -eq 1 -and $inet.ProxyServer) {
        $proxyUrl = $inet.ProxyServer
        if ($proxyUrl -notmatch '^https?://') { $proxyUrl = "http://$proxyUrl" }
        Write-Host "==> 检测到系统代理：$proxyUrl" -ForegroundColor DarkGray
        $gitProxyArgs = @('-c', "http.proxy=$proxyUrl", '-c', "https.proxy=$proxyUrl", '-c', 'http.version=HTTP/1.1')
    }

    git @gitProxyArgs push -u origin main
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Write-Host "==> 已推送到 GitHub！Pages 将在 1 分钟左右自动更新。" -ForegroundColor Green
} else {
    Write-Host "==> 本地更新完成。如需同时提交并推送到 GitHub，请加参数 -Push" -ForegroundColor Yellow
}
