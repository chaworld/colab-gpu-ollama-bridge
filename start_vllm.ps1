param(
    [string]$Session = "muse",
    [string[]]$GpuPreference = @("G4", "A100", "L4"),
    [string]$Model = "",
    [string]$ServedName = "muse-glimmer-1.5",
    [int]$LocalPort = 8000,
    [switch]$NoTunnel
)

function Resolve-ColabExe {
    $cmd = Get-Command colab -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $fallback = Join-Path $env:USERPROFILE ".local\bin\colab.exe"
    if (Test-Path $fallback) { return $fallback }
    throw "Could not find colab CLI. Please run: uv tool install google-colab-cli"
}

$colab = Resolve-ColabExe
$setupScript = Join-Path $PSScriptRoot "setup_vllm.py"

$created = $false
foreach ($gpu in $GpuPreference) {
    Write-Host ">>> Requesting Colab GPU: $gpu (session: $Session)..." -ForegroundColor Cyan
    & $colab new -s $Session --gpu $gpu
    if ($LASTEXITCODE -eq 0) {
        Write-Host ">>> Provisioned GPU: $gpu" -ForegroundColor Green
        $created = $true
        break
    }
    Write-Host ">>> GPU $gpu unavailable, trying next..." -ForegroundColor Yellow
}

if (-not $created) {
    throw "Failed to provision any requested GPU: $($GpuPreference -join ', ')"
}

& $colab usage
Write-Host ">>> Deploying vLLM ($ServedName) on Colab..." -ForegroundColor Cyan

$execArgs = @("exec", "-s", $Session, "--timeout", "600", "--env", "VLLM_SERVED_NAME=$ServedName", "--env", "VLLM_PORT=8000")
if ($Model) {
    $execArgs += @("--env", "VLLM_MODEL=$Model")
}
$execArgs += @("-f", $setupScript)

& $colab @execArgs
if ($LASTEXITCODE -ne 0) {
    throw "Remote vLLM setup failed (exit code $LASTEXITCODE)."
}

if (-not $NoTunnel) {
    & (Join-Path $PSScriptRoot "start_tunnel.ps1") -Session $Session -LocalPort $LocalPort -RemotePort 8000
}
