-- From the checkout root: lune run scripts/test_deferred_cloth.luau
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local rb = require("@lune/roblox")

-- Drive the same private player across mounts. Stand in for a solver with
-- one point so the queued callback is the only possible owner after clear.
local function noop() end
local function connect(signal,callback)
    signal.callback=callback
    return {Disconnect=function() signal.callback=nil end}
end
local scene = {version=1,times={0},fps=1,maps={},particles={{}},
    parts={{levels={{}},poses={""},keys={1}}}}
local duringBuild,failSeek
local services = {
    Heartbeat={Connect=connect},
    JSONDecode=function() return scene end,
    Base64Decode=noop,
    CreateSurfaceAppearanceAsync=function()
        if duringBuild then duringBuild() end
        return {Destroy=noop}
    end,
}
local queued,writes = {},{}
local weak = setmetatable({}, {__mode="v"})
local env = {
    game={GetService=function() return services end},
    script={FindFirstChild=function() return {Value="",GetChildren=function() return {} end} end},
    Instance={new=function() return {Destroying={Connect=connect},Destroy=noop} end},
    CFrame=rb.CFrame,Vector3=rb.Vector3,Enum=rb.Enum,workspace={},
    mountLamps=noop,moveShapes=noop,
    seekLamps=function() assert(not failSeek,"failed initial seek") end,
    clothState=function()
        local mesh={SetPosition=function(_,id,v) assert(id==1) table.insert(writes,v) end}
        local point={x=rb.Vector3.zero,refs={{mesh,{id=1}}}}
        weak.point=point
        return {points={point}}
    end,
    task={spawn=require("@lune/task").spawn,wait=coroutine.yield,
        defer=function(f) table.insert(queued,coroutine.create(f)) end},
}
local source = fs.readFile("studio/Scene.luau"):split("local inspect,abandoned=player()")[1]
local handle = luau.load(source.."return player()",{environment=env})()
local function mount()
    handle("sheet",1,{live=true})
    return table.remove(queued,1)
end
local function resume(co,expected)
    local ok,msg=coroutine.resume(co)
    assert(ok,msg)
    assert(coroutine.status(co)==expected)
end
local function released()
    for _=1,16384 do
        buffer.create(2048)
        if not weak.point then return end
    end
    error("queued upload retained a cleared cloth point")
end

local early=mount()
handle("clear")
released()
resume(early,"dead")

local old=mount()
local destroy=handle("model").Destroying.callback
resume(old,"suspended")
duringBuild=function()
    destroy()
    resume(old,"dead")
end
local current=mount()
duringBuild=nil
destroy()
handle("play")
for _=1,6 do resume(current,"suspended") end
assert(#writes==0)
handle("stop")
weak.point.x=rb.Vector3.yAxis
resume(current,"dead")
assert(#writes==1 and writes[1]==rb.Vector3.yAxis)

local external=mount()
resume(external,"suspended")
handle("model").Destroying.callback()
released()
resume(external,"dead")

failSeek=true
local ok,msg=pcall(mount)
assert(not ok and string.find(msg,"failed initial seek"))
released()
resume(table.remove(queued,1),"dead")
assert(#writes==1)

-- A newer mount can finish while the first one is awaiting an asset.
-- The first upload must not adopt the newer mount's identity.
failSeek=false
local nested
duringBuild=function()
    duringBuild=nil
    nested=mount()
end
local superseded=mount()
resume(superseded,"dead")
handle("play")
for _=1,6 do resume(nested,"suspended") end
resume(nested,"dead")
assert(#writes==1)
handle("clear")
print("Deferred cloth checks passed")
