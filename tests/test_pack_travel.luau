local R = require("@lune/roblox")
local C, V = R.CFrame, R.Vector3
local far = C.new(0, 0, 500)
local loadPack = require("./pack_fixture")

local function mountPivots(distance, pivots, fixed)
    local placements = table.create(#pivots, {0, 0, 0, 0})
    local create, world = loadPack("studio/Pack.luau", placements, distance, fixed)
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

-- A synchronous removal or addition listener can refresh the very same switch.
-- Count replacements as well as LOD, since a leaked part is absent from stats.
for _, event in {"onDestroy", "onParent"} do
    local create, signals = loadPack("studio/Pack.luau", {{0, 0, 0, 0}}, 30)
    local handle = create("new")
    for i = 1, 32 do
        local position = if i % 2 == 1 then far.Position else V.zero
        signals[event] = function()
            signals[event] = nil
            assert(handle("update", position) == i % 2)
        end
        assert(handle("update", position) == i % 2 and not signals[event])
        assert(signals.clones == i + 1 and signals.swaps == i)
    end
    -- Different requests still see their own detail. The outer swap finishes
    -- last, so the next update must not reuse the nested position.
    local clones = signals.clones
    signals[event] = function()
        signals[event] = nil
        assert(handle("update", far.Position) == 1)
        assert(handle("update", V.zero) == 0)
    end
    assert(handle("update", far.Position) == 1 and not signals[event])
    assert(handle("update", V.zero) == 0 and signals.clones == clones + 2)
    -- An interrupted swap must release its reservation and invalidate the cache.
    clones = signals.clones
    signals[event] = function()
        signals[event] = nil
        assert(handle("update", far.Position) == 1)
        error("swap failed")
    end
    ok, err = pcall(handle, "update", far.Position)
    assert(not ok and string.find(err, "swap failed"))
    assert(handle("update", far.Position) == 1 and signals.clones == clones + 2)
    handle("clear")
end

-- A persistent listener must not start another swap for each remaining piece.
for _, event in {"onDestroy", "onParent"} do
    local handle, signals = mountPivots(30, table.create(128, V.zero))
    local calls, depth, peak = 0, 0, 0
    for _, position in {far.Position, V.zero} do
        local expected = if position == V.zero then 0 else 128
        signals[event] = function()
            calls += 1
            depth += 1
            peak = math.max(peak, depth)
            assert(handle("update", position) == expected)
            assert(handle("stats").farParts == 128 - expected)
            depth -= 1
        end
        assert(handle("update", position) == expected)
        assert(handle("stats").farParts == expected)
    end
    assert(signals.reads <= 6 * 128, "repeated projection scans")
    assert(peak == 1, "recursive LOD swap")
    assert(calls == 256 and signals.clones == 384 and signals.swaps == 256)
    -- A clone can fail between listeners. Retrying the same position must
    -- finish the swaps, even when the previous callback projected all far.
    signals[event] = function() assert(handle("update", far.Position) == 128) end
    signals.failAt = signals.clones + 4
    local success, message = pcall(handle, "update", far.Position)
    assert(not success and string.find(message, "clone failed"))
    assert(handle("stats").farParts == 0 and signals.swaps == 259)
    assert(handle("update", far.Position) == 128 and signals.swaps == 384)
    signals[event] = nil
    assert(handle("update", V.zero) == 0)
    -- A different camera can change pieces the original scan already visited.
    local last = signals.swaps + 128
    signals[event] = function()
        assert(handle("update", far.Position) == 128)
        if signals.swaps == last then
            signals[event] = nil
            assert(handle("update", V.zero) == 0)
            assert(handle("update", far.Position) == 128)
        end
    end
    assert(handle("update", far.Position) == 128 and not signals[event])
    -- Closing on a later listener must also detach the pending projection.
    local closing = signals.swaps + 3
    signals[event] = function()
        assert(handle("update", V.zero) == 0)
        if signals.swaps == closing then
            signals[event] = nil
            handle("clear")
        end
    end
    handle("update", V.zero)
    assert(not pcall(handle, "stats"))
end

-- A failed swap has no known detail. During a retry inside the band,
-- another camera can temporarily set the pending switch to far. The
-- retry still installs near, so later listeners must see one fewer.
for _, event in {"onDestroy", "onParent"} do
    local pivots = table.create(8, V.new(-10, 0, 0))
    pivots[1] = V.zero
    local handle, signals = mountPivots(30, pivots)
    signals[event] = function()
        signals[event] = nil
        assert(handle("update", far.Position) == 8)
        error("interrupted")
    end
    local success, message = pcall(handle, "update", far.Position)
    assert(not success and string.find(message, "interrupted"))
    local retry = V.new(29, 0, 0)
    local calls = 0
    signals[event] = function()
        calls += 1
        if calls == 1 then assert(handle("update", V.new(-31, 0, 0)) == 1) end
        assert(handle("update", retry) == (if calls == 1 then 8 else 7))
    end
    assert(handle("update", retry) == 7 and calls == 8)
    handle("clear")
end

-- A mixed walk only needs exact distances around the hysteresis band.
-- Count subtractions as static positions may already be cached.
for _, event in {"onDestroy", "onParent"} do
    local probes, pivots = 0, {}
    for i = 1, 128 do
        local pivot = V.new(if i <= 32 then 0 elseif i <= 34 then 30 else 90, 0, 0)
        pivots[i] = setmetatable({}, {__sub = function(_, position)
            probes += 1
            return pivot - position
        end})
    end
    local handle, signals = mountPivots(30, pivots)
    assert(handle("update", V.zero) == 94)
    assert(handle("update", V.xAxis) == 94)
    probes = 0
    assert(handle("update", V.xAxis * 7) == 94 and probes == 2)
    probes = 0
    assert(handle("update", V.xAxis * 7.000001) == 94 and probes == 128)
    assert(handle("update", V.zero) == 94)
    assert(handle("update", V.xAxis) == 94)

    -- Two same-camera calls exercise both projection paths. A different
    -- camera then changes the skipped prefix and suffix of the outer scan.
    signals[event] = function()
        signals[event] = nil
        assert(handle("update", -V.xAxis) == 96)
        assert(handle("update", -V.xAxis) == 96)
        assert(handle("update", V.xAxis * 90) == 34)
    end
    assert(handle("update", -V.xAxis) == 128 and not signals[event])
    assert(handle("update", -V.xAxis) == 96)
    assert(handle("update", V.xAxis * 3) == 94)
    assert(handle("update", V.xAxis) == 94)
    signals.failAt = signals.clones + 2
    local success, message = pcall(handle, "update", -V.xAxis)
    assert(not success and string.find(message, "clone failed"))
    probes = 0
    assert(handle("update", V.xAxis * 3) == 94 and probes == 128)
    handle("clear")
end

-- A removed model must not receive the prepared replacement.
local create, signals = loadPack("studio/Pack.luau", {{0, 0, 0, 0}}, 30)
local removed = create("new")
signals.onDestroy = function()
    signals.onDestroy = nil
    removed("model").Destroying.fire()
end
signals.onParent = function() error("parented after clear") end
removed("update", far.Position)
assert(signals.swaps == 2 and not pcall(removed, "stats"))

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

-- Anchor a mixed pack at zero, then move the full reuse distance.
-- The gap grows from 25 to 31 (switch to far) or shrinks from 32 to 26 (return to near).
local band = table.create(64, V.zero)
band[64] = V.xAxis * 90
band[63] = V.xAxis * 25
compare(30, band, {V.xAxis, V.zero, V.xAxis * -6})
band[63] = V.xAxis * 32
compare(30, band, {V.xAxis, V.zero, V.xAxis * 6})

math.randomseed(631)
local function point(scale)
    return V.new(math.random() - 0.5, math.random() - 0.5, math.random() - 0.5) * scale
end
for _, n in {7, 8, 41, 128} do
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
