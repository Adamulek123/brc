-- From the checkout root with Lune 0.10.4:
-- lune run scripts/test_pack_lod.luau [path/to/previous/Pack.luau]
-- Use the module before stationary caching (7441a77^) for paired timings. No Roblox services are contacted.
local R = require("@lune/roblox")
local C, V = R.CFrame, R.Vector3
local far = C.new(0, 0, 500)
local function noop() end
local function connect(signal, callback)
    signal.fire = callback
    return {Disconnect = function() signal.fire = nil end}
end

local function fixture(path, count)
    local world = {Heartbeat = {Connect = connect}, clones = 0, swaps = 0}
    local placements = {}
    for i = 0, count - 1 do
        placements[i + 1] = {5 * math.floor(i / 3), 0, 5 * (i % 3), 0}
    end
    local source = {
        kind = "pack", version = 1, lod_distance = 30, maps = {},
        assets = {{maps = {}, parts = {{mesh = 1}}}},
        groups = {{asset = 1, placements = placements}},
        meshes = {{pose = "", indices = {}, far = {}}},
    }
    local function clone()
        world.clones += 1
        assert(world.clones ~= world.failAt, "clone failed")
        return {Destroy = function() world.swaps += 1 end}
    end
    local services = {
        RunService = world,
        HttpService = {JSONDecode = function() return source end},
        EncodingService = {Base64Decode = function(_, data) return data end},
        AssetService = {
            CreateEditableMesh = function() return {Destroy = noop} end,
            CreateMeshPartAsync = function() return {Destroy = noop, Clone = clone} end,
            CreateSurfaceAppearanceAsync = function() return {Destroy = noop, Clone = function() return {} end} end,
        },
    }
    local env = {
        workspace = world, CFrame = C, Vector3 = V, Vector2 = R.Vector2, Color3 = R.Color3, Enum = R.Enum,
        Content = {fromObject = function(mesh) return mesh end},
        Instance = {new = function() return {Destroying = {Connect = connect}, Destroy = noop} end},
        game = {GetService = function(_, key) return services[key] end},
        script = {FindFirstChildWhichIsA = function() return {Value = "", GetChildren = function() return {} end} end},
    }
    return require("@lune/luau").load(require("@lune/fs").readFile(path), {environment = env})(), world
end

local candidate = "studio/Pack.luau"
local function check(path, cached)
    local create, world = fixture(path, 2)
    -- Co-locate both parts and count distance checks without modifying the module.
    local checks = 0
    local pivot = setmetatable({}, {
        __mul = function(self) return self end,
        __index = function(_, key)
            assert(key == "Position")
            checks += 1
            return V.zero
        end,
    })
    local a = create("new", {pivot = pivot})
    local tick = world.Heartbeat.fire
    tick(0.2)
    assert(checks == 0 and a("stats").farParts == 0)
    world.CurrentCamera = {CFrame = far}
    tick(0.1)
    assert(checks == 0)
    tick(0.6) -- One refresh after dropped frames.
    assert(checks == 2 and a("update", far.Position) == 2)
    world.CurrentCamera.CFrame = far * C.Angles(0, 1, 0)
    tick(0.2)
    assert(checks == (if cached then 2 else 6))
    local b = create("new", {pivot = pivot, autoLOD = false})
    assert(b("stats").farParts == 2)
    assert(a("update", V.zero) == 0 and b("update", V.zero) == 0)
    tick(0.2)
    assert(a("stats").farParts == 2 and b("stats").farParts == 0)
    for i, z in {30, 27.000002, 27, 30, 30.000002, 30, 27} do
        assert(a("update", V.new(0, 0, z)) == ({2, 2, 0, 0, 2, 2, 0})[i])
    end
    -- A partial failure must invalidate both the old and attempted positions.
    for _, retry in {V.new(0, 0, 27), far.Position} do
        world.failAt = world.clones + 2
        local ok, err = pcall(tick, 0.2)
        assert(not ok and string.find(err, "clone failed"))
        local swaps = world.swaps
        assert(a("update", retry) == (if retry == far.Position then 2 else 0))
        assert(world.swaps == swaps + 1)
    end
    local prior = checks
    tick(0.2) -- The manual retry already applied this camera position.
    assert(checks == prior + (if cached then 0 else 2))
    a("model").Destroying.fire()
    world.CurrentCamera.CFrame = C.identity
    prior = checks
    tick(1)
    assert(checks == prior and not world.Heartbeat.fire and not pcall(a, "update", V.zero))
    a("clear")
    b("clear")
    b("clear")
end

check(candidate, true)
print("Pack LOD checks passed")
local baseline = require("@lune/process").args[1]
if not baseline then return end
check(baseline, false)

local dt = V.new(1 / 60, 0, 0).X
local frames = {}
for i = 1, 1200 do frames[i] = C.new(0, 0, 25 + math.min(i, 1200 - i) / 60) end
local function sample(path, count, moving, expectedMountSwaps)
    local create, world = fixture(path, count)
    world.CurrentCamera = {CFrame = far}
    local scene = create("new")
    assert(scene("stats").farParts == count)
    assert(world.swaps == expectedMountSwaps and world.clones == count + expectedMountSwaps,
        "unexpected swaps or clones during distant mount")
    local tick = world.Heartbeat.fire
    local function batch()
        world.swaps = 0
        local start = os.clock()
        if moving then
            for _, frame in frames do
                world.CurrentCamera.CFrame = frame
                tick(dt)
            end
        else
            for _ = 1, #frames do tick(dt) end
        end
        local us = (os.clock() - start) * 1e6 / #frames
        return us, world.swaps, scene("stats").farParts
    end
    batch()
    return batch, scene
end

for _, count in {1, 108, 1024} do
    for _, moving in {false, true} do
        local before, a = sample(baseline, count, moving, count)
        local after, b = sample(candidate, count, moving, 0)
        local old, new, ratios = {}, {}, {}
        for i = 1, 7 do
            local x, y, m, n
            if i % 2 == 1 then
                old[i], x, m = before()
                new[i], y, n = after()
            else
                new[i], y, n = after()
                old[i], x, m = before()
            end
            assert(x == y and m == n and (moving or x == 0))
            ratios[i] = old[i] / new[i]
        end
        for _, times in {old, new, ratios} do table.sort(times) end
        print(string.format("%d %s %.4f -> %.4f us/heartbeat, paired median %.2fx",
            count, if moving then "moving" else "stationary", old[4], new[4], ratios[4]))
        a("clear")
        b("clear")
    end
end
