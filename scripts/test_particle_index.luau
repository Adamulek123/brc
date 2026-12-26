-- From the checkout root: lune run scripts/test_particle_index.luau
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local rb = require("@lune/roblox")

-- Use the real player and vector math with a held pose and no geometry.
local factory = luau.load([[
local game,script,Instance,CFrame,Vector3,Color3,Enum,mountLamps,seekLamps = ...
]] .. fs.readFile("studio/Scene.luau"), {environment = {task = require("@lune/task")}})
local function noop() end
local function player(frames)
    local scene = {version=1,times={},fps=1,maps={},particles=frames,
        parts={{poses={""},keys=table.create(#frames,1),levels={{}}}},
        byId="user data",particleIndex="user data"}
    for i=1,#frames do scene.times[i]=i end
    local services = {
        JSONDecode=function() return scene end,
        Base64Decode=noop,
        CreateSurfaceAppearanceAsync=function() return {Destroy=noop} end,
    }
    local script = {
        FindFirstChildWhichIsA=function() return {Name="clip"} end,
        FindFirstChild=function() return {Value="",GetChildren=function() return {} end} end,
    }
    local instance = {new=function(kind)
        if kind=="Model" then return {Destroying={Connect=noop},Destroy=noop,parts={}} end
        return setmetatable({}, {__newindex=function(part,key,value)
            if key=="Parent" then table.insert(value.parts,part) end
            rawset(part,key,value)
        end})
    end}
    return factory({GetService=function() return services end},script,instance,rb.CFrame,
        rb.Vector3,rb.Color3,rb.Enum,noop,noop),scene
end

-- Count ID reads on right-hand samples without exposing the cache to callers.
local reads = 0
local function target(x)
    return setmetatable({[2]=x,[3]=0,[4]=0,[5]=0.5}, {__index=function(_,key)
        assert(key==1)
        reads+=1
        return "__index"
    end})
end
local left = {{"__index",2,0,0,0.25},{"gone",3,0,0,0.25}}
local api,scene = player({left,{target(4),target(8)},{},left,{target(12)}})
local a = api("new")
local parts = a("model").parts
assert(#parts==2 and parts[1].Position==rb.Vector3.new(2,0,0))
assert(reads==3, "mount must index every sample")
local b = api("new",{pivot=rb.CFrame.new(10,0,0)})
assert(reads==3, "second handle rebuilt the particle index")
assert(b("model").parts[1].Position==rb.Vector3.new(12,0,0))
a("seek",3.5)
assert(reads==3 and parts[1].Position==rb.Vector3.new(7,0,0))
a("seek",2)
assert(parts[1].Transparency==1)
a("seek",0.5)
assert(parts[1].Position==rb.Vector3.new(5,0,0) and parts[1].Size==rb.Vector3.one*0.75)
assert(parts[2].Position==rb.Vector3.new(3,0,0) and parts[2].Size==rb.Vector3.one*0.5)
a("clear")
b("seek",3.5)
assert(reads==3 and b("model").parts[1].Position==rb.Vector3.new(17,0,0))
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

-- Compare arbitrary jumps with a fresh last-ID-wins lookup at every seek.
local function check(rows)
    local frames = {}
    for i,ids in rows do
        local frame = {}
        for j,id in ids do frame[j] = {id,10*i+j,0,0,0.25} end
        frames[i] = frame
    end
    local make = player(frames)
    local h = make("new")
    local pool = h("model").parts
    for _,i in {#rows,2,1,3,2,#rows,1,4,4,3} do
        h("seek",i-0.5)
        local right = {}
        for _,q in frames[math.min(i+1,#rows)] do right[q[1]] = q end
        for j,part in pool do
            local p = frames[i][j]
            if p then
                local q = right[p[1]] or p
                local x = if i==#rows then p[2] else (p[2]+q[2])/2
                assert(part.Transparency==0 and part.Position.X==x)
            else
                assert(part.Transparency==1)
            end
        end
        assert(#pool>=#frames[i])
    end
    h("clear")
end
check({{"a","b","c","d"},{"b","c","d","e"},{"d"},{},{},{"x","y"}})
check({{"a","b","c"},{"b","c","a"},{"a","c","b"},{"c","a","a"}})
check({{"a","b","c"},{"a","c","b"},{"b","a"},{"x","b"}})
check({{"a","b"},{"b","b"},{"b","a","b"},{}})
check({{"x","y"},{"new","x","y"},{"y","z"},{"z","y"}})

check({{"a","b","u","v"},{"b","c","v","w"},{"b","c","v","w"},{"c","d","w","x"},{}})
check({{1,2,3},{3,2,2},{false,3,2},{2,3}})
check({{"a","b"},{"b","a","a"},{"a","b"},{"b","a"}})

-- A rolling interval needs no ID read at seek. The final self-seek still does.
reads = 0
local rolling = player({{left[2],target(2)},{target(4)},{target(8)}})
local handle = rolling("new")
handle("seek",0.5)
assert(reads==3 and handle("model").parts[2].Position.X==3)
handle("seek",2)
assert(reads==4 and handle("model").parts[1].Position.X==8)
handle("clear")

-- A missing interior particle breaks both adjacent shifts. The next interval
-- must still match by slot, even across arbitrary jumps and a second mount.
reads = 0
local function row(x)
    return {{"a",1,0,0,0.25},target(x),{"b",3,0,0,0.25}}
end
local gap = player({row(2),{{"a",1,0,0,0.25},{"b",3,0,0,0.25}},row(6),row(10),{}})
local first = gap("new")
local second = gap("new")
first("seek",2.5)
assert(first("model").parts[2].Position.X==8)
second("seek",0.5)
assert(second("model").parts[2].Position.X==2)
assert(reads==3,"gap or recovered interval read source IDs at seek")
first("clear")
second("clear")

-- The largest encodable slot is valid. Wider targets must not wrap to zero.
for _,width in {65535,65536} do
    local wide = table.create(width,{"other",3,0,0,0.25})
    wide[width] = {"__index",8,0,0,0.25}
    local make = player({left,wide,{}})
    local h = make("new")
    h("seek",0.5)
    assert(h("model").parts[1].Position.X==5)
    h("clear")
end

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
