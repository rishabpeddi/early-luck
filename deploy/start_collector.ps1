# Keeps the early-luck collector running on Windows: restarts it 30 s after any exit.
# Stops only if another collector is already running (exit code 3) or this window is closed.
# Output goes to data\logs\service_out.log.
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$log = Join-Path $repo 'data\logs\service_out.log'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUNBUFFERED = '1'

$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) { $uv = Join-Path $env:USERPROFILE '.local\bin\uv.exe' }

while ($true) {
    "$(Get-Date -Format o) launcher: starting collector" | Out-File -FilePath $log -Append -Encoding utf8
    & $uv run earlyluck collect 2>&1 | Out-File -FilePath $log -Append -Encoding utf8
    $code = $LASTEXITCODE
    "$(Get-Date -Format o) launcher: collector exited with code $code" | Out-File -FilePath $log -Append -Encoding utf8
    if ($code -eq 3) { break }
    Start-Sleep -Seconds 30
}
