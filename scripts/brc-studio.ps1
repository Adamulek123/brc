# Windows PowerShell 5.1 or PowerShell 7. Use only with trusted local BRC builds.
# .\brc-studio.ps1 .\Scene.rbxmx -Open
[CmdletBinding()]
param(
    [Parameter(Position=0)][string]$Scene,
    [Parameter(Position=1)][string]$OutputPath,
    [string]$Brc,
    [switch]$Open,
    [switch]$FreezeStatic
)
$ErrorActionPreference = 'Stop'
if (!$Scene) { throw 'Usage: brc-studio.ps1 Scene.rbxmx [Preview.rbxlx] [-Open] [-FreezeStatic] [-Brc path\brc.exe]' }
$source = Get-Item -LiteralPath $Scene
if ($source.PSIsContainer -or $source.Extension -ne '.rbxmx') {
    throw 'Pass the Scene.rbxmx module from a successful BRC build.'
}
$destination = if ($OutputPath) {
    $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
} else {
    [IO.Path]::ChangeExtension($source.FullName, '.rbxlx')
}
if ([IO.Path]::GetExtension($destination) -ne '.rbxlx') { throw 'Choose an .rbxlx output file.' }
if (Test-Path -LiteralPath $destination) { throw "Already exists: $destination. Choose a new -OutputPath." }

