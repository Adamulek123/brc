-- Beacon Reach. Only run in an unpublished local Studio client.
local Run = game:GetService("RunService")
if not Run:IsStudio() or not Run:IsClient() or game.PlaceId ~= 0 then return end
if not game:IsLoaded() then game.Loaded:Wait() end

local rgb, vec, at = Color3.fromRGB, Vector3.new, CFrame.new
local ink, cream, gold = rgb(13, 36, 52), rgb(243, 244, 224), rgb(255, 196, 81)
local gui = Instance.new("ScreenGui")
gui.Name = "BeaconReach"
gui.ResetOnSpawn = false
gui.Parent = game:GetService("Players").LocalPlayer:WaitForChild("PlayerGui")

local function panel(name, x, y, w, h, button)
    local label = Instance.new(if button then "TextButton" else "TextLabel")
    label.Name = name
    label.AnchorPoint = Vector2.new(x, y)
    label.Position = UDim2.new(x, 18 - 36*x, y, 18 - 36*y)
    label.Size = UDim2.fromOffset(w, h)
    label.BackgroundColor3 = ink
    label.TextColor3 = cream
    label.Text = ""
    label.Font = Enum.Font.GothamMedium
    label.TextSize = 15
    label.LineHeight = 1.24
    label.BorderSizePixel = 0
    label.Parent = gui
    Instance.new("UICorner", label)
    return label
end

local caption = panel("Beacon", 0, 0, 316, 72)
local meters = panel("Live", 1, 0, 310, 72)
local findings = panel("Findings", 1, 0, 350, 130)
findings.TextSize = 14
findings.Visible = false
caption.Text = "BEACON REACH    /    Loading local modules"
caption.TextColor3 = gold
local world = Instance.new("Model")
world.Name = "Beacon Reach"
world.Parent = workspace

-- Flattened islands, a warm horizon and light on the water. All sizes in studs.
local function prop(name, size, position, color)
    local p = Instance.new("Part")
    p.Name = name
    p.Anchored, p.CanCollide, p.CanTouch, p.CanQuery, p.CastShadow = true, false, false, false, false
    p.Size, p.CFrame, p.Color = size, position, color
    p.Material = Enum.Material.SmoothPlastic
    p.Parent = world
    return p
end

local function coast()
    local light = game:GetService("Lighting")
    light.ClockTime = 15
    light.Brightness = 2
    light.Ambient = rgb(122, 114, 132)
    light.OutdoorAmbient = rgb(156, 162, 182)
    light.EnvironmentSpecularScale = 0.5
    prop("Sound", vec(48, 0.3, 32), at(0, -0.15, 0), rgb(24, 132, 154))
    for i = 0, 18 do
        local tint = rgb(255, 184, 127):Lerp(rgb(58, 135, 178), i / 18)
        prop("Sky", vec(44, 0.61, 0.1), at(0, 0.6*i, -12), tint)
    end
    local sun = prop("Sun", vec(0.15, 3.1, 3.1),
        at(5.2, 3.65, -11.8) * CFrame.Angles(0, math.pi/2, 0), rgb(255, 220, 147))
    sun.Shape, sun.Material = Enum.PartType.Cylinder, Enum.Material.Neon
    for i = -4, 4 do
        prop("Headland", vec(3.2, 3, 3),
            at(2.4*i, -1.32 + math.sin(5*i)*0.46, -9 + math.cos(i))
                * CFrame.Angles(0, 0, 0.69 + i*0.06), rgb(62, 92, 116))
    end
    local random = Random.new(4703)
    for i = 1, 56 do
        local z = random:NextNumber(-7, 5)
        local x = random:NextNumber(-6, 6)
        local tint = if math.abs(x - (11-z)*0.23) < 0.9 then gold else rgb(94, 210, 204)
        prop("Glint", vec(random:NextNumber(0.17, 0.94), 0.012, 0.05), at(x, 0.009, z), tint)
    end
end

