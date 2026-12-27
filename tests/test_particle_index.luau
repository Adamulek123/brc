local rb = require("@lune/roblox")
local fixture = require("./particle_fixture")
local player, check = fixture.player, fixture.check
local samples = fixture.samples()
local left, target = samples.left, samples.target

local api,scene = player({left,{target(4),target(8)},{},left,{target(12)}})
local a = api("new")
local parts = a("model").parts
assert(#parts==2 and parts[1].Position==rb.Vector3.new(2,0,0))
assert(samples.reads==3, "mount must index every sample")
local b = api("new",{pivot=rb.CFrame.new(10,0,0)})
assert(samples.reads==3, "second handle rebuilt the particle index")
assert(b("model").parts[1].Position==rb.Vector3.new(12,0,0))
a("seek",3.5)
assert(samples.reads==3 and parts[1].Position==rb.Vector3.new(7,0,0))
a("seek",2)
assert(parts[1].Transparency==1)
a("seek",0.5)
assert(parts[1].Position==rb.Vector3.new(5,0,0) and parts[1].Size==rb.Vector3.one*0.75)
assert(parts[2].Position==rb.Vector3.new(3,0,0) and parts[2].Size==rb.Vector3.one*0.5)
a("clear")
b("seek",3.5)
assert(samples.reads==3 and b("model").parts[1].Position==rb.Vector3.new(17,0,0))
assert(scene.byId=="user data" and scene.particleIndex=="user data")
b("clear")

-- Even an empty start must reject a malformed late frame on every mount.
local bad = {nil,8,0,0,0.5}
local retry = player({{},left,{{"__index",4,0,0,0.5},bad}})
assert(not pcall(retry,"new"))
assert(not pcall(retry,"new"), "failed mount published a partial index")
bad[1]="__index"
local fixed = retry("new")
fixed("seek",1.5)
assert(fixed("model").parts[1].Position==rb.Vector3.new(5,0,0))
fixed("clear")

check({{"a","b","c","d"},{"b","c","d","e"},{"d"},{},{},{"x","y"}})
check({{"a","b","c"},{"b","c","a"},{"a","c","b"},{"c","a","a"}})
check({{"a","b","c"},{"a","c","b"},{"b","a"},{"x","b"}})
check({{"a","b"},{"b","b"},{"b","a","b"},{}})
check({{"x","y"},{"new","x","y"},{"y","z"},{"z","y"}})

-- A rolling interval needs no ID read at seek. The final self-seek still does.
samples.reads = 0
local rolling = player({{left[2],target(2)},{target(4)},{target(8)}})
local handle = rolling("new")
handle("seek",0.5)
assert(samples.reads==3 and handle("model").parts[2].Position.X==3)
handle("seek",2)
assert(samples.reads==4 and handle("model").parts[1].Position.X==8)
handle("clear")

-- Malformed IDs inside a rolling run must fail before the cache is published.
for _,invalid in {0/0, "missing"} do
    local p = {invalid,1,0,0,0.25}
    if invalid=="missing" then p[1]=nil end
    local make = player({left,{{"gone",2,0,0,0.25},p,{"end",3,0,0,0.25}},left})
    assert(not pcall(make,"new"))
    p[1]="fixed"
    make("new")("clear")
end
print("Particle index checks passed")
