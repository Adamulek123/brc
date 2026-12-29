-- lune run tests/test_wind_sign.luau (Lune 0.10.4). Real CFrame math, fixture services and instances.
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local R = require("@lune/roblox")
local C, V = R.CFrame, R.Vector3
local world = {GlobalWind = V.zero}
local tick, connections, client = nil, 0, true
local service = {
    IsClient = function() return client end,
    Heartbeat = {Connect = function(_, callback)
        assert(not tick)
        connections += 1
        tick = callback
        return {Disconnect = function()
            assert(tick == callback)
            tick = nil
        end}
    end},
}
local motion = luau.load(fs.readFile("studio/Motion/WindSign.luau"), {environment = {
    game = {GetService = function(_, key)
        assert(key == "RunService")
        return service
    end},
    CFrame = C, workspace = world,
}})()

local function instance(class, name, parent)
    local obj = {Name = name, Parent = parent, children = {}}
    function obj:IsA(want) return class == want end
    function obj:GetChildren() return self.children end
    if parent and parent ~= world then table.insert(parent.children, obj) end
    return obj
end

local origin = C.new(8, 2, -3) * C.Angles(0.1, 0.7, -0.3)
local rest = C.new(0.4, -2, 0.3) * C.Angles(-0.2, 0.6, 0.25)
local function sign()
    local model = instance("Model", "Sign", world)
    function model:IsDescendantOf(root) return self.Parent == root end
    local rail = instance("MeshPart", "Rail", model)
    local hinge = instance("Attachment", "Hinge", rail)
    local panel = instance("MeshPart", "Panel", model)
    rail.Anchored, panel.Anchored = true, true
    panel.CanCollide, panel.CanTouch, panel.CanQuery = false, false, false
    hinge.WorldCFrame = origin
    panel.pivot, panel.writes = origin * rest, 0
    function panel:GetPivot() return self.pivot end
    function panel:PivotTo(frame)
        self.pivot, self.writes = frame, self.writes + 1
    end
    return model, panel, hinge, rail
end

local function close(a, b)
    local expected = {b:GetComponents()}
    for i, x in {a:GetComponents()} do
        assert(math.abs(x - expected[i]) < 0.00002, "pivot mismatch")
    end
end

-- Failed setup must leave even the first Heartbeat unconnected.
local model, panel, hinge, rail = sign()
client = false
assert(not pcall(motion.attach, model))
client = true
for _, property in {"CanCollide", "CanTouch", "CanQuery"} do
    panel[property] = true
    assert(not pcall(motion.attach, model))
    panel[property] = false
end
rail.Anchored = false
assert(not pcall(motion.attach, model))
rail.Anchored = true
hinge.Name = "Wrong"
assert(not pcall(motion.attach, model))
hinge.Name = "Hinge"
instance("MeshPart", "Panel", model)
assert(not pcall(motion.attach, model))
table.remove(model.children)
assert(connections == 0 and not tick)

local stop = motion.attach(model)
assert(not pcall(motion.attach, model))
world.GlobalWind = origin.RightVector * 20
tick(1/30)
assert(panel.writes == 0)
stop()
stop()
assert(not tick)
close(panel.pivot, origin * rest)

-- Reproduce the first gust on a tilted rail. A long hitch advances only 100 ms.
local release = motion.attach(model)
stop() -- stale handle must not detach the new owner
world.GlobalWind = origin.LookVector * 200
local before = panel.writes
tick(1/60)
assert(panel.writes == before)
tick(1/60)
local function target(t)
    return math.rad(25) * (0.9 + 0.1 * math.sin(t * math.pi / 2))
end
local angle = target(1/30) * (1 - math.exp(-6/30))
close(panel.pivot, origin * C.Angles(angle, 0, 0) * rest)
tick(5)
angle += (target(1/30 + 0.1) - angle) * (1 - math.exp(-0.6))
close(panel.pivot, origin * C.Angles(angle, 0, 0) * rest)
assert(panel.writes == before + 2)

world.GlobalWind = -world.GlobalWind
for _ = 1, 120 do tick(1/30) end
local swing = origin:ToObjectSpace(panel.pivot) * rest:Inverse()
local x = swing:ToEulerAnglesXYZ()
assert(x < -0.3 and x >= -math.rad(25))
close(swing, C.Angles(x, 0, 0))
world.GlobalWind = V.zero
for _ = 1, 90 do tick(1/30) end
close(panel.pivot, origin * rest)
before = panel.writes
tick(1/30)
assert(panel.writes == before)
hinge.WorldCFrame = C.new(-2, 4, 3) * C.Angles(0, -0.4, 0)
tick(1/30)
close(panel.pivot, hinge.WorldCFrame * rest)
world.GlobalWind = hinge.WorldCFrame.LookVector * 20
tick(1/30)
release()
close(panel.pivot, hinge.WorldCFrame * rest)
assert(not tick)

-- One shared update, hard cap, automatic removal and slot reuse.
local base = connections
local signs = {}
for i = 1, 32 do
    local m, p, h = sign()
    signs[i] = {model = m, panel = p, hinge = h, stop = motion.attach(m)}
end
assert(connections == base + 1 and not pcall(motion.attach, sign()))
world.GlobalWind = origin.LookVector * 10
tick(1/30)
for _, s in signs do assert(s.panel.writes == 1) end
signs[1].model.Parent = nil
signs[2].hinge.Parent = nil
signs[3].panel.Parent = nil
signs[4].panel.CanTouch = true
tick(1/30)
close(signs[1].panel.pivot, origin * rest)
close(signs[2].panel.pivot, origin * rest)
for i = 3, 4 do assert(signs[i].panel.writes == 1) end
local last = motion.attach(sign())
for _, s in signs do s.stop() end
assert(tick and connections == base + 1)
last()
assert(not tick)
-- Removing the last group without an explicit stop must disconnect too.
local solo = sign()
local dispose = motion.attach(solo)
solo.Parent = nil
tick(1/30)
assert(not tick)
dispose()
print("WindSign offline fixture passed")
