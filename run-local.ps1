# Run the bot + dashboard on your own Windows PC (needed for BROKER=mt5).
#   powershell -ExecutionPolicy Bypass -File .\run-local.ps1            # bot + dashboard
#   powershell -ExecutionPolicy Bypass -File .\run-local.ps1 -Demo      # dashboard with FAKE data only
#   powershell -ExecutionPolicy Bypass -File .\run-local.ps1 -Backtest  # download history + backtest
param([switch]$Demo, [switch]$Backtest)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path .venv)) {
    Write-Host "==> Creating virtual environment (.venv)"
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv .venv } else { python -m venv .venv }
    if (-not (Test-Path .\.venv\Scripts\python.exe)) { throw "Python not found: install Python 3.11+ from python.org (tick 'Add to PATH')" }
    .\.venv\Scripts\python.exe -m pip install --upgrade pip | Out-Null
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
}
$py = ".\.venv\Scripts\python.exe"

# load .env into this process (KEY=VALUE, # comments ignored)
if (Test-Path .env) {
    Get-Content .env | Where-Object { $_ -match '^\s*[^#\s][^=]*=' } | ForEach-Object {
        $k, $v = $_ -split '=', 2
        [Environment]::SetEnvironmentVariable($k.Trim(), $v.Trim(), "Process")
    }
} elseif (-not $Demo) { throw "No .env found: copy .env.example to .env and edit it (BROKER, MT5_SYMBOL ...)" }

if ($Demo) {
    $env:DATA_DIR = (Join-Path $PSScriptRoot "demo-data")
    & $py -m bot.demo
    Write-Host "==> Dashboard (FAKE data): http://localhost:8080   (Ctrl+C to stop)"
    Start-Process "http://localhost:8080"
    & $py -m bot.dashboard
    exit
}

$env:DATA_DIR = (Join-Path $PSScriptRoot "data")
New-Item -ItemType Directory -Force -Path $env:DATA_DIR | Out-Null

if ($Backtest) {
    # Compare both strategies on the same broker data. Delete the CSVs to download fresh history.
    $h1  = Join-Path $env:DATA_DIR "xau_h1.csv"
    $m15 = Join-Path $env:DATA_DIR "xau_m15.csv"
    if (-not (Test-Path $h1))  { & $py -m bot.backtest fetch --since 2018-01-01 --granularity H1  --out $h1 }
    if (-not (Test-Path $m15)) { & $py -m bot.backtest fetch --since 2018-01-01 --granularity M15 --out $m15 }
    $common = @("--nav", "2000", "--risk", "0.5", "--spread", "0.40")
    Write-Host "`n================ EMA + ADX (H1) ================"
    & $py -m bot.backtest run --csv $h1 --strategy ema @common
    Write-Host "`n================ AMD (M15) ================"
    & $py -m bot.backtest run --csv $m15 --strategy amd @common
    Write-Host "`n================ AMD + FVG (M15) ================"
    & $py -m bot.backtest run --csv $m15 --strategy amd --amd-require-fvg true @common
    exit
}

Write-Host "==> Starting dashboard in a new window: http://localhost:8080"
$env:DASHBOARD_HOST = "127.0.0.1"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "`$env:DATA_DIR='$env:DATA_DIR'; `$env:DASHBOARD_HOST='127.0.0.1'; & '$PSScriptRoot\.venv\Scripts\python.exe' -m bot.dashboard" -WorkingDirectory $PSScriptRoot
Start-Sleep 2
Start-Process "http://localhost:8080"

if ($env:BROKER -eq "mt5") { Write-Host "==> BROKER=mt5: keep the MT5 terminal open, logged in, with Algo Trading ON" }
Write-Host "==> Starting bot (Ctrl+C to stop). Open trades keep their SL/TP at the broker."
& $py -m bot.main
