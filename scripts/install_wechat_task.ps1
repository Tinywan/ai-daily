param(
    [string]$TaskName = 'TinywanAIDailyWeChat',
    [string]$At = '08:00',
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'

if ($Uninstall) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($null -eq $existing) {
        Write-Host "Scheduled task '$TaskName' does not exist."
        exit 0
    }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Unregistered scheduled task '$TaskName'."
    exit 0
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$ScriptPath = Join-Path $RepoRoot 'scripts\send_wechat_docker.py'
$Pythonw = Join-Path $RepoRoot '.venv\Scripts\pythonw.exe'
$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'

if (Test-Path $Pythonw) {
    $Exe = $Pythonw
} elseif (Test-Path $Python) {
    $Exe = $Python
} else {
    Write-Error "Virtual environment Python not found under '$RepoRoot\.venv\Scripts\'. Create venv and install requirements first."
    exit 1
}

if (-not (Test-Path $ScriptPath)) {
    Write-Error "Target script not found: '$ScriptPath'."
    exit 1
}

$Action = New-ScheduledTaskAction -Execute $Exe -Argument $ScriptPath -WorkingDirectory $RepoRoot
$Trigger = New-ScheduledTaskTrigger -Daily -At $At
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
$Description = "Daily $At push AI daily report to fixed WeChat groups via wechat-selkies container"

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description $Description `
    -Force | Out-Null

$Task = Get-ScheduledTask -TaskName $TaskName
$Info = Get-ScheduledTaskInfo -TaskName $TaskName

Write-Host "Registered scheduled task '$TaskName' successfully."
Write-Host "  Execute:     $Exe"
Write-Host "  Script:      $ScriptPath"
Write-Host "  WorkingDir:  $RepoRoot"
Write-Host "  DailyAt:     $At"
Write-Host "  State:       $($Task.State)"
Write-Host "  NextRunTime: $($Info.NextRunTime)"
