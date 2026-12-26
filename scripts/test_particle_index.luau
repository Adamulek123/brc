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
print("Particle index checks passed")
