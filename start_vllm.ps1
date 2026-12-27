param(
    [string]$Session = "muse",
    [string[]]$GpuPreference = @("G4", "A100", "L4"),
    [string]$Model = "",
    [string]$ServedName = "muse-glimmer-1.5",
    [int]$LocalPort = 8000,
    [switch]$NoTunnel
)

$bootstrap = Join-Path $PSScriptRoot "agent_bootstrap.py"
$provArgs = @("provision", "-s", $Session, "--backend", "vllm", "--gpus", ($GpuPreference -join ","), "--served-name", $ServedName)
if ($Model) { $provArgs += @("--model", $Model) }
& uv run --no-project python $bootstrap @provArgs
if ($LASTEXITCODE -ne 0) { throw "Colab vLLM setup failed (exit code $LASTEXITCODE)." }

if (-not $NoTunnel) {
    & (Join-Path $PSScriptRoot "start_tunnel.ps1") -Session $Session -LocalPort $LocalPort -RemotePort 8000
}
