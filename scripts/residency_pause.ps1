# Align each block with the disposable editor's recovery cycle. Never change settings.
param(
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{32}$')][string]$RunId,
    [Parameter(Mandatory,ParameterSetName='Full')][ValidateRange(1,4)][int]$Completed,
    [Parameter(Mandatory,ParameterSetName='Pair')][ValidateRange(0,7)][int]$TrialIndex
)
$ErrorActionPreference = 'Stop'
$state = & "$PSScriptRoot/studio-session.ps1" Status -RunId $RunId
if ($state.Owner -ne 'compiler' -or $state.ProcessIds.Count -ne 1 -or
    $state.Place -ne "Benchmark-$RunId.rbxlx" -or $state.ExpiresUtc -le [datetime]::UtcNow) {
    throw 'Expected a single managed Edit process'
}
$studio = Get-Process -Id $state.ProcessIds[0]
$dir = Split-Path $state.Source
$launched = $studio.StartTime.ToUniversalTime()
$logs = @(Get-ChildItem "$env:LOCALAPPDATA/Roblox/logs" -Filter '*_Studio_*.log' -File |
    Where-Object { $_.CreationTimeUtc -ge $launched.AddSeconds(-2) -and
        $_.CreationTimeUtc -le $launched.AddSeconds(30) -and
        (Select-String -Quiet -LiteralPath $_.FullName -SimpleMatch $state.Place) })
if ($logs.Count -ne 1) { throw 'Expected one log for the disposable place' }
if ($PSCmdlet.ParameterSetName -eq 'Pair') {
    if (Select-String -Quiet -LiteralPath $logs[0].FullName -Pattern '\[FLog::DataModelAutoSaver\] (Start auto-save|Auto-saving finished)') {
        throw 'Unexpected autosave during paired trial'
    }
    0 | Out-File "$dir/trial$TrialIndex/saves.txt" -NoClobber
    return
}

# The first three calls wait for a completed save. The final call only checks
# that a fourth save hasn't started. Store just the event times for the report.
$deadline = [datetime]::UtcNow.AddSeconds(210)
$expected = [Math]::Min(3, $Completed)
do {
    if ($studio.HasExited -or [datetime]::UtcNow -ge $state.ExpiresUtc) { throw 'Lease ended' }
    $events = @(Select-String -LiteralPath $logs[0].FullName -Pattern '\[FLog::DataModelAutoSaver\] (Start auto-save|Auto-saving finished in \d+ ms)' |
        ForEach-Object {
            [pscustomobject]@{
                start = $_.Line.TrimEnd().EndsWith('Start auto-save')
                utcMs = [DateTimeOffset]::Parse($_.Line.Split(',')[0]).ToUnixTimeMilliseconds()
            }
        })
    if ($events.Count -gt 2 * $expected) { throw 'Unexpected autosave during a measured block' }
    if ($events.Count -eq 2 * $expected) { break }
    if ($Completed -eq 4 -or [datetime]::UtcNow -ge $deadline) { throw 'No completed autosave in gap' }
    Start-Sleep -Seconds 2
} while ($true)
for ($i = 0; $i -lt $events.Count; $i++) {
    if ($events[$i].start -ne ($i % 2 -eq 0)) { throw 'Unexpected autosave log order' }
}
if ($Completed -lt 4) {
    Start-Sleep -Seconds 5
} else {
    $events | ConvertTo-Json | Out-File "$dir/autosaves.json" -NoClobber -Encoding utf8
}
