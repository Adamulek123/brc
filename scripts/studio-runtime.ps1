param([string]$root)

if (!$root) {
    $repo = Split-Path $PSScriptRoot
    $gitDir = git -C $repo rev-parse --path-format=absolute --git-common-dir
    if (!$gitDir) { throw 'Cannot locate shared run directory.' }
    $root = Join-Path (Split-Path $gitDir) '.local/StudioRuns'
}
$placePattern = "$placeKind-{0}.rbxlx"
$processNames = @('RobloxStudioBeta.exe', 'RobloxPlayerBeta.exe')
$sessionId = (Get-Process -Id $PID).SessionId

function Get-OwnedProcesses($Run, $Processes) {
    # A unique launch path proves ownership. Previously observed children survive a parent exit.
    $place = Join-Path (Join-Path $root $Run.Id) ($placePattern -f $Run.Id)
    $pathPattern = [regex]::Escape($place)
    $launchPattern = '(?:^|\s)-localPlaceFile\s+(?:"{0}"|{0})(?=\s|$)' -f $pathPattern
    $owned = @{}
    $observed = @{}
    foreach ($identity in $Run.Observed) { $observed[[int]$identity.Id] = $identity.Start }
    foreach ($process in $Processes) {
        if (!$process.CreationDate) { continue }
        $id = [int]$process.ProcessId
        $start = $process.CreationDate.ToUniversalTime().Ticks
        $launch = ($process.Name -eq 'RobloxStudioBeta.exe' -and
            $process.CommandLine -match $launchPattern -and
            (!$Run.LaunchPid -or ($Run.LaunchPid -eq $id -and [math]::Abs($Run.LaunchTicks - $start) -lt 10)))
        if ($launch -or ($observed.ContainsKey($id) -and $observed[$id] -eq $start)) {
            $owned[$id] = $process
        }
    }
    do {
        $added = $false
        foreach ($process in $Processes) {
            $id = [int]$process.ProcessId
            $parentId = [int]$process.ParentProcessId
            if ($process.CreationDate -and !$owned.ContainsKey($id) -and $owned.ContainsKey($parentId) -and
                $process.CreationDate -ge $owned[$parentId].CreationDate) {
                $owned[$id] = $process
                $added = $true
            }
        }
    } while ($added)
    foreach ($process in $owned.Values) {
        if ($process.Name -in $processNames) { $process }
    }
}


function Save-Run($record, $run) {
    $run | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath "$record.tmp" -Encoding utf8
    [IO.File]::Move("$record.tmp", $record, $true)
}

