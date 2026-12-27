param(
    [string]$Session = "gemma4",
    [string]$Bind = "127.0.0.1",
    [int]$LocalPort = 11434,
    [int]$RemotePort = 11434,
    [string]$Identity = (Join-Path $env:USERPROFILE ".ssh\id_ed25519_colab")
)

$bootstrap = Join-Path $PSScriptRoot "agent_bootstrap.py"

Write-Host "Starting encrypted Colab SSH tunnel -> http://${Bind}:${LocalPort} (session: $Session)" -ForegroundColor Cyan
Write-Host "Press Ctrl+C to close the tunnel (NOTE: run stop_colab.ps1 to stop billing on Colab)." -ForegroundColor Yellow

& uv run --no-project python $bootstrap tunnel -s $Session -i $Identity --bind $Bind --local-port $LocalPort --remote-port $RemotePort
