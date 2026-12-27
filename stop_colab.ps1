param(
    [string]$Session = "gemma4"
)

function Resolve-ColabExe {
    $cmd = Get-Command colab -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $fallback = Join-Path $env:USERPROFILE ".local\bin\colab.exe"
    if (Test-Path $fallback) { return $fallback }
    throw "Could not find colab CLI. Please run: uv tool install google-colab-cli==0.8.1"
}

$colab = Resolve-ColabExe
Write-Host "Stopping Colab session '$Session' to stop compute-unit billing..." -ForegroundColor Yellow
& $colab stop -s $Session
& $colab usage
