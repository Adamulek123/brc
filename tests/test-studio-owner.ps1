#Requires -Version 7.2
# No Studio or MCP launches. Exercise the real session lock, then a private Node tree.
param([string]$Contend)
$ErrorActionPreference = 'Stop'
if (!$IsWindows) { throw 'Windows process identities required.' }
$runtime = Join-Path $PSScriptRoot '../scripts/studio-runtime.ps1'
$helpers = Join-Path $PSScriptRoot '../scripts/studio-processes.ps1'
$placeKind = 'Benchmark'
$LeaseMinutes = 45
$Visual = $false
$Parallel = $false
$sessionId = (Get-Process -Id $PID).SessionId
function Assert-Test($ok, $why) { if (!$ok) { throw $why } }
function Invoke-TestSession($Action, $RunId) { . $runtime -root $root }

# Two independent pwsh processes race Start. Hide installed programs from this fixture.
if ($Contend) {
    $root = $Contend
    $env:LOCALAPPDATA = $root
    $Owner = "fixture-$PID"
    $prepare = { $place = $runtime; $manifest = @{sha256='fixture'} }
    function Start-Process {
        [pscustomobject]@{ Id=2147483600; StartTime=[datetime]::Now; HasExited=$false }
    }
    function Get-CimInstance { throw 'Unexpected process discovery during fixture Start' }
    try {
        $started = Invoke-TestSession Start
        $started.RunId
    } catch {
        if ($_ -notmatch 'slot occupied') { throw }
        'busy'
    }
    exit 0
}

function Start-TestProcess($exe, $arguments) {
    $info = [Diagnostics.ProcessStartInfo]::new($exe)
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardInput = $true
    $info.RedirectStandardOutput = $true
    foreach ($arg in $arguments) { $info.ArgumentList.Add($arg) }
    [Diagnostics.Process]::Start($info)
}

