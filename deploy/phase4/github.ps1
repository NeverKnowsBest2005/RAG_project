param([switch]$Stop)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot/../..").Path
$dir = Join-Path $root 'data/github-bridge'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$script = Join-Path $PSScriptRoot 'github_bridge.py'
$running = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object {
    $_.CommandLine -and $_.CommandLine.Contains($script) -and $_.CommandLine.Contains('--watch')
}
if ($Stop) {
    foreach ($worker in $running) { Stop-Process -Id $worker.ProcessId }
    return
}
if ($running) { Write-Output 'GitHub bridge already running'; return }
$python = (Get-Command python.exe).Source
& $python $script
if ($LASTEXITCODE -ne 0) { throw 'GitHub preflight failed' }
$worker = Start-Process -FilePath $python -ArgumentList @('-u', ('"' + $script + '"'), '--watch', '--publish') -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput "$dir/bridge.log" -RedirectStandardError "$dir/error.log"
Write-Output "GitHub bridge PID $($worker.Id)"
