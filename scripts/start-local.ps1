[CmdletBinding()]
param(
    [string]$ProxyAddr = $(if ($env:HARBOR_LOCAL_PROXY_ADDR) { $env:HARBOR_LOCAL_PROXY_ADDR } else { "127.0.0.1:18080" }),
    [string]$DataDir = $(if ($env:HARBOR_LOCAL_DATA) { $env:HARBOR_LOCAL_DATA } else { "data-local" }),
    [switch]$OpenBrowser,
    [switch]$NoDemoData,
    [switch]$ResetDemoData
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
# These are the ports used by the Go server and the sidecar itself.
# Only the public local proxy port is configurable.
$MainAddr = "127.0.0.1:1321"
$OAuthAddr = "127.0.0.1:1324"

function Assert-LoopbackEndpoint([string]$Value, [string]$Name) {
    if ($Value -notmatch '^(127\.0\.0\.1|\[::1\]):[0-9]{1,5}$') {
        throw "$Name 必须绑定回环地址（例如 127.0.0.1:18080），当前值：$Value"
    }
}

Assert-LoopbackEndpoint $ProxyAddr "本地代理地址"
Assert-LoopbackEndpoint $MainAddr "主服务地址"
Assert-LoopbackEndpoint $OAuthAddr "OAuth 边车地址"

$DataPath = if ([IO.Path]::IsPathRooted($DataDir)) { $DataDir } else { Join-Path $Root $DataDir }
$LogPath = Join-Path $DataPath "logs"
New-Item -ItemType Directory -Force -Path $LogPath | Out-Null

function Test-FrontendAssets {
    $indexFile = Join-Path $Root "web\dist\index.html"
    if (-not (Test-Path $indexFile)) { return $false }
    $html = Get-Content $indexFile -Raw
    $matches = [regex]::Matches($html, '/assets/[^"'' ]+\.(?:js|css)')
    if ($matches.Count -eq 0) { return $false }
    foreach ($match in $matches) {
        if (-not (Test-Path (Join-Path $Root ("web\dist" + $match.Value)))) { return $false }
    }
    return $true
}

$rebuildMarker = Join-Path $Root "web\dist\.rebuild-required"
if ((Test-Path $rebuildMarker) -or -not (Test-FrontendAssets)) {
    if (-not (Get-Command pnpm -ErrorAction SilentlyContinue)) {
        throw "缺少 pnpm，无法构建 web/dist。请先安装 pnpm，或手动准备前端产物。"
    }
    Write-Host "web/dist 前端产物不完整，使用 pnpm 构建内嵌前端..." -ForegroundColor Yellow
    Push-Location (Join-Path $Root "web")
    try {
        & pnpm run build
        if ($LASTEXITCODE -ne 0) { throw "前端构建失败，退出码：$LASTEXITCODE" }
    } finally {
        Pop-Location
    }
}

if (-not (Get-Command go -ErrorAction SilentlyContinue)) { throw "缺少 go" }
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw "缺少 uv" }

$processes = @()

function Start-ManagedProcess {
    param(
        [string]$FilePath,
        [string[]]$Arguments,
        [string]$Stdout,
        [string]$Stderr,
        [hashtable]$Environment = @{}
    )
    $quotedArguments = @(
        foreach ($argument in $Arguments) {
            if ($argument -match '\s') { '"' + $argument + '"' } else { $argument }
        }
    )
    $startArgs = @{
        FilePath               = $FilePath
        ArgumentList           = $quotedArguments
        WorkingDirectory       = $Root
        RedirectStandardOutput = $Stdout
        RedirectStandardError  = $Stderr
        WindowStyle            = "Hidden"
        PassThru               = $true
    }
    if ($Environment.Count -gt 0) {
        $startArgs.Environment = $Environment
    }
    return Start-Process @startArgs
}

function Stop-ManagedProcess($Process) {
    if ($null -eq $Process) { return }
    try {
        if (-not $Process.HasExited) {
            & taskkill.exe /PID $Process.Id /T /F 2>$null | Out-Null
        }
    } catch {
        # The process may already have exited during cleanup.
    }
}

function Wait-Endpoint([string]$Url, [string]$Name, [int]$TimeoutSeconds = 120) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        foreach ($process in $processes) {
            if ($process.HasExited) {
                throw "$Name 启动失败，进程 $($process.Id) 已退出。请查看 $LogPath"
            }
        }
        try {
            $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
            if ($response.StatusCode -ge 200 -and $response.StatusCode -lt 500) { return }
        } catch {
            # The service is still starting.
        }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    throw "$Name 启动超时：$Url。请查看 $LogPath"
}

try {
    $mainLog = Join-Path $LogPath "harbor.log"
    $mainErr = Join-Path $LogPath "harbor.err.log"
    $oauthLog = Join-Path $LogPath "oauth.log"
    $oauthErr = Join-Path $LogPath "oauth.err.log"
    $proxyLog = Join-Path $LogPath "proxy.log"
    $proxyErr = Join-Path $LogPath "proxy.err.log"

    $main = Start-ManagedProcess "go" @("run", "./cmd/harbor", "-addr", $MainAddr, "-data", $DataPath) $mainLog $mainErr @{
        HARBOR_AUTH_DISABLED = "1"
    }
    $processes += $main

    $oauth = Start-ManagedProcess "uv" @("run", "--with", "curl-cffi", "python", "sidecar/oauth_api.py") $oauthLog $oauthErr @{
        HARBOR_AUTH_DISABLED = "1"
        HARBOR_DB = (Join-Path $DataPath "harbor.db")
    }
    $processes += $oauth

    $proxy = Start-ManagedProcess "uv" @("run", "python", "scripts/harbor-local-proxy.py", "--listen", $ProxyAddr, "--go", $MainAddr, "--oauth", $OAuthAddr) $proxyLog $proxyErr
    $processes += $proxy

    Wait-Endpoint "http://$MainAddr/api/health" "Go 主服务"
    Wait-Endpoint "http://$OAuthAddr/api/oauth/health" "OAuth 边车"
    Wait-Endpoint "http://$ProxyAddr/api/oauth/health" "本地反向代理"

    if (-not $NoDemoData) {
        $seedArgs = @("run", "scripts/seed-demo-data.py", "--db", (Join-Path $DataPath "harbor.db"))
        if ($ResetDemoData) { $seedArgs += "--reset" }
        & uv @seedArgs
        if ($LASTEXITCODE -ne 0) { throw "演示数据种子失败，退出码：$LASTEXITCODE" }
        Write-Host "已加载脱敏演示数据。关闭演示数据请使用 -NoDemoData。" -ForegroundColor Cyan
    }

    $url = "http://$ProxyAddr/"
    Write-Host ""
    Write-Host "Harbor 本地环境已启动" -ForegroundColor Green
    Write-Host "访问地址：$url"
    Write-Host "OAuth 页面：${url}oauth"
    Write-Host "按 Ctrl+C 停止三个本地服务。"
    Write-Host "日志目录：$LogPath"
    if ($OpenBrowser) { Start-Process $url }

    while ($true) {
        foreach ($process in $processes) {
            if ($process.HasExited) {
                throw "本地服务进程 $($process.Id) 已退出，请查看 $LogPath"
            }
        }
        Start-Sleep -Seconds 1
    }
} finally {
    for ($i = $processes.Count - 1; $i -ge 0; $i--) {
        Stop-ManagedProcess $processes[$i]
    }
}
