# Script khởi chạy Flask + Prometheus thật + Grafana thật (Portable trong W10/.tools),
# sinh traffic thực tế, kiểm chứng scrape/alert và xuất ảnh PNG Dashboard 4 panel RED.
param(
    [int]$TrafficSeconds = 65,
    [switch]$KeepRunning
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$ToolsDir = Join-Path $RepoRoot "W10\.tools"
$PythonExe = Join-Path $RepoRoot "W10\.venv\Scripts\python.exe"

$PromHome = Get-ChildItem -Path $ToolsDir -Filter "prometheus*" -Directory | Select-Object -First 1
$GrafanaHome = Get-ChildItem -Path $ToolsDir -Filter "grafana*" -Directory | Select-Object -First 1

if (-not $PromHome -or -not $GrafanaHome) {
    throw "Chưa tìm thấy bản giải nén Prometheus hoặc Grafana trong $ToolsDir"
}

$PromExe = Join-Path $PromHome.FullName "prometheus.exe"
$GrafanaExe = Join-Path $GrafanaHome.FullName "bin\grafana.exe"
if (-not (Test-Path $GrafanaExe)) {
    $GrafanaExe = Join-Path $GrafanaHome.FullName "bin\grafana-server.exe"
}

$DashDir = (Resolve-Path (Join-Path $PSScriptRoot "grafana\dashboards")).Path -replace "\\", "/"
$ProvDir = Join-Path $PSScriptRoot "grafana\provisioning"
$DashProvFile = Join-Path $ProvDir "dashboards\provider.yml"
New-Item -ItemType Directory -Force -Path (Split-Path $DashProvFile) | Out-Null

@"
apiVersion: 1

providers:
  - name: "w10-bt3-dashboards"
    orgId: 1
    folder: ""
    type: file
    disableDeletion: false
    editable: true
    options:
      path: "$DashDir"
"@ | Set-Content -Encoding UTF8 -Path $DashProvFile

$PromCfg = Join-Path $PSScriptRoot "prometheus\prometheus.yml"
$PromData = Join-Path $PSScriptRoot "prom_data"
$GrafanaData = Join-Path $PSScriptRoot "grafana_data"
$PngOut = Join-Path $PSScriptRoot "flask_red_dashboard.png"

$FlaskProc = $null
$PromProc = $null
$GrafanaProc = $null

try {
    Write-Host "[1/6] Khởi chạy Flask API (127.0.0.1:8000)..."
    $FlaskProc = Start-Process -FilePath $PythonExe -ArgumentList (Join-Path $PSScriptRoot "app.py") -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru

    Write-Host "[2/6] Khởi chạy Prometheus thật (127.0.0.1:9090)..."
    $PromProc = Start-Process -FilePath $PromExe -ArgumentList "--config.file=`"$PromCfg`"", "--storage.tsdb.path=`"$PromData`"", "--web.listen-address=127.0.0.1:9090" -WorkingDirectory (Join-Path $PSScriptRoot "prometheus") -WindowStyle Hidden -PassThru

    Write-Host "[3/6] Khởi chạy Grafana thật (127.0.0.1:3000)..."
    $env:GF_PATHS_PROVISIONING = $ProvDir
    $env:GF_PATHS_DATA = $GrafanaData
    $env:GF_PATHS_LOGS = Join-Path $GrafanaData "logs"
    $env:GF_PATHS_PLUGINS = Join-Path $GrafanaData "plugins"
    $env:GF_SERVER_HTTP_ADDR = "127.0.0.1"
    $env:GF_SERVER_HTTP_PORT = "3000"
    $env:GF_AUTH_ANONYMOUS_ENABLED = "true"
    $env:GF_AUTH_ANONYMOUS_ORG_ROLE = "Admin"
    $env:GF_USERS_DEFAULT_THEME = "dark"

    $GrafanaArgs = if ($GrafanaExe.EndsWith("grafana.exe")) { @("server", "--homepath", "`"$($GrafanaHome.FullName)`"") } else { @("--homepath", "`"$($GrafanaHome.FullName)`"") }
    $GrafanaProc = Start-Process -FilePath $GrafanaExe -ArgumentList $GrafanaArgs -WorkingDirectory $GrafanaHome.FullName -WindowStyle Hidden -PassThru

    # Đợi cả 3 dịch vụ sẵn sàng
    $AllReady = $false
    for ($i = 0; $i -lt 20; $i++) {
        try {
            $h1 = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8000/health" -TimeoutSec 2
            $h2 = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:9090/-/ready" -TimeoutSec 2
            $h3 = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:3000/api/health" -TimeoutSec 2
            if ($h1.StatusCode -eq 200 -and $h2.StatusCode -eq 200 -and $h3.StatusCode -eq 200) {
                $AllReady = $true
                break
            }
        } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $AllReady) {
        throw "Không kết nối được tới cụm dịch vụ localhost (:8000 / :9090 / :3000)."
    }

    Write-Host "[4/6] Sinh traffic thực tế trong $TrafficSeconds giây để Prometheus scrape chuỗi thời gian..."
    $StopAt = (Get-Date).AddSeconds($TrafficSeconds)
    $ReqCount = 0
    while ((Get-Date) -lt $StopAt) {
        $ReqCount++
        $Delay = if (($ReqCount % 9) -eq 0) { 420 } elseif (($ReqCount % 4) -eq 0) { 140 } else { 25 }
        $Body = "{`"item`":`"book-$ReqCount`",`"delay_ms`":$Delay}"
        $Body | curl.exe -sS -o NUL -X POST "http://127.0.0.1:8000/api/orders" -H "Content-Type: application/json" -d "@-"
        curl.exe -sS -o NUL "http://127.0.0.1:8000/api/orders"
        if (($ReqCount % 10) -eq 0) {
            '{"item":"timeout-order","delay_ms":80}' | curl.exe -sS -o NUL -X POST "http://127.0.0.1:8000/api/orders?fail=1" -H "Content-Type: application/json" -d "@-"
        }
        Start-Sleep -Milliseconds 350
    }

    Write-Host "[5/6] Đối chiếu trạng thái scrape & alert rule trên Prometheus API..."
    $Targets = (Invoke-RestMethod -Uri "http://127.0.0.1:9090/api/v1/targets").data.activeTargets
    foreach ($t in $Targets) {
        Write-Host ("  -> Target job={0}, url={1}, health={2}" -f $t.labels.job, $t.scrapeUrl, $t.health)
    }
    $Rules = (Invoke-RestMethod -Uri "http://127.0.0.1:9090/api/v1/rules").data.groups
    foreach ($g in $Rules) {
        foreach ($r in $g.rules) {
            Write-Host ("  -> AlertRule name={0}, state={1}" -f $r.name, $r.state)
        }
    }

    Write-Host "[6/6] Xuất ảnh PNG Dashboard Grafana (4 panel RED)..."
    $BrowserExe = "C:\Program Files\Google\Chrome\Application\chrome.exe"
    if (-not (Test-Path $BrowserExe)) {
        $BrowserExe = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    }
    $DashUrl = "http://127.0.0.1:3000/d/w10-bt3-red/w10-bt3-flask-api-red-dashboard?orgId=1&from=now-2m&to=now&kiosk"
    & $BrowserExe --headless=new --disable-gpu --no-sandbox --hide-scrollbars --window-size=1680,1080 --virtual-time-budget=15000 --screenshot="$PngOut" "$DashUrl" | Out-Null

    if (Test-Path $PngOut) {
        $SizeKB = [math]::Round((Get-Item $PngOut).Length / 1KB, 1)
        Write-Host "  -> Đã xuất thành công: $PngOut ($SizeKB KB)"
    }

    if ($KeepRunning) {
        Write-Host "`nStack đang chạy! Mở trình duyệt tại:"
        Write-Host "  - Grafana Dashboard: http://127.0.0.1:3000/d/w10-bt3-red"
        Write-Host "  - Prometheus UI:     http://127.0.0.1:9090/alerts"
        Write-Host "Nhấn Enter để dừng toàn bộ dịch vụ..."
        [void][System.Console]::ReadLine()
    }
}
finally {
    if (-not $KeepRunning) {
        foreach ($p in @($GrafanaProc, $PromProc, $FlaskProc)) {
            if ($null -ne $p) {
                Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
            }
        }
    }
}