if (!$Brc) {
    $Brc = Join-Path $PSScriptRoot 'brc.exe'
    if (!(Test-Path -LiteralPath $Brc -PathType Leaf)) {
        $Brc = (Get-Command brc.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    }
    if (!$Brc) {
        # Resolve the official launcher without passing asset paths through cmd.exe.
        $homeDir = if ($env:BRC_HOME) { $env:BRC_HOME } else { Join-Path $HOME '.brc' }
        $launcher = Join-Path $homeDir 'bin\brc.cmd'
        if (Test-Path -LiteralPath $launcher -PathType Leaf) {
            $lines = @(Get-Content -LiteralPath $launcher -TotalCount 4)
            if ($lines.Count -in 2,3 -and $lines[0] -ceq '@rem BRC managed launcher' -and
                $lines[-1] -cmatch '^@"%~dp0\.\.\\kits\\([0-9a-f]{64})\\brc\.exe" %\*$') {
                $Brc = Join-Path $homeDir "kits\$($Matches[1])\brc.exe"
            }
        }
    }
}
if (!$Brc) { throw 'Cannot find BRC. Install the Windows kit or pass -Brc path\brc.exe.' }
$exe = (Get-Item -LiteralPath $Brc).FullName
if ([IO.Path]::GetExtension($exe) -ne '.exe') { throw 'Pass the native brc.exe with -Brc.' }

# The verifier checks the exact runtime, XML envelope, chunk order, digest and packet.
# Keep the verified file open for reading and copy the original ModuleScript bytes.
$file = [IO.File]::OpenRead($source.FullName)
try {
    $json = & $exe verify $source.FullName --json
    $code = $LASTEXITCODE
    $check = $json | ConvertFrom-Json
    if ($code -ne 0 -or $check.exit -ne 0 -or !$check.result.gate_passed -or !$check.result.packet_valid) {
        throw "brc verify failed (exit $code). $($check.error) Use the same BRC version that built the module."
    }
    if ((Get-FileHash -InputStream $file -Algorithm SHA256).Hash -ne $check.result.module_sha256) {
        throw 'Module changed during verification. Try again with a stable file.'
    }
    $frames = [int]$check.result.frames
    if ($check.result.kind -notin 'scene','pack' -or $frames -lt 1) { throw 'Expected a BRC scene or pack.' }
    if ($FreezeStatic -and $check.result.kind -eq 'pack') { throw '-FreezeStatic only applies to scenes.' }
    $freeze = $FreezeStatic.IsPresent.ToString().ToLowerInvariant()
    $client = @'
-- Local Studio preview only. Copy just CompiledScene to reuse the module.
local run = game:GetService("RunService")
if not run:IsStudio() or not run:IsClient() or game.PlaceId ~= 0 then return end
if not game:IsLoaded() then game.Loaded:Wait() end

local gui = Instance.new("ScreenGui")
gui.Name = "BRCPreview"
gui.ResetOnSpawn = false
gui.Parent = game:GetService("Players").LocalPlayer:WaitForChild("PlayerGui")
local status = Instance.new("TextLabel")
status.AnchorPoint = Vector2.new(0.5, 1)
status.Position = UDim2.new(0.5, 0, 1, -18)
status.Size = UDim2.new(0.85, 0, 0, 34)
status.BackgroundColor3 = Color3.fromRGB(21, 28, 37)
status.BackgroundTransparency = 0.1
status.BorderSizePixel = 0
status.TextColor3 = Color3.fromRGB(240, 244, 250)
status.Font = Enum.Font.GothamMedium
status.TextSize = 14
status.TextWrapped = true
status.Text = "Loading BRC model..."
status.Parent = gui
local limit = Instance.new("UISizeConstraint")
limit.MaxSize = Vector2.new(400, 180)
limit.Parent = status
Instance.new("UICorner", status)

local function preview()
    local module = game:GetService("ReplicatedStorage"):WaitForChild("CompiledScene", 15)
    assert(module, "Missing ReplicatedStorage.CompiledScene")
    local create = require(module)
    local handle = create("new", {parent = workspace, freezeStatic = freezeStatic})
    local model = handle("model")
    local box, size = model:GetBoundingBox()
    local center = box.Position
    local radius = math.max(0.5, size.Magnitude * 0.5)
    local camera = workspace.CurrentCamera
    camera.CameraType = Enum.CameraType.Scriptable
    camera.FieldOfViewMode = Enum.FieldOfViewMode.Vertical
    camera.FieldOfView = 36
    local yaw, pitch, zoom = 0.3, -0.65, 1
    local function frame()
        local view = camera.ViewportSize
        local aspect = math.min(1, view.X / math.max(1, view.Y))
        local distance = radius * zoom / math.sin(math.atan(math.tan(math.rad(18)) * aspect))
        camera.Focus = CFrame.new(center)
        camera.CFrame = camera.Focus * CFrame.fromOrientation(pitch, yaw, 0) * CFrame.new(0, 0, distance)
    end
    frame()
    camera:GetPropertyChangedSignal("ViewportSize"):Connect(frame)
    local input = game:GetService("UserInputService")
    local drag
    input.InputBegan:Connect(function(event, consumed)
        if consumed then return end
        if event.UserInputType == Enum.UserInputType.MouseButton1 then
            drag = event.Position
        elseif event.KeyCode == Enum.KeyCode.R then
            yaw, pitch, zoom = 0.3, -0.65, 1
            frame()
        end
    end)
    input.InputEnded:Connect(function(event)
        if event.UserInputType == Enum.UserInputType.MouseButton1 then drag = nil end
    end)
    input.InputChanged:Connect(function(event, consumed)
        if consumed then return end
        if event.UserInputType == Enum.UserInputType.MouseWheel then
            zoom = math.clamp(zoom * 0.88 ^ event.Position.Z, 0.25, 4)
        elseif drag and event.UserInputType == Enum.UserInputType.MouseMovement then
            local delta = event.Position - drag
            drag = event.Position
            yaw -= delta.X * 0.01
            pitch = math.clamp(pitch - delta.Y * 0.01, -1.55, 1.55)
        else
            return
        end
        frame()
    end)
    if frames > 1 then handle("play", 1) end
    status.Text = "Drag to orbit     /     Wheel to zoom     /     R to reset"
    print("BRC preview ready", model.Name, size, frames)
end

local ok, failure = pcall(preview)
if not ok then
    warn("BRC preview failed:", failure)
    status.Size = UDim2.new(0.9, 0, 0, 150)
    status.Text = "BRC preview failed. See Output for details.\nCheck mesh and image permissions or try a smaller build.\n\n" .. tostring(failure):sub(1, 200)
end
'@
    $prefix = @'
<roblox version="4"><Item class="Players" referent="Players"><Properties><bool name="CharacterAutoLoads">false</bool></Properties></Item>
<Item class="Lighting" referent="Lighting"><Properties><float name="EnvironmentSpecularScale">0.65</float><float name="EnvironmentDiffuseScale">0.5</float></Properties></Item>
<Item class="ReplicatedStorage" referent="Storage"><Properties><string name="Name">ReplicatedStorage</string></Properties>
'@
    $suffix = @"
</Item>
<Item class="ReplicatedFirst" referent="First"><Item class="LocalScript" referent="Preview"><Properties>
<string name="Name">BRCPreview</string><ProtectedString name="Source"><![CDATA[local frames = $frames
local freezeStatic = $freeze
$client
]]></ProtectedString></Properties></Item></Item></roblox>
"@
    $begin = '<roblox version="4">'.Length
    $end = '</roblox>'.Length
    $file.Position = $begin
    $out = [IO.File]::Open($destination, 'CreateNew', 'Write', 'None')
    try {
        try {
            $head = [Text.Encoding]::UTF8.GetBytes($prefix)
            $out.Write($head, 0, $head.Length)
            $file.CopyTo($out)
            [void]$out.Seek(-$end, [IO.SeekOrigin]::Current)
            $tail = [Text.Encoding]::UTF8.GetBytes($suffix)
            $out.Write($tail, 0, $tail.Length)
        } finally { $out.Dispose() }
    } catch {
        [IO.File]::Delete($destination)
        throw
    }
} finally { $file.Dispose() }

Write-Output $destination
Write-Host 'Open this disposable local place in Studio and press Play (F5). The preview appears on the client. Do not publish.'
if ($Open) {
    try { Invoke-Item -LiteralPath $destination }
    catch { throw "Preview created. Open $destination in Roblox Studio manually. $($_.Exception.Message)" }
}
