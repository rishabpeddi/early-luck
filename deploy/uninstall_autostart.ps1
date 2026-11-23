# Removes the auto-start (both kinds). Does not stop a collector that is already running:
# to stop that, end the hidden "powershell" process in Task Manager or restart Windows.
$name = 'early-luck collector'
if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Output "Removed Task Scheduler task '$name' (and stopped it)."
}
$cmd = Join-Path ([Environment]::GetFolderPath('Startup')) 'early-luck-collector.cmd'
if (Test-Path $cmd) { Remove-Item $cmd; Write-Output "Removed $cmd." }
