param(
    [string]$Session = "gemma4",
    [string[]]$GpuPreference = @("A100", "G4", "L4"),
    [string]$Model = "gemma4:31b",
    [int]$LocalPort = 11434,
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
$setupScript = Join-Path $PSScriptRoot "setup_ollama.py"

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
Write-Host ">>> Installing Ollama and pulling model '$Model' on Colab..." -ForegroundColor Cyan
& $colab exec -s $Session --timeout 300 --env "OLLAMA_MODEL=$Model" -f $setupScript
if ($LASTEXITCODE -ne 0) {
    throw "Remote Ollama setup failed (exit code $LASTEXITCODE)."
}

if (-not $NoTunnel) {
    & (Join-Path $PSScriptRoot "start_tunnel.ps1") -Session $Session -LocalPort $LocalPort -RemotePort 11434
}