function Test-Lease {
    $versions = Join-Path $root 'Roblox/Versions'
    [void][IO.Directory]::CreateDirectory($versions)
    [IO.File]::WriteAllText((Join-Path $versions 'RobloxStudioBeta.exe'), '')
    $jobs = @()
    try {
        foreach ($i in 1,2) {
            $jobs += Start-TestProcess "$PSHOME/pwsh.exe" @('-NoProfile','-File',$PSCommandPath,'-Contend',$root)
        }
        $results = foreach ($job in $jobs) {
            Assert-Test ($job.WaitForExit(15000) -and $job.ExitCode -eq 0) 'contender failed'
            $job.StandardOutput.ReadToEnd().Trim()
        }
        Assert-Test (@($results -eq 'busy').Count -eq 1) 'expected one occupied slot'
        $id = $results -ne 'busy' | Select-Object -First 1
        Assert-Test ($id -match '^[a-f0-9]{32}$') 'expected one winner'
    } finally {
        foreach ($job in $jobs) {
            if (!$job.HasExited) { $job.Kill(); [void]$job.WaitForExit(5000) }
            $job.Dispose()
        }
    }

    $record = Join-Path $root "$id/run.json"
    $lease = Get-Content -Raw -LiteralPath $record | ConvertFrom-Json
    $place = Join-Path $root "$id/Benchmark-$id.rbxlx"
    $created = [datetime]::new($lease.LaunchTicks, 'Utc')
    function New-Row($pidValue, $parent, $name='RobloxPlayerBeta.exe', $delay=1, $command='') {
        [pscustomobject]@{ ProcessId=$pidValue; ParentProcessId=$parent; Name=$name; SessionId=$sessionId
            CreationDate=$created.AddSeconds($delay); CommandLine=$command }
    }
    $editor = New-Row $lease.LaunchPid 0 'RobloxStudioBeta.exe' 0 ('-localPlaceFile "' + $place + '"')
    $client = New-Row 2147483601 $lease.LaunchPid
    $grandchild = New-Row 2147483602 $client.ProcessId 'RobloxPlayerBeta.exe' 2
    $foreign = New-Row 2147483603 $lease.LaunchPid 'RobloxStudioBeta.exe' 2 '-localPlaceFile "other.rbxlx"'
    $wrongSession = New-Row 2147483604 $lease.LaunchPid
    $wrongSession.SessionId++
    $older = New-Row 2147483605 $lease.LaunchPid 'RobloxPlayerBeta.exe' -2
    $hostChild = New-Row 2147483606 $lease.LaunchPid 'StudioMCP.exe'
    $unrelated = New-Row 2147483607 1
    $unknownEditor = New-Row 2147483608 $lease.LaunchPid 'RobloxStudioBeta.exe'
    $rows = @($grandchild,$client,$editor,$wrongSession,$older,$foreign,$hostChild,$unrelated,$unknownEditor)
    function Get-CimInstance {
        if ($broken) { throw 'fixture CIM failure' }
        $rows
    }
    $editorWindow = [pscustomobject]@{
        ProcessName='RobloxStudioBeta'; StartTime=$created; SessionId=$sessionId
        SafeHandle=@{IsInvalid=$false}; HasExited=$false; MainWindowTitle="Benchmark-$id.rbxlx"
    }
    $editorWindow | Add-Member ScriptMethod Dispose {}
    function Get-Process($Id) {
        if ($Id -eq $PID) { return Microsoft.PowerShell.Management\Get-Process -Id $PID }
        if ($Id -ne $lease.LaunchPid) { throw 'unexpected process lookup' }
        if (!$missingEditor) { $editorWindow }
    }
    # End after one real watcher iteration without sleeping 30 seconds.
    function Start-Sleep([int]$Seconds) {
        if ($Seconds -ne 30) { throw 'unexpected retry' }
        throw 'tick'
    }
    function Invoke-Tick {
        try { Invoke-TestSession Watch $id; throw 'watcher exited early' }
        catch { if ($_.Exception.Message -ne 'tick') { throw } }
    }
    Invoke-Tick
    $saved = Get-Content -Raw -LiteralPath $record | ConvertFrom-Json
    Assert-Test (($saved.Observed.Id -join ',') -eq '2147483600,2147483601,2147483602') 'foreign or missed child'
    Assert-Test (!$saved.Observed[0].CommandLine) 'command line stored'
    $mtime = [IO.File]::GetLastWriteTimeUtc($record)
    Invoke-Tick
    $broken = $true
    Invoke-Tick
    $broken = $false
    & {
        $rows = $rows + (New-Row 2147483609 $lease.LaunchPid)
        $missingEditor = $true
        Invoke-Tick
        try { Invoke-TestSession Stop $id; throw 'adopted under missing editor' }
        catch { if ($_ -notmatch 'Cannot inspect the registered editor') { throw } }
        $missingEditor = $false
        $editorWindow.StartTime = $created.AddMinutes(1)
        try { Invoke-TestSession Stop $id; throw 'adopted under recycled editor' }
        catch { if ($_ -notmatch 'editor identity changed') { throw } }
        $editorWindow.StartTime = $created
        $after = Get-Content -Raw -LiteralPath $record | ConvertFrom-Json
        Assert-Test (($after.Observed.Id -join ',') -eq ($saved.Observed.Id -join ',')) 'unverified client adopted'
    }
    Assert-Test ([IO.File]::GetLastWriteTimeUtc($record) -eq $mtime) 'changed stable or failed sample'
    function Test-RenamedPlace($placeKind) {
        $id = [guid]::NewGuid().ToString('N')
        $name = "$placeKind-$id.rbxlx"
        $directory = Join-Path $root $id
        [void][IO.Directory]::CreateDirectory($directory)
        $record = Join-Path $directory 'run.json'
        $copy = $lease.PSObject.Copy()
        $copy.Id = $id
        $copy.Kind = $placeKind
        $Owner = $copy.Owner
        $copy | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $record
        $managed = Join-Path $directory $name
        $launch = '-localPlaceFile "' + $managed + '"'
        $editor = New-Row $lease.LaunchPid 0 'RobloxStudioBeta.exe' 0 $launch
        $rows = @($editor)
        foreach ($title in "$name - Roblox Studio","$managed - Roblox Studio") {
            $editorWindow.MainWindowTitle = $title
            Invoke-Tick
            $status = Invoke-TestSession Status $id
            Assert-Test ($status.ProcessIds.Count -eq 1 -and $status.ProcessIds[0] -eq $lease.LaunchPid) "missed $title"
        }
        $before = Get-Content -Raw -LiteralPath $record
        Assert-Test (($before | ConvertFrom-Json).Observed.Id -eq $lease.LaunchPid) 'missed original editor'

        # A renamed copy keeps the original launch arguments but its new player is unrelated.
        $rows = @($editor,$client)
        $foreign = Join-Path (Join-Path $root 'other') $name
        foreach ($title in "Copy of $name - Roblox Studio","$name.copy.rbxlx - Roblox Studio",
            "$foreign - Roblox Studio","$managed - Roblox Studio (other)",
            'Personal - Roblox Studio','Roblox Studio','') {
            $editorWindow.MainWindowTitle = $title
            Invoke-Tick
            Assert-Test ((Get-Content -Raw -LiteralPath $record) -ceq $before) "adopted client under $title"
            try { Invoke-TestSession Stop $id; throw "accepted $title" }
            catch { if ($_ -notmatch 'window changed') { throw } }
        }
        $rows = @($client)
        # Get-Process throws on any attempt to target this detached player.
        Invoke-TestSession Stop $id | Out-Null
        Assert-Test (!(Test-Path -LiteralPath $record)) 'unrelated player blocked cleanup'

        # Recheck the live title on the pinned process during Stop as well as Status.
        $original = $editorWindow
        foreach ($title in "$name - Roblox Studio","$managed - Roblox Studio") {
            [void][IO.Directory]::CreateDirectory($directory)
            Set-Content -LiteralPath $record -Value $before
            $editorWindow = $original.PSObject.Copy()
            $editorWindow.MainWindowTitle = $title
            $editorWindow.HasExited = $false
            $editorWindow | Add-Member NoteProperty MainWindowHandle ([IntPtr]1)
            $editorWindow | Add-Member ScriptMethod CloseMainWindow { $this.HasExited = $true; return $true }
            $editorWindow | Add-Member ScriptMethod WaitForExit { return $this.HasExited }
            & {
                function Get-CimInstance { if (!$editorWindow.HasExited) { $editor } }
                Invoke-TestSession Stop $id | Out-Null
            }
            Assert-Test ($editorWindow.HasExited -and !(Test-Path -LiteralPath $record)) "failed to stop $title"
        }
    }
    Test-RenamedPlace Benchmark
    Test-RenamedPlace ClientProbe
    # A changed editor must block the whole cleanup, including its clients.
    $editorWindow.MainWindowTitle = 'Personal work - Roblox Studio'
    try { Invoke-TestSession Stop $id; throw 'accepted changed window' }
    catch { if ($_ -notmatch 'window changed') { throw } }
    $editorWindow.MainWindowTitle = "Benchmark-$id.rbxlx"
    Assert-Test (Test-Path -LiteralPath $record) 'busy editor registration lost'
    $launch = $editor.CommandLine
    $editor.CommandLine = $null
    try { Invoke-TestSession Stop $id; throw 'accepted missing launch proof' }
    catch { if ($_ -notmatch 'Cannot verify the registered place') { throw } }
    $editor.CommandLine = $launch
    $rows = @($grandchild,$unrelated,$hostChild)
    Invoke-Tick
    $status = Invoke-TestSession Status $id
    Assert-Test ($status.ProcessIds.Count -eq 1 -and $status.ProcessIds[0] -eq $grandchild.ProcessId) 'detachment lost'
    $start = $grandchild.CreationDate
    $grandchild.CreationDate = $null
    try { Invoke-TestSession Stop $id; throw 'accepted missing creation time' }
    catch { if ($_ -notmatch 'Cannot verify registered process creation time') { throw } }
    $grandchild.CreationDate = $start
    Assert-Test ((Invoke-TestSession Status $id).ProcessIds[0] -eq $grandchild.ProcessId) 'partial poll lost identity'
    $grandchild.CreationDate = $grandchild.CreationDate.AddSeconds(5)
    Assert-Test (!(Invoke-TestSession Status $id).ProcessIds.Count) 'accepted reused PID'
    $saved.ExpiresUtc = 1
    $saved | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $record
    try { Invoke-TestSession Renew $id; throw 'resurrected stale lease' }
    catch { if ($_ -notmatch 'lease expired') { throw } }
    & {
        $attempts = @{ Count=0 }
        function Start-Sleep { }
        function Get-CimInstance { $attempts.Count++; throw 'persistent failure' }
        try { Invoke-TestSession Watch $id; throw 'lost expired registration' }
        catch { if ($_ -notmatch 'persistent failure') { throw } }
        Assert-Test ($attempts.Count -eq 3 -and (Test-Path -LiteralPath $record)) 'unbounded or lost retry'
    }
    # Restore a detached client's original identity and simulate a graceful exit.
    $grandchild.CreationDate = $created.AddSeconds(2)
    $window = [pscustomobject]@{
        ProcessName='RobloxPlayerBeta'; StartTime=$grandchild.CreationDate; SessionId=$sessionId
        MainWindowHandle=[IntPtr]1; SafeHandle=@{IsInvalid=$false}; HasExited=$false
    }
    $window | Add-Member ScriptMethod Dispose {}
    $window | Add-Member ScriptMethod CloseMainWindow { $this.HasExited = $true; return $true }
    $window | Add-Member ScriptMethod WaitForExit { return $this.HasExited }
    function Test-ExpiryRetry([switch]$PartialFinalScan) {
        $probe = @{ Count=0; Retries=0 }
        $partial = $grandchild.PSObject.Copy()
        $partial.CreationDate = $null
        function Start-Sleep([int]$Seconds) {
            $probe.Retries++
            $stored = Get-Content -Raw -LiteralPath $record | ConvertFrom-Json
            Assert-Test ($Seconds -eq 30 -and $stored.ExpiresUtc -eq 1) 'lease extended on expiry failure'
            if ($probe.Retries -eq 2) {
                Assert-Test ($window.HasExited -and $grandchild.ProcessId -in $stored.Observed.Id) 'lost identity during final scan'
            }
            $lockTest = [IO.File]::Open((Join-Path $root 'session.lock'), 'Open', 'ReadWrite', 'None')
            $lockTest.Dispose()
        }
        function Get-Process($Id) {
            if ($Id -eq $PID) { return Microsoft.PowerShell.Management\Get-Process -Id $PID }
            if ($Id -ne $grandchild.ProcessId) { throw 'unexpected target' }
            $window
        }
        function Get-CimInstance {
            $probe.Count++
            if ($PartialFinalScan -and $probe.Count -eq 3) { return $partial }
            if ($probe.Count -in 1,3) { throw 'transient discovery failure' }
            if (!$window.HasExited) { $grandchild }
            $unrelated
            $hostChild
        }
        Invoke-TestSession Watch $id
        Assert-Test ($probe.Retries -eq 2) 'did not retry discovery and final verification'
        Assert-Test $window.HasExited 'graceful exit missed'
        Assert-Test (!(Test-Path -LiteralPath $record)) 'expiry failed'
    }
    Test-ExpiryRetry
    [void][IO.Directory]::CreateDirectory((Split-Path $record))
    $saved | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $record
    $window.HasExited = $false
    Test-ExpiryRetry -PartialFinalScan
    'Fixture lease, two contenders, active watch, foreign exclusions, PID reuse and expiry passed'
}

