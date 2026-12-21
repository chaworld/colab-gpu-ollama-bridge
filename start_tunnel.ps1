param(
    [string]$Session = "gemma4",
    [string]$Bind = "127.0.0.1",
    [int]$LocalPort = 11434,
    [int]$RemotePort = 11434,
    [string]$Identity = (Join-Path $env:USERPROFILE ".ssh\id_ed25519_colab")
)

function Resolve-ColabVenvPython {
    $candidates = @(
        (Join-Path $env:APPDATA "uv\tools\google-colab-cli\Scripts\python.exe"),
        (Join-Path $env:LOCALAPPDATA "uv\tools\google-colab-cli\Scripts\python.exe")
    )
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        $uvToolDir = (& uv tool dir 2>$null | Select-Object -First 1)
        if ($uvToolDir) {
            $candidates = @((Join-Path $uvToolDir "google-colab-cli\Scripts\python.exe")) + $candidates
        }
    }
    foreach ($p in $candidates) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    throw "Could not find google-colab-cli Python venv. Please run: uv tool install google-colab-cli"
}

$py = Resolve-ColabVenvPython
$script = Join-Path $PSScriptRoot "colab_ssh_bridge.py"

Write-Host "Starting encrypted Colab SSH tunnel -> http://${Bind}:${LocalPort} (session: $Session)" -ForegroundColor Cyan
Write-Host "Press Ctrl+C to close the tunnel (NOTE: run stop_colab.ps1 to stop billing on Colab)." -ForegroundColor Yellow

& $py $script -s $Session -i $Identity --bind $Bind --local-port $LocalPort --remote-port $RemotePort
