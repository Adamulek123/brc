-- From the checkout root with Lune 0.10.4: lune run scripts/test_map_decode.luau
-- Exercise the whole player with raw map strings and a held pose, no geometry.
local fs,luau,rb=require("@lune/fs"),require("@lune/luau"),require("@lune/roblox")
local task=require("@lune/task")
local source=fs.readFile("studio/Scene.luau")
local function noop() end
local function map(byte,size)
    size=size or 128
    return {size=size,rgba=string.rep(byte,4*size*size)}
end
local function player(maps,rig,lighting)
    local packet={version=1,times={0},fps=1,particles={{}},maps=maps,rig=rig,lighting=lighting,
        parts={{poses={""},keys={1},levels={{}}}}}
    local api={decodes=0,writes=0,live=0,inputs=setmetatable({}, {__mode="v"})}
    api.Heartbeat={Connect=function(_,refresh) return {refresh=refresh,Disconnect=noop} end}
    function api:JSONDecode() return packet end
    function api:Base64Decode(bytes)
        if buffer.len(bytes)>0 then
            self.decodes+=1
            if self.fail=="decode" or self.fail==self.decodes then error("decode failed") end
            self.inputs[self.decodes]=bytes
        end
        return bytes
    end
    local function resource()
        api.live+=1
        return {Destroy=function(self)
            assert(not self.dead)
            self.dead=true
            api.live-=1
        end}
    end
    function api:CreateEditableImage()
        local image=resource()
        function image:WritePixelsBuffer(_,size,bytes)
            if api.fail=="write" then error("write failed") end
            assert(buffer.len(bytes)==4*size.X*size.Y)
            api.writes+=1
            self.pixels=buffer.create(buffer.len(bytes))
            buffer.copy(self.pixels,0,bytes)
        end
        return image
    end
    function api:CreateSurfaceAppearanceAsync(images)
        if self.fail=="surface" then error("surface failed") end
        if self.pause then
            self.pause=false
            self.paused,self.pendingImages=coroutine.running(),images
            coroutine.yield()
        end
        self.images=images
        return resource()
    end
    local function find() return {Name="prop",Value="",GetChildren=function() return {} end} end
    local create=luau.load(source,{environment={
        task=task,game={GetService=function() return api end},script={FindFirstChild=find,FindFirstChildWhichIsA=find},
        Instance={new=function() return {Destroying={Connect=noop},Destroy=noop} end},
        Content={fromObject=function(image) return image end},Enum=rb.Enum,
        Vector2=rb.Vector2,Vector3=rb.Vector3,CFrame=rb.CFrame,mountLamps=noop,seekLamps=noop,
        workspace={CurrentCamera={CFrame=rb.CFrame.new(1,0,0)}},
    }})()
    return function() return create("new") end,api
end

-- A paused mount has uploaded its maps but does not yet own a surface.
local maps={ColorMap=map("c"),NormalMap=map("n"),MetalnessMap=map("m"),RoughnessMap=map("m")}
local mount,api=player(maps)
api.pause=true
local a
task.spawn(function() a=mount() end)
assert(api.paused and not a and api.decodes==4 and api.writes==4)
local b=mount()
assert(api.decodes==6 and api.writes==8,"only the two equal maps should decode again")
assert(type(maps.MetalnessMap.rgba)=="string" and type(maps.RoughnessMap.rgba)=="string")
for name,image in api.pendingImages do
    local other=api.images[name]
    assert(image~=other and buffer.tostring(image.pixels)==buffer.tostring(other.pixels))
    buffer.writeu8(other.pixels,0,0)
    assert(buffer.readu8(image.pixels,0)~=0)
end
b("clear")
task.spawn(api.paused)
task.wait()
assert(a and api.live==5)
local c=mount()
assert(api.decodes==8 and api.writes==12 and buffer.tostring(api.images.ColorMap.pixels)==map("c").rgba)
a("clear") a("clear") c("clear")
assert(api.live==0)

for _,kind in {"decode","write","surface"} do
    local retry,state=player({ColorMap=map("x")})
    state.fail=kind
    local success,err=pcall(retry)
    assert(not success and err:find(kind.." failed") and state.live==0)
    state.fail=nil
    local owner=retry()
    assert(state.decodes==(if kind=="surface" then 1 else 2))
    state.fail="write"
    success,err=pcall(retry)
    assert(not success and err:find("write failed") and state.live==2)
    owner("clear")
    assert(state.live==0)
end

local small,tiny=player({NormalMap=map("n",32)})
local s1,s2=small(),small()
assert(tiny.decodes==2 and tiny.writes==2)
s1("clear") s2("clear")
assert(tiny.live==0)

-- Fitted color stays per camera while normal maps still decode in place.
local empty={origin={0,0,0},x={1,0,0},y={0,1,0},kernels="",lobes=""}
local mixed,mapsApi=player({ColorMap=map("c"),NormalMap=map("n")},nil,empty)
local m1,m2=mixed(),mixed()
assert(mapsApi.decodes==2 and mapsApi.writes==4)
m1("clear") m2("clear")
assert(mapsApi.live==0)

-- Keep the packet reachable while checking that only live connections hold inputs.
local function collect()
    local probe=setmetatable({}, {__mode="v"})
    for _=1,3 do
        probe[1]={}
        for _=1,16384 do
            buffer.create(2048)
            if not probe[1] then break end
        end
        assert(not probe[1],"GC did not run")
    end
end
local function fitted()
    local fit={origin={0,0,0},x={1,0,0},y={0,1,0},
        kernels=string.rep("\255",256),lobes=string.rep("\0",6).."\1\2\3"}
    return player({ColorMap=map("c")},nil,fit)
end
local lit,lights=fitted()
local l1=lit()
local firstImage=lights.images.ColorMap
local l2=lit()
assert(lights.decodes==3 and lights.writes==2 and firstImage~=lights.images.ColorMap)
assert(buffer.readstring(firstImage.pixels,0,4)=="defc")
l1("clear")
collect()
local l3=lit()
assert(lights.decodes==3 and buffer.readstring(lights.images.ColorMap.pixels,0,4)=="defc")
l2("clear") l3("clear")
collect()
assert(lights.live==0 and next(lights.inputs)==nil)
lit()("clear")
assert(lights.decodes==6)
for i=1,3 do
    local retry,state=fitted()
    state.fail=i
    local success,err=pcall(retry)
    assert(not success and err:find("decode failed") and state.live==0)
    retry()("clear")
    assert(state.decodes==i+3 and state.writes==1)
end

-- A rig still shares the surface until last clear.
local rig,shared=player({ColorMap=map("r")},{})
local r1,r2=rig(),rig()
assert(shared.decodes==1 and shared.writes==1)
r1("clear")
assert(shared.live==2)
r2("clear")
local r3=rig()
assert(shared.decodes==2 and shared.writes==2)
r3("clear")
assert(shared.live==0)
print("Map decode reuse, independent uploads, retries, lighting and rig sharing passed")
