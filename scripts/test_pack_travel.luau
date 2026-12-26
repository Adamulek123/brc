-- From the checkout root with Lune 0.10.4: lune run scripts/test_pack_travel.luau
local R = require("@lune/roblox")
local C, V = R.CFrame, R.Vector3
local far = C.new(0, 0, 500)
local function noop() end
local function connect(signal, callback)
    signal.fire = callback
    return {Disconnect = function() signal.fire = nil end}
end

local function mountPivots(distance, pivots, fixed)
    local world = {Heartbeat = {Connect = connect}, clones = 0, swaps = 0}
    local placements = {}
    for i = 1, #pivots do placements[i] = {0, 0, 0, 0} end
    local source = {
        kind = "pack", version = 1, lod_distance = distance, maps = {},
        assets = {{maps = {}, parts = {{mesh = 1}}}},
        groups = {{asset = 1, placements = placements}},
        meshes = {{pose = "", indices = {}, far = if fixed then nil else {}}},
    }
    local function clone()
        world.clones += 1
        assert(world.clones ~= world.failAt, "clone failed")
        return {Destroy = function()
            world.swaps += 1
            if world.onDestroy then world.onDestroy() end
        end}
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
    local create = require("@lune/luau").load(require("@lune/fs").readFile("studio/Pack.luau"), {environment = env})()
    -- Observe pivot reads without changing the module.
    world.reads = 0
    local index = 0
    local origin = setmetatable({}, {__mul = function()
        index += 1
        local p = pivots[index]
        return setmetatable({}, {
            __mul = function(self) return self end,
            __index = function(_, key)
                assert(key == "Position")
                world.reads += 1
                return p
            end,
        })
    end})
    return create("new", {pivot = origin}), world
end

local function mount(distance, last, fixed)
    local pivots = table.create(16, V.zero)
    pivots[16] = last
    return mountPivots(distance, pivots, fixed)
end

local scene, world = mount(30, V.new(40, 0, 0))
assert(scene("stats").farParts == 0 and world.reads == 0)
world.CurrentCamera = {CFrame = far}
local tick = world.Heartbeat.fire
tick(0.2)
assert(scene("stats").farParts == 16 and world.swaps == 16)
world.CurrentCamera.CFrame = C.new(0, 0, 501)
tick(0.2)
local reads = world.reads
for _, axis in {V.xAxis, V.yAxis, V.zAxis} do
    for _, sign in {-1, 1} do
        assert(scene("update", axis * sign * 100) == 16)
    end
end
assert(world.reads == reads and world.swaps == 16)

-- The last pivot extends the bounds. At the outer limit, use the normal hysteresis loop.
for i, x in {70, 67, 70, 70.00001} do
    assert(scene("update", V.new(x, 0, 0)) == ({16, 15, 15, 16})[i])
    assert(world.reads == reads + 16 * i)
end
-- After one successful swap the stale count still says all far. Repair at a new distant position.
world.failAt = world.clones + 2
local ok, err = pcall(scene, "update", V.zero)
assert(not ok and string.find(err, "clone failed"))
local swaps = world.swaps
assert(scene("update", far.Position) == 16 and world.swaps == swaps + 1)
assert(scene("update", V.new(0/0, 0, 500)) == 0)
assert(scene("update", far.Position) == 16)
scene("clear")

-- A Destroying callback can change parts already visited by the outer scan.
local nested, events = mount(30, V.zero)
events.onDestroy = function()
    if events.swaps == 16 then
        events.onDestroy = nil
        assert(nested("update", V.zero) == 0)
    end
end
assert(nested("update", far.Position) == 1 and events.swaps == 31)
swaps = events.swaps
assert(nested("update", -far.Position) == 16 and events.swaps == swaps + 15)
-- A later clone failure must not leave the nested call's position cached either.
events.onDestroy = function()
    events.onDestroy = nil
    assert(nested("update", far.Position) == 16)
end
events.failAt = events.clones + 2
ok, err = pcall(nested, "update", V.zero)
assert(not ok and string.find(err, "clone failed"))
swaps = events.swaps
assert(nested("update", far.Position) == 16 and events.swaps == swaps + 1)
nested("clear")

-- A near walk builds bounds once. A failed departure leaves the all-near count stale.
local near, walk = mount(30, V.new(12, -9, 0))
assert(near("update", V.zero) == 0 and walk.reads == 16)
assert(near("update", V.xAxis) == 0 and walk.reads == 32)
for _, axis in {V.xAxis, V.yAxis, V.zAxis} do
    assert(near("update", -axis) == 0 and walk.reads == 32)
end
walk.failAt = walk.clones + 2
ok, err = pcall(near, "update", far.Position)
assert(not ok and string.find(err, "clone failed"))
assert(near("update", V.zero) == 0 and walk.swaps == 2)
-- The final pivot is exactly 30 away, then just outside. It stays far until 27.
local edge = V.new(-12, 9, 0)
assert(near("update", edge) == 0)
assert(near("update", V.new(-12, 9, 0.02)) == 1)
assert(near("update", edge) == 1)
assert(near("update", V.new(-15, -9, 0)) == 0)
near("clear")

-- Compare every update and swap count to an unconditional per-pivot scan.
local function compare(distance, pivots, positions)
    local handle, counters = mountPivots(distance, pivots)
    local flags = table.create(#pivots, false)
    local changes = 0
    for _, position in positions do
        local count = 0
        for i, pivot in pivots do
            local limit = distance * (if flags[i] then 0.9 else 1)
            local distant = (pivot - position).Magnitude > limit
            if flags[i] ~= distant then changes += 1 end
            flags[i] = distant
            if distant then count += 1 end
        end
        assert(handle("update", position) == count and counters.swaps == changes)
    end
    handle("clear")
end

math.randomseed(631)
local function point(scale)
    return V.new(math.random() - 0.5, math.random() - 0.5, math.random() - 0.5) * scale
end
for _, n in {7, 8, 41} do
    local pivots, positions = {}, {}
    for i = 1, n do pivots[i] = point(30) end
    for i = 1, 400 do
        positions[i] = point(({4, 4, 60, 300})[i % 4 + 1])
    end
    compare(30, pivots, positions)
end
-- Finite endpoints can overflow when their difference is squared.
local large = V.new(1.1e19, 0, 0)
compare(3e19, table.create(8, large), {V.zero, -large, large})
compare(1e-22, table.create(8, V.zero), {V.zero, V.new(1e-23, 0, 0), V.new(2e-22, 0, 0)})
for _, x in {math.huge, 0/0} do
    local bad = V.new(x, 0, 0)
    local pivots = table.create(8, V.zero)
    compare(30, pivots, {V.zero, V.xAxis, bad, far.Position, V.zero})
    pivots[8] = bad
    compare(30, pivots, {V.zero, V.xAxis, far.Position, V.zero})
end

local tiny = mount(1e-30, V.zero)
assert(tiny("update", far.Position) == 16)
assert(tiny("update", V.new(1e-25, 0, 0)) == 0)
tiny("clear")

local invalid, probe = mount(30, V.new(math.huge, 0, 0))
assert(invalid("update", far.Position) == 16)
assert(invalid("update", -far.Position) == 16)
reads = probe.reads
assert(invalid("update", V.new(100, 0, 0)) == 16 and probe.reads == reads + 16)
invalid("clear")

local fixed, idle = mount(nil, V.zero, true)
assert(not idle.Heartbeat.fire and fixed("update", far.Position) == 0 and idle.reads == 0)
fixed("clear")
print("Pack LOD travel checks passed")
