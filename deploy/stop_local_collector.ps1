# Retires the laptop collector (e.g. after moving to a cloud server): removes auto-start and ends any running copy.
& (Join-Path $PSScriptRoot 'uninstall_autostart.ps1')
$procs = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='uv.exe' OR Name='earlyluck.exe' OR Name='powershell.exe'" |
    Where-Object { $_.CommandLine -match 'earlyluck collect' -or $_.CommandLine -match 'start_collector\.ps1' }
foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
Write-Output "Stopped $(@($procs).Count) collector process(es)."
