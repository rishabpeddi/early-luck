# Restarts the auto-started collector (e.g. after pulling new code).
$name = 'early-luck collector'
Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
# Stopping the task ends the launcher; also end the collector process it started, which holds the lock.
Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='uv.exe' OR Name='earlyluck.exe'" |
    Where-Object { $_.CommandLine -match 'earlyluck' -and $_.CommandLine -match 'collect' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3
Start-ScheduledTask -TaskName $name
Write-Output "Restarted '$name'."
