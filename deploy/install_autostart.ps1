# Starts the collector automatically (hidden) every time you log in to Windows, and starts it now.
# Undo with deploy\uninstall_autostart.ps1.
$name = 'early-luck collector'
$repo = Split-Path -Parent $PSScriptRoot
$script = Join-Path $PSScriptRoot 'start_collector.ps1'
$argLine = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $script + '"'

try {
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $argLine -WorkingDirectory $repo
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
        -Description 'early-luck live prop collector (research only)' -Force -ErrorAction Stop | Out-Null
    Start-ScheduledTask -TaskName $name -ErrorAction Stop
    Write-Output "Installed Task Scheduler task '$name' and started it."
}
catch {
    Write-Output "Task Scheduler refused ($($_.Exception.Message)); using the Startup folder instead."
    $startup = [Environment]::GetFolderPath('Startup')
    $cmd = Join-Path $startup 'early-luck-collector.cmd'
    "@echo off`r`nstart `"`" /min powershell.exe $argLine`r`n" | Out-File -FilePath $cmd -Encoding ascii
    Start-Process powershell.exe -ArgumentList $argLine -WindowStyle Hidden
    Write-Output "Installed $cmd and started the collector."
}
