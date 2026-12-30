# Private helpers for studio-runtime.ps1. The caller holds session.lock.
function Get-OwnedProcesses($Run, $Processes) {
    $place = Join-Path (Join-Path $root $Run.Id) ($placePattern -f $Run.Id)
    $launchPattern = '(?:^|\s)-localPlaceFile\s+(?:"{0}"|{0})(?=\s|$)' -f [regex]::Escape($place)
    $owned = @{}
    $observed = @{}
    foreach ($identity in $Run.Observed) { $observed[[int]$identity.Id] = $identity }
    $eligible = foreach ($process in $Processes) {
        if ($process.Name -notin $processNames) { continue }
        if ($null -ne $process.SessionId -and $process.SessionId -ne $sessionId) { continue }
        $id = [int]$process.ProcessId
        if (!$process.CreationDate) {
            # A partial CIM sample must not erase the last proof of a detached client.
            if ($observed.ContainsKey($id) -or $Run.LaunchPid -eq $id) {
                throw 'Cannot verify registered process creation time. Retry Status before cleanup.'
            }
            continue
        }
        $start = $process.CreationDate.ToUniversalTime().Ticks
        $seen = $observed[$id]
        $known = $seen -and $seen.Start -eq $start -and (!$seen.Name -or $seen.Name -eq $process.Name)
        $editor = $process.Name -eq 'RobloxStudioBeta.exe'
        $launched = $editor -and $Run.LaunchPid -eq $id -and [math]::Abs($Run.LaunchTicks - $start) -lt 10
        # Another editor cannot inherit ownership from its parent alone.
        if ($process.CommandLine -notmatch $launchPattern -and
            ($editor -or $process.CommandLine -match '(?:^|\s)-localPlaceFile(?:\s|$)')) {
            if ($known -or $launched) { throw 'Cannot verify the registered place. Inspect before cleanup.' }
            continue
        }
        if ($known -or $launched -or ($editor -and !$Run.LaunchPid)) {
            $owned[$id] = $process
        }
        $process
    }
    do {
        $added = $false
        foreach ($process in $eligible) {
            $id = [int]$process.ProcessId
            $parentId = [int]$process.ParentProcessId
            if (!$owned.ContainsKey($id) -and $owned.ContainsKey($parentId) -and
                $process.CreationDate -ge $owned[$parentId].CreationDate) {
                $owned[$id] = $process
                $added = $true
            }
        }
    } while ($added)
    $owned.Values
}

function Update-StudioObservations($run, $owned, $record) {
    # Persist only identity, never command lines. Avoid a disk write on an unchanged poll.
    $next = @($owned | Sort-Object ProcessId | ForEach-Object {
        @{ Id = [int]$_.ProcessId; Start = $_.CreationDate.ToUniversalTime().Ticks; Name = $_.Name }
    })
    $changed = $next.Count -ne $run.Observed.Count
    for ($i = 0; !$changed -and $i -lt $next.Count; $i++) {
        $old = $run.Observed[$i]
        $changed = $old.Id -ne $next[$i].Id -or $old.Start -ne $next[$i].Start -or $old.Name -ne $next[$i].Name
    }
    if ($changed) {
        $run.Observed = $next
        Save-Run $record $run
    }
}

function Assert-StudioWindow($current, $expected) {
    $title = $current.MainWindowTitle
    # Studio can display the full managed path. Never strip a directory from
    # the observed title, since a different place may have the same basename.
    $name = [IO.Path]::GetFileName($expected)
    if (!$title -or !($title.Equals($name) -or $title.Equals("$name - Roblox Studio") -or
        $title.Equals("$expected - Roblox Studio"))) {
        throw 'Studio window changed. Inspect manually before cleanup.'
    }
}

function Test-StudioIdentity($current, $process) {
    # Pin the handle before comparing CIM's microseconds to the OS's 100 ns ticks.
    $handle = $current.SafeHandle
    if (!$handle -or $handle.IsInvalid -or $current.HasExited) { return $false }
    $difference = $current.StartTime.ToUniversalTime().Ticks - $process.CreationDate.ToUniversalTime().Ticks
    return [math]::Abs($difference) -lt 10 -and "$($current.ProcessName).exe" -eq $process.Name -and
        $current.SessionId -eq $sessionId -and $process.Name -in $processNames
}

function Stop-OwnedStudioProcess($process, $expected) {
    $id = [int]$process.ProcessId
    $current = Get-Process -Id $id -ErrorAction SilentlyContinue
    if (!$current) { return }
    try {
        if (!(Test-StudioIdentity $current $process)) { return }
        $editor = $process.Name -eq 'RobloxStudioBeta.exe'
        if ($editor) { Assert-StudioWindow $current $expected }
        if ($current.MainWindowHandle -ne [IntPtr]::Zero -and $current.CloseMainWindow()) {
            if ($current.WaitForExit(3000)) { return }
            $current.Refresh()
            if ($current.HasExited) { return }
            if ($editor) { Assert-StudioWindow $current $expected }
        }
        # Fall back only on this verified disposable process, never an entire tree.
        $current.Kill()
        [void]$current.WaitForExit(5000)
    } catch {
        if (!$current.HasExited) { throw }
    } finally {
        $current.Dispose()
    }
}