function Invoke-SessionAction {
    $records = @(Get-ChildItem -LiteralPath $root -Directory | Where-Object Name -Match '^[a-f0-9]{32}$' |
        ForEach-Object { Join-Path $_.FullName 'run.json' } | Where-Object { Test-Path -LiteralPath $_ })
    if ($Action -eq 'Start') {
        if ($records.Count -and !$Parallel) { throw 'Studio slot occupied. Check Status, wait or use -Parallel for intentional isolation.' }
        . $prepare
        $versions = Join-Path $env:LOCALAPPDATA 'Roblox/Versions'
        $exe = Get-ChildItem -LiteralPath $versions -Filter RobloxStudioBeta.exe -File -Recurse |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
        if (!$exe) { throw 'An installed Roblox Studio was not found.' }

        $RunId = [guid]::NewGuid().ToString('N')
        $directory = Join-Path $root $RunId
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
        $name = $placePattern -f $RunId
        $copy = Join-Path $directory $name
        Copy-Item -LiteralPath $place -Destination $copy
        $run = @{
            Id = $RunId
            Kind = $placeKind
            Owner = if ($Owner) { $Owner } else { Split-Path $repo -Leaf }
            Head = $manifest.head
            BuildHash = $manifest.sha256
            WindowsSession = $sessionId
            Observed = @()
            Source = $place
            StudioVersion = (Get-Item $exe).VersionInfo.FileVersion
            LeaseMinutes = $LeaseMinutes
            ExpiresUtc = [datetime]::UtcNow.AddMinutes($LeaseMinutes).Ticks
        }

        $record = Join-Path $directory 'run.json'
        Save-Run $record $run
        try {
            $watch = Start-Process -FilePath "$PSHOME/pwsh.exe" -WindowStyle Hidden -PassThru -ArgumentList @(
                '-NoProfile','-File',('"{0}"' -f $entry),'Watch','-RunId',$RunId)
            if ($Visual) {
                # A sleeping display can leave Studio's camera at 1x1 with no render steps.
                if (-not ('HollowPlaytestDisplay' -as [type])) {
                    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class HollowPlaytestDisplay {
    [DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr wp, IntPtr lp);
}
'@
                }
                [void][HollowPlaytestDisplay]::SetThreadExecutionState(2)
                [void][HollowPlaytestDisplay]::PostMessage([IntPtr]0xffff, 0x112, [IntPtr]0xf170, [IntPtr](-1))
            }
            # Hidden Studio can advance Luau and record the HUD over a blank 3D viewport.
            $style = if ($Visual) { 'Maximized' } else { 'Hidden' }
            $studio = Start-Process -PassThru -FilePath $exe -ArgumentList '-task', 'EditFile', '-localPlaceFile', ('"{0}"' -f $copy) -WindowStyle $style
            $run.LaunchPid = $studio.Id
            $run.LaunchTicks = $studio.StartTime.ToUniversalTime().Ticks
            Save-Run $record $run
            if ($watch.HasExited) { throw 'Lease watcher failed.' }
            if ($Visual) {
                # Studio can restore a minimized layout even on a visible launch.
                $deadline = (Get-Date).AddSeconds(30)
                while (!$studio.HasExited -and (Get-Date) -lt $deadline) {
                    $studio.Refresh()
                    if ($studio.MainWindowTitle.Contains($name)) {
                        if ([HollowPlaytestDisplay]::IsIconic($studio.MainWindowHandle)) {
                            [void][HollowPlaytestDisplay]::ShowWindowAsync($studio.MainWindowHandle,9)
                        }
                        break
                    }
                    Start-Sleep -Milliseconds 250
                }
            }

        } catch {
            $Action = 'Stop'
            Invoke-SessionAction | Out-Null
            throw
        }
        [pscustomobject]@{
            RunId = $RunId
            Owner = $run.Owner
            Head = $run.Head
            Dirty = $null # Preserve the Start response. Build-time checkout state is unknown.
            BuildHash = $run.BuildHash
            Place = $name
            ExpiresUtc = [datetime]::new($run.ExpiresUtc, 'Utc')
        }
        return
    }

    if ($RunId) {
        $records = @(Join-Path $root "$RunId/run.json")
        if (!(Test-Path -LiteralPath $records[0])) {
            if ($Action -eq 'Watch' -or $placeKind -eq 'ClientProbe') { return }
            throw "Unknown Studio run $RunId"
        }
    }
    foreach ($record in $records) {
        $run = Get-Content -LiteralPath $record -Raw | ConvertFrom-Json
        # Older registrations predate Kind. Both launchers recorded the original place path.
        $kind = $run.Kind
        if (!$kind -and [IO.Path]::GetFileName($run.Source) -eq "$placeKind.rbxlx") { $kind = $placeKind }
        if ($kind -ne $placeKind) {
            if ($RunId) { throw "Wrong Studio place kind for $RunId" }
            continue
        }
        if ($placeKind -eq 'ClientProbe' -and $run.Owner -ne $Owner) { throw 'Wrong owner' }
        if ($run.WindowsSession -ne $sessionId -or $run.Id -ne (Split-Path (Split-Path $record) -Leaf)) {
            throw 'Mismatched Studio session or directory'
        }
        if ($Action -in 'Watch','Reap') {
            if (!$run.ExpiresUtc) { continue } # Never adopt legacy runs
            if ($run.ExpiresUtc -gt [datetime]::UtcNow.Ticks) {
                if ($Action -eq 'Watch') { return $true }
                continue
            }
        }
        if ($Action -eq 'Renew') {
            if (!$run.ExpiresUtc) { throw 'Legacy sessions require explicit Stop.' }
            $run.ExpiresUtc = [datetime]::UtcNow.AddMinutes($run.LeaseMinutes).Ticks
            Save-Run $record $run
            return
        }
        $processes = @(Get-CimInstance Win32_Process -Filter "SessionId = $sessionId AND (Name='RobloxStudioBeta.exe' OR Name='RobloxPlayerBeta.exe')")
        $owned = @(Get-OwnedProcesses $run $processes)
        $run.Observed = @($owned | ForEach-Object {
            @{ Id = [int]$_.ProcessId; Start = $_.CreationDate.ToUniversalTime().Ticks }
        })
        Save-Run $record $run
        if ($Action -in 'Stop','Reap','Watch') {
            foreach ($editor in ($owned | Where-Object Name -eq 'RobloxStudioBeta.exe')) {
                $title = (Get-Process -Id $editor.ProcessId -ErrorAction SilentlyContinue).MainWindowTitle
                if ($title -and $title -ne 'Roblox Studio' -and !$title.Contains(($placePattern -f $run.Id))) {
                    throw 'Studio window changed. Inspect manually before cleanup.'
                }
            }
            # Stop children first and recheck identity in case a process has already exited.
            foreach ($process in ($owned | Sort-Object CreationDate -Descending)) {
                $id = [int]$process.ProcessId
                $current = Get-Process -Id $id -ErrorAction SilentlyContinue
                if (!$current) { continue }
                try {
                    # Keep the OS handle open through the identity check and termination.
                    $handle = $current.SafeHandle
                    if ($handle.IsInvalid -or $current.HasExited) { continue }
                    $difference = $current.StartTime.ToUniversalTime().Ticks - $process.CreationDate.ToUniversalTime().Ticks
                    # CIM timestamps have microsecond precision, whereas StartTime uses 100 ns ticks.
                    if ([math]::Abs($difference) -ge 10 -or "$($current.ProcessName).exe" -ne $process.Name) { continue }
                    $current.Kill()
                    [void]$current.WaitForExit(5000)
                } catch {
                    if (Get-Process -Id $id -ErrorAction SilentlyContinue) { throw }
                } finally {
                    $current.Dispose()
                }
            }
            $deadline = (Get-Date).AddSeconds(5)
            do {
                $live = @(Get-CimInstance Win32_Process -Filter "SessionId = $sessionId AND (Name='RobloxStudioBeta.exe' OR Name='RobloxPlayerBeta.exe')")
                $owned = @(Get-OwnedProcesses $run $live)
                if ($owned.Count) { Start-Sleep -Milliseconds 200 }
            } while ($owned.Count -and (Get-Date) -lt $deadline)
            if ($owned.Count) { throw "Studio run $($run.Id) still has owned processes. Inspect Status and retry Stop." }
            $place = Join-Path (Split-Path $record) ($placePattern -f $run.Id)
            foreach ($file in @("$place.lock", $place, $record)) {
                if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
            }
            $directory = Split-Path $record
            if (!(Get-ChildItem -LiteralPath $directory -Force)) { Remove-Item -LiteralPath $directory }
        }
        if ($Action -eq "Watch") { return }
        [pscustomobject]@{
            RunId = $run.Id
            Owner = $run.Owner
            Head = $run.Head
            Place = ($placePattern -f $run.Id)
            BuildHash = $run.BuildHash
            Source = $run.Source
            StudioVersion = ($run.StudioVersion -replace ', *','.')
            ExpiresUtc = if ($run.ExpiresUtc) { [datetime]::new($run.ExpiresUtc, "Utc") }
            ProcessIds = @($owned | ForEach-Object ProcessId)
            WorkingSetMiB = [math]::Round(($owned | Measure-Object WorkingSetSize -Sum).Sum / 1MB)
        }
    }
}

if ($placeKind -eq 'ClientProbe' -and $Action -ne 'Start' -and !$RunId) { throw 'Require exact client RunId' }
if ($Action -in 'Stop','Watch','Renew' -and !$RunId) { throw 'An exact RunId is required.' }
[void][IO.Directory]::CreateDirectory($root)
# All worktrees share the same lock. Windows releases the file handle on process exit.
do {
    $deadline = [datetime]::UtcNow.AddSeconds(90)
    while ($true) {
        try {
            $lock = [IO.File]::Open((Join-Path $root 'session.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
            break
        } catch [IO.IOException] {
            if ([datetime]::UtcNow -gt $deadline) { throw }
            Start-Sleep -Milliseconds 250
        }
    }
    try {
        if ($Action -ne 'Watch') { Invoke-SessionAction; break }
        $active = Invoke-SessionAction
    } finally { $lock.Dispose() }
    if (!$active) { break }
    Start-Sleep -Seconds 30
} while ($true)
