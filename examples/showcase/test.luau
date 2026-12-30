-- Offline only. Exercise the generated client with fixture services and the BRC cloth solver.
local rb, fs = require("@lune/roblox"), require("@lune/fs")
local luau, serde = require("@lune/luau"), require("@lune/serde")
local place = rb.deserializePlace(fs.readFile(require("@lune/process").args[1]))
local storage = place:GetService("ReplicatedStorage")
local client = place:GetService("ReplicatedFirst").BeaconReach.Source
for _, item in place:GetDescendants() do
    if item:IsA("ModuleScript") then luau.compile(item.Source) end
end

-- Read the actual quantized, packed cloth positions rather than a synthetic grid.
local packet = storage.Signal:GetChildren()[1]
local scene = serde.decode("json", packet.Value)
local sheet
for _, part in scene.parts do
    if part.cloth then sheet = part end
end
local alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
local bytes = buffer.create(#sheet.poses[1] / 4 * 3)
local acc, bits, offset = 0, 0, 0
for char in sheet.poses[1]:gmatch("[^=]") do
    acc = acc * 64 + alphabet:find(char, 1, true) - 1
    bits += 6
    if bits >= 8 then
        bits -= 8
        buffer.writeu8(bytes, offset, math.floor(acc / 2^bits))
        acc %= 2^bits
        offset += 1
    end
end
local mesh = {}
function mesh:GetPosition(i)
    local j = i * 12
    return rb.Vector3.new(buffer.readi16(bytes, j), buffer.readi16(bytes, j+2),
        buffer.readi16(bytes, j+4)) / 16383
end
function mesh:SetPosition() end
function mesh:SetNormal() end
local vertices = {}
for i = 0, #sheet.cloth-1 do vertices[i] = {id = i} end
local tracks = {{source = sheet, pieces = {{mesh = mesh, vertices = vertices}}}}
local solver = ""
for _, name in {"SurfaceContacts", "Contacts", "Dynamics"} do
    solver ..= fs.readFile("studio/" .. name .. ".luau") .. "\n"
end
local state, step, set, stats = luau.load(solver .. "return clothState,stepCloth,setObstacles,clothStats",
    {environment = {Vector3 = rb.Vector3, CFrame = rb.CFrame}})()
local sim = state(scene, tracks, 1, {})

local function event()
    return {Connect = function(self, callback) self.fire = callback end}
end
local labels = {}
local function make(class)
    local obj = {Activated = event(), IsA = function() return false end,
        GetChildren = function() return if class == "ScreenGui" then labels else {} end,
        FindFirstChildOfClass = function() return nil end}
    if class == "TextLabel" or class == "TextButton" then table.insert(labels, obj) end
    return obj
end
local function yes() return true end
local run = {IsStudio = yes, IsClient = yes, RenderStepped = event(), Heartbeat = event()}
local input = {InputBegan = event()}
local services = {
    RunService = run, Lighting = {}, UserInputService = input,
    Players = {LocalPlayer = {WaitForChild = function() return {} end}},
    ReplicatedStorage = {WaitForChild = function(_, name) return storage[name] end},
    HttpService = {JSONDecode = function(_, value) return serde.decode("json", value) end,
        JSONEncode = function() return "fixture" end},
}
local camera = {ViewportSize = rb.Vector2.new(1280,720), GetPropertyChangedSignal = event}
local mounted, fail, warnings = {}, nil, 0
local draining, clears = 0, 0
function run.RenderStepped:Wait()
    assert(draining > 0)
    draining -= 1
    -- Input can arrive while a swap yields. It must not mount a second tower.
    input.InputBegan.fire({KeyCode = rb.Enum.KeyCode.One}, false)
end
local function load(module)
    local key = module.Name
    if key == "Audit" then return luau.load(module.Source)() end
    return function(_, options)
        if key ~= "Signal" and key ~= "Flock" then
            assert(draining == 0 and not mounted.Dense and not mounted.Mobile and not mounted.Revised)
        end
        if key == fail then error("simulated allocation failure") end
        assert(not mounted[key])
        mounted[key] = options
        return function(command, value)
            if command == "model" then return {} end
            if command == "wind" then sim.wind = value end
            if command == "obstacles" then set(sim, options.pivot, value) end
            if command == "stats" then return stats(sim) end
            if command == "clear" then
                assert(mounted[key])
                mounted[key] = nil
                draining = 2
                clears += 1
            end
            if command == "play" then options.playing = true end
        end
    end
end
local env = {
    game = {PlaceId = 0, IsLoaded = yes, GetService = function(_, name) return services[name] end},
    workspace = {CurrentCamera = camera, IsA = function() return false end},
    Instance = {new = make}, require = load,
    warn = function(message) warnings += 1 print(message) end,
    Random = {new = function() return {NextNumber = function() return 0 end} end},
}
for _, key in {"Vector3","Vector2","CFrame","Color3","UDim2","Enum"} do env[key] = rb[key] end
local execute = luau.load(client, {environment = env})
env.game.PlaceId = 1
execute()
assert(#labels == 0)
env.game.PlaceId = 0
execute()
assert(mounted.Dense and mounted.Flock.playing and mounted.Signal.live and mounted.Signal.playing)
assert(mounted.Signal.freezeStatic and not mounted.Dense.freezeStatic and not mounted.Flock.freezeStatic)
local function key(name)
    input.InputBegan.fire({KeyCode = rb.Enum.KeyCode[name]}, false)
end
local function advance()
    for _ = 1, 120 do
        run.Heartbeat.fire(1/60)
        step(sim, 1/60, function() end)
        run.RenderStepped.fire(1/60)
    end
end
advance()
assert(stats(sim).displacement > 0.1 and stats(sim).contacts == 0)
local wide = camera.CFrame
labels[10].Activated.fire()
assert(camera.CFrame ~= wide)
key("C")
assert(camera.CFrame == wide)
key("P")
advance()
local result = stats(sim)
print("Offline cloth", result.contacts, result.pinDrift, result.displacement)
assert(result.contacts > 0 and result.pinDrift < 0.001)
key("P")
assert(#sim.extra == 0)
local before = sim.wind
key("W")
assert(before ~= sim.wind)
local pivot = mounted.Dense.pivot
key("A")
assert(labels[3].Visible and labels[3].Text:find("Mesh faces unavailable"))
key("Two")
assert(not labels[3].Visible and not mounted.Dense and mounted.Mobile.pivot == pivot)
fail = "Revised"
key("Three")
assert(warnings == 1 and not mounted.Mobile and not mounted.Revised)
fail = nil
key("Three")
assert(mounted.Revised.pivot == pivot and labels[1].Text:find("Revised"))
assert(labels[2].Text:find("FPS"))
for _ = 1, 4 do
    for i, name in {"Dense", "Mobile", "Revised"} do
        labels[i+3].Activated.fire()
        assert(mounted[name].pivot == pivot and labels[1].Text:find(name))
    end
end
assert(clears == 14 and draining == 0 and warnings == 1)
print("Offline fixture passed")