local handles, buttons = {}, {}
local function clear()
    for _, handle in handles do handle("clear") end
    table.clear(handles)
end

local function start()
    local storage = game:GetService("ReplicatedStorage")
    local audit = require(storage:WaitForChild("Audit", 15))
    local http = game:GetService("HttpService")
    local info = http:JSONDecode(storage:WaitForChild("Measurements", 15).Value)
    local camera = workspace.CurrentCamera
    camera.CameraType = Enum.CameraType.Scriptable
    camera.FieldOfViewMode = Enum.FieldOfViewMode.Vertical
    camera.FieldOfView = 30
    coast()

    -- Undo the inspection tilt, keeping the three-quarter yaw. Recover the
    -- author's origin independently for each normalized scene.
    local level = CFrame.Angles(math.rad(-18), 0, 0)
    local function mount(key, origin, live)
        local data = info[key]
        local pivot = origin * level * at(vec(unpack(data.center)) * data.scale)
        local create = require(storage:WaitForChild(key, 15))
        -- Freeze only the rigid pier pieces. The sheet and the flock must
        -- remain writable, and the audit reads the tower's EditableMesh.
        local handle = create("new", {
            parent = world, pivot = pivot, live = live, freezeStatic = key == "Signal",
        })
        handles[key] = handle
        handle("model").Name = key
        return handle
    end

    local hero = at(0.55, 0, 0)
    local pier = at(-1.55, 0.23, 3.03) * CFrame.Angles(0, math.rad(-9.5), 0)
    local signal = mount("Signal", pier, true)
    local flock = mount("Flock", at(-1.15, 3.04, -2.35))
    local probe = prop("Contact", vec(0.48, 0.48, 0.48), at(0, -4, 0), rgb(249, 89, 49))
    probe.Material = Enum.Material.Neon
    probe.Shape = Enum.PartType.Ball
    probe.Parent = nil
    local selected, busy, windy, pressing, close = nil, false, true, false, false
    local function wind()
        -- Scene-space acceleration. Keep a little tension between gusts.
        signal("wind", if windy then vec(29, 11, 6) else vec(6, 1, -3))
    end
    wind()
    signal("play")
    flock("play")

    local frames, elapsed = 0, 0
    local function findingsNow()
        if not findings.Visible then return end
        local report = audit.report(game, world, 100, false)
        local largest
        for _, group in report.mesh.groups do
            if group.faces and (not largest or group.faces > largest.faces) then largest = group end
        end
        local largestText = if largest then string.format("%s faces  /  %s",
            largest.faces, largest.paths[1]:split("/")[2]) else "Mesh faces unavailable"
        local saving = info.Dense.costs.triangles - info.Mobile.costs.triangles
        findings.Text = string.format("STUDIO AUDIT    /    %d parts\nLargest readable mesh   ·   %s\n%d repeated maps    /    %d collision candidates\n%d unresolved mesh slots    /    %d groups omitted\nMobile build   ·   %d fewer tower triangles",
            report.parts, largestText, report.texture.repeated, report.collidableCandidates,
            report.mesh.unresolved.count, report.mesh.omitted, saving)
        print("Beacon Reach audit", http:JSONEncode(report))
        frames, elapsed = 0, 0
    end

    local function swap(key)
        if busy or selected == key then return end
        busy = true
        caption.Text = "BEACON REACH    /    Loading " .. key
        findings.Visible = false
        local previous = selected
        if previous then
            handles[previous]("clear")
            handles[previous] = nil
            selected = nil
            -- Destruction is synchronous in the player, but the renderer may
            -- still reference the old maps until it presents another frame.
            Run.RenderStepped:Wait()
            Run.RenderStepped:Wait()
        end
        local ok, err = pcall(mount, key, hero, false)
        if ok then
            selected = key
            local costs = info[key].costs
            caption.Text = string.format("BEACON REACH    /    %s\nTower   %d triangles   ·   %.0f KiB packet",
                key, costs.triangles, costs.packet_bytes / 1024)
            print("Beacon Reach mounted", key, costs.triangles, costs.texture_rgba_bytes)
        else
            caption.Text = "Tower unavailable   /   See Output\nChoose a different build"
            warn("Beacon Reach mount failed", key, err)
        end
        frames, elapsed, busy = 0, 0, false
    end

    local function frame()
        local focus = if close then vec(-1.25, 1.7, 3.03) else vec(0, 1.45, 0.6)
        local size = camera.ViewportSize
        local distance = (if close then 4.9 else 11.6) * math.max(1, 1.45 * size.Y / math.max(size.X, 1))
        camera.Focus = at(focus)
        camera.CFrame = camera.Focus * CFrame.Angles(-0.18, 0, 0) * at(0, 0, distance)
        local scale = math.min(1, size.X / 990, size.Y / 510)
        for _, label in gui:GetChildren() do
            local scaler = label:FindFirstChildOfClass("UIScale") or Instance.new("UIScale", label)
            scaler.Scale = scale
        end
        findings.Position = UDim2.new(1, -18, 0, 26 + 72 * scale)
        for i, button in buttons do
            button.Position = UDim2.new(0.5, (i - 4) * 119 * scale, 1, -18)
        end
    end

    local actions = {
        {Enum.KeyCode.One, "1   Dense", function() swap("Dense") end},
        {Enum.KeyCode.Two, "2   Mobile", function() swap("Mobile") end},
        {Enum.KeyCode.Three, "3   Revised", function() swap("Revised") end},
        {Enum.KeyCode.A, "A   Audit", function()
            findings.Visible = not findings.Visible
            findingsNow()
        end},
        {Enum.KeyCode.W, "W   Wind", function()
            windy = not windy
            wind()
        end},
        {Enum.KeyCode.P, "P   Press", function()
            pressing = not pressing
            if not pressing then
                signal("obstacles", {})
                probe.Parent = nil
            else
                probe.Parent = world
            end
        end},
        {Enum.KeyCode.C, "C   Camera", function()
            close = not close
            frame()
        end},
    }
    local function refresh()
        local states = {selected == "Dense", selected == "Mobile", selected == "Revised",
            findings.Visible, windy, pressing, close}
        for i, button in buttons do
            button.BackgroundColor3 = if states[i] then gold else ink
            button.TextColor3 = if states[i] then ink else cream
        end
    end
    local function activate(action)
        if busy then return end
        action[3]()
        refresh()
    end
    for i, action in actions do
        local button = panel("Control", 0.5, 1, 111, 40, true)
        buttons[i] = button
        button.Text = action[2]
        button.Activated:Connect(function() activate(action) end)
    end
    frame()
    camera:GetPropertyChangedSignal("ViewportSize"):Connect(frame)
    swap("Dense")
    refresh()
    game:GetService("UserInputService").InputBegan:Connect(function(input, consumed)
        if consumed then return end
        for _, action in actions do
            if action[1] == input.KeyCode then activate(action) return end
        end
    end)
    local t = 0
    Run.Heartbeat:Connect(function(dt)
        if not pressing then return end
        t += dt
        probe.CFrame = pier * at(0.27, 1.56, 0.08 + 0.39 * math.sin(t * 3.5))
        signal("obstacles", {{frame = probe.CFrame, radius = 0.24}})
    end)
    Run.RenderStepped:Connect(function(dt)
        if busy then return end
        frames += 1
        elapsed += dt
        if elapsed < 0.5 then return end
        local state = signal("stats")
        meters.Text = string.format("Client   %.0f FPS   /   %.1f ms per frame\nCloth   %.2f studs   ·   %d contacts",
            frames / elapsed, 1000 * elapsed / frames, state.displacement, state.contacts)
        frames, elapsed = 0, 0
    end)
end

local ok, failure = pcall(start)
if not ok then
    clear()
    world:Destroy()
    caption.Text = "Unable to load Beacon Reach\nCheck mesh permissions and Output"
    warn(failure)
end