function Test-Resources {
    $sample = @{Round=0}
    function Get-Process($Name) {
        $sample.Round++
        foreach ($id in 1,2) {
            $start = if ($id -eq 1) { 1 } else { $sample.Round }
            $item = [pscustomobject]@{
                Id=$id; ProcessName='StudioMCP'; StartTime=[datetime]::new($start,'Utc')
                WorkingSet64=2MB; CPU=$sample.Round; CommandLine='private'
                Parent=@{ProcessName='cmd';Parent=@{ProcessName='codex'}}
            }
            $item | Add-Member ScriptMethod Dispose {}
            $item
        }
    }
    $report = & (Join-Path $PSScriptRoot '../scripts/studio-resources.ps1') -SampleMs 1
    $group = $report.Groups[0]
    Assert-Test ($report.ReadOnly -and $report.StudioMCP -eq 2 -and $group.WorkingSetMiB -eq 4 -and
        $group.CpuSamples -eq 1 -and $group.CpuSeconds -eq 1 -and $group.Grandparent -eq 'codex') 'incorrect resource sample'
    Assert-Test (($report | ConvertTo-Json -Depth 4) -notmatch 'private') 'exposed command line'
    'Fixture resource count, working set, CPU identity and redaction passed'
}

function Test-PrivateTree {
    . $helpers
    $node = (Get-Command node.exe -CommandType Application | Select-Object -First 1).Source
    $processNames = @('node.exe') # Scope the helper to our test executable.
    $placePattern = 'Benchmark-{0}.rbxlx'
    $program = @'
const child = require("node:child_process").spawn(process.execPath, ["-e", "setTimeout(()=>{},30000)"],
    {stdio:"ignore", windowsHide:true, detached:true})
child.unref()
console.log(child.pid)
process.stdin.resume()
'@
    $parent = $external = $child = $null
    try {
        $parent = Start-TestProcess $node @('-e',$program)
        $external = Start-TestProcess $node @('-e','process.stdin.resume()')
        $childId = [int]$parent.StandardOutput.ReadLineAsync().WaitAsync([timespan]::FromSeconds(10)).GetAwaiter().GetResult()
        $snapshot = @(Get-CimInstance Win32_Process -Filter "ProcessId=$($parent.Id) OR ProcessId=$childId OR ProcessId=$($external.Id)")
        $rootRow = $snapshot | Where-Object ProcessId -eq $parent.Id
        $client = $snapshot | Where-Object ProcessId -eq $childId
        Assert-Test ($childId -gt 0 -and $client.ParentProcessId -eq $parent.Id -and $client.Name -eq 'node.exe' -and
            $client.CreationDate -ge $rootRow.CreationDate) 'private child identification failed'
        $candidate = Get-Process -Id $childId
        [void]$candidate.SafeHandle
        Assert-Test ([math]::Abs($candidate.StartTime.ToUniversalTime().Ticks - $client.CreationDate.ToUniversalTime().Ticks) -lt 10) 'private child changed'
        $child = $candidate
        $lease = @{Id=[guid]::NewGuid().ToString('N'); Observed=@(@{Id=$parent.Id; Start=$rootRow.CreationDate.ToUniversalTime().Ticks; Name='node.exe'})}
        $owned = @(Get-OwnedProcesses $lease $snapshot)
        Assert-Test ($owned.Count -eq 2 -and $external.Id -notin $owned.ProcessId) 'external process adopted'
        $lease.Observed = @($owned | ForEach-Object { @{Id=$_.ProcessId;Start=$_.CreationDate.ToUniversalTime().Ticks;Name=$_.Name} })
        $parent.StandardInput.Close()
        $ended = $parent.WaitForExit(5000)
        Assert-Test ($ended -and !$child.HasExited) "parent exit=$ended child exit=$($child.HasExited)"
        $remaining = @($snapshot | Where-Object ProcessId -ne $parent.Id)
        $detached = @(Get-OwnedProcesses $lease $remaining)
        Assert-Test ($detached.Count -eq 1 -and $detached[0].ProcessId -eq $childId) 'lost live detached child'
        $wrong = [pscustomobject]@{ProcessId=$childId; Name='node.exe'; CreationDate=$client.CreationDate.AddSeconds(-1)}
        Stop-OwnedStudioProcess $wrong 'fixture'
        Assert-Test (!$child.HasExited) 'identity check failed'
        Stop-OwnedStudioProcess $detached[0] 'fixture'
        Assert-Test ($child.WaitForExit(5000) -and !$external.HasExited) 'cleanup affected external process'
        $external.StandardInput.Close()
        Assert-Test ($external.WaitForExit(5000) -and !$external.ExitCode) 'external process did not exit on EOF'
        'Real isolated Node parent, detached child, identity check, EOF and independent sibling passed'
    } finally {
        foreach ($proc in $child,$parent,$external) {
            if (!$proc) { continue }
            if (!$proc.HasExited) { $proc.Kill(); [void]$proc.WaitForExit(5000) }
            $proc.Dispose()
        }
    }
}

$base = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../.local'))
$root = Join-Path $base "owner-test-$([guid]::NewGuid().ToString('N'))"
[void][IO.Directory]::CreateDirectory($root)
try {
    Test-Lease
    Test-Resources
    Test-PrivateTree
} finally {
    $actual = (Resolve-Path -LiteralPath $root).Path
    if ((Split-Path $actual) -eq $base -and (Split-Path $actual -Leaf) -match '^owner-test-[0-9a-f]{32}$') {
        Remove-Item -Recurse -LiteralPath $actual -Force
    }
}
