param(
    [string]$Session = "gemma4",
    [string[]]$GpuPreference = @("A100", "G4", "L4"),
    [string]$Model = "gemma4:31b",
    [int]$LocalPort = 11434,
    [switch]$NoTunnel
)

$bootstrap = Join-Path $PSScriptRoot "agent_bootstrap.py"
& uv run --no-project python $bootstrap provision -s $Session --backend ollama --gpus ($GpuPreference -join ",") --model $Model
if ($LASTEXITCODE -ne 0) { throw "Colab Ollama setup failed (exit code $LASTEXITCODE)." }

if (-not $NoTunnel) {
    & (Join-Path $PSScriptRoot "start_tunnel.ps1") -Session $Session -LocalPort $LocalPort -RemotePort 11434
}
