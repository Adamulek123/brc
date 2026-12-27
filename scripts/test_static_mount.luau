-- From the checkout root: lune run scripts/test_static_mount.luau (Lune 0.10.4).
-- Exercise the shipped player with synthetic packets and counted asset stand-ins.
local fs,luau,rb=require("@lune/fs"),require("@lune/luau"),require("@lune/roblox")
local task=require("@lune/task")
local source={}
for _,name in {"SurfaceContacts","Contacts","Dynamics","Lamps","Scene"} do
    table.insert(source,fs.readFile("studio/"..name..".luau"))
end
local live,meshes,writes=0,0,0
local api={}
local mt={__index=api,__newindex=function(self,key,value)
    if key=="Parent" and value and value.children then table.insert(value.children,self) end
    rawset(self,key,value)
end}
local function make(kind)
    live+=1
    return setmetatable({kind=kind,children={}},mt)
end
function api:Destroy()
    assert(not self.dead)
    self.dead=true
    if self.callback then self.callback() end
    for _,child in self.children do child:Destroy() end
    live-=1
end
function api:Clone()
    assert(not self.dead)
    local copy=table.clone(self)
    live+=1
    copy.Parent=nil
    copy.children={}
    for _,child in self.children do child:Clone().Parent=copy end
    return copy
end
function api:Connect(f) self.callback=f return self end
function api:Disconnect() self.callback=nil end
api.Heartbeat={Connect=function() return {Disconnect=function() end} end}
function api:Base64Decode(b) return b end -- raw buffers encoded as strings in this fixture
function api:WritePixelsBuffer(_,_,data) writes+=buffer.len(data) end
function api:CreateEditableImage() return make("image") end
function api:CreateEditableMesh()
    meshes+=1
    local mesh=make("mesh")
    mesh.points={}
    return mesh
end
function api:AddVertex(p) table.insert(self.points,p) return #self.points end
function api:GetPosition(i) return self.points[i] end
function api:SetPosition(i,p) self.points[i]=p end
function api:AddUV() return 1 end
api.AddNormal,api.AddTriangle=api.AddUV,api.AddUV
function api:SetNormal() end
api.SetFaceNormals,api.SetFaceUVs=api.SetNormal,api.SetNormal
function api:CreateDataModelContentAsync() return true,{frozen=true} end
function api:CreateSurfaceAppearanceAsync(maps)
    local surface=make("surface")
    surface.image=maps.ColorMap
    return surface
end
function api:CreateMeshPartAsync(content)
    local part=make("part")
    part.content=content
    return part
end

local function triangle()
    local pose=buffer.create(36)
    buffer.writei16(pose,12,16383)
    buffer.writei16(pose,26,16383)
    return {name="tri",levels={{0,1,2},{0,2,1}},uv={{0,0},{1,0},{0,1}},
        poses={buffer.tostring(pose)},keys={1,1}}
end
local function player(change)
    local packet={version=1,times={0,1},fps=1,particles={{},{}},colliders={},parts={triangle()},
        maps={ColorMap={size=1,rgba="rgba"}},center={0,0,0},scale=1}
    if change then change(packet,packet.parts[1]) end
    local function find() return {Name="prop",Value="",GetChildren=function() return {} end} end
    local env={script={FindFirstChild=find,FindFirstChildWhichIsA=find},workspace={},
        game={GetService=function(_,name)
            if name=="HttpService" then return {JSONDecode=function() return packet end} end
            return api
        end},Instance={new=function(kind) local x=make(kind) x.Destroying=x return x end},
        Enum={AlphaMode={},CollisionFidelity={},CreateContentResult={Success=true},Material={},PartType={}},
        Content={fromObject=function(x) return x end},task=task,
        CFrame=rb.CFrame,Vector3=rb.Vector3,Vector2=rb.Vector2,Color3=rb.Color3}
    return luau.load(table.concat(source,"\n"),{environment=env})()
end
local function part(h) return h("model").children[1] end
local function image(h) return part(h).children[1].image end
local function clear(...)
    for _,h in {...} do h("clear") h("clear") end
    assert(live==0,"leaked resources: "..live)
end

local shared={shareStatic=true}
local create=player()
local a=create("new",shared)
local pivot=rb.CFrame.new(2,3,4)
local b=create("new",{shareStatic=true,pivot=pivot})
assert(a("model")~=b("model") and part(a)~=part(b) and part(b).CFrame==pivot)
assert(part(a).children[1]~=part(b).children[1] and image(a)==image(b))
assert(part(a).content==part(b).content and part(b).content.points[2]==rb.Vector3.xAxis)
part(a).Name="changed"
local private=create("new")
local other=create("new",{shareStatic=false})
assert(part(private).content~=part(b).content and image(private)~=image(b))
assert(part(other).content~=part(b).content and image(other)~=image(b))
assert(part(other).content~=part(private).content and image(other)~=image(private))
part(private).content:SetPosition(2,rb.Vector3.zero)
assert(part(b).content.points[2]==rb.Vector3.xAxis and part(other).content.points[2]==rb.Vector3.xAxis)
local lod=create("new",{shareStatic=true,level=2})
assert(part(lod).content~=part(b).content and image(lod)==image(b))
local frozen=create("new",{shareStatic=true,freezeStatic=true})
assert(part(frozen).content.frozen and image(frozen)~=image(b))
a("model"):Destroy()
local c=create("new",shared)
assert(part(c).Name=="tri" and part(c).content==part(b).content and b("seek",0.5)==0.5)
local mesh,map=part(b).content,image(b)
clear(a,b,c,private,other,lod,frozen)
assert(mesh.dead and map.dead)
local reload=create("new",shared)
assert(part(reload).content~=mesh and image(reload)~=map)
clear(reload)

local fit={origin={0,0,0},x={1,0,0},y={0,1,0},kernels="",lobes=""}
for _,change in {
    function(s) s.lighting=fit end,
    function(s) s.lighting=fit s.rig={} end,
    function(s) s.bones={root={}} end,
    function(s) s.obstacles={{}} end,
    function(s) s.colliders={{0,0,0,1}} end,
    function(s) s.particles[2]={{"p",0,0,0,1}} end,
    function(_,p) p.skin={} end,
    function(_,p) p.mesh_collider=true end,
    function(_,p) p.poses[5]=p.poses[1] end,
    function(_,p) p.keys[3]=2 end,
    function(s) local p=triangle() p.poses[2]=string.rep("\0",36) p.keys[2]=2 s.parts[2]=p end,
} do
    local new=player(change)
    local opts={shareStatic=true,sampled=true}
    local x,y=new("new",opts),new("new",opts)
    assert(image(x)~=image(y) and part(x).content~=part(y).content)
    x("seek",1)
    clear(x,y)
end
local cloth=player(function(_,p) p.cloth={{1,1},{2,0},{3,0}} end)
local opts={shareStatic=true,live=true}
local x,y=cloth("new",opts),cloth("new",opts)
x("step",1/60)
assert(x("stats").steps==1 and y("stats").steps==0 and image(x)~=image(y))
assert(part(x).content.points[2]~=part(y).content.points[2])
clear(x,y)

local rig=player(function(s)
    local key={frame={1,0,0,0,0,1,0,0,0,0,1,0},brightness=1,color={1,1,1},range=4}
    s.rig={{kind="POINT",name="lamp",keys={key,key}}}
end)
local lit,unlit=rig("new"),rig("new",{lights=false})
assert(lit("lights").lamp and not unlit("lights").lamp)
assert(lit("model").children[2].content==part(unlit).content)
clear(lit,unlit)

-- A zero-speed play still wraps the endpoint on its first Heartbeat.
-- Once the sampled pose settles, further ticks need no key lookups.
do
    local beat=api.Heartbeat
    api.Heartbeat={Connect=api.Connect,Disconnect=api.Disconnect}
    local function tick() api.Heartbeat.callback(1/60) end
    local reads=0
    local clip=player(function(_,p)
        p.poses[2]=string.rep("\0",36)
        p.keys=setmetatable({},{__index=function(_,i) reads+=1 return i end})
    end)
    local h=clip("new")
    local mesh=part(h).content
    assert(h("seek",1)==1 and mesh.points[2]==rb.Vector3.zero)
    assert(h("play",0)==1 and mesh.points[2]==rb.Vector3.zero)
    tick()
    assert(mesh.points[2]==rb.Vector3.xAxis)
    tick()
    local before=reads
    tick()
    assert(reads==before and h("stop")==0 and not api.Heartbeat.callback)
    h("play",1)
    tick()
    assert(h("stop")==1/60)
    clear(h)

    local sim=cloth("new",{live=true})
    sim("play",0)
    tick()
    tick()
    assert(sim("stats").steps==2 and sim("stop")==0)
    clear(sim)

    local lit=rig("new")
    lit("play",0)
    tick()
    lit("lights").lamp.Brightness=9
    tick()
    assert(lit("lights").lamp.Brightness==1)
    clear(lit)

    local emitter=player(function(s) s.particles={{{1,0,0,0,1}},{}} end)
    local fx=emitter("new")
    local particle=fx("model").children[2]
    fx("play",0)
    tick()
    particle.Transparency=1
    tick()
    assert(particle.Transparency==0)
    clear(fx)
    api.Heartbeat=beat
end

-- A preceding animated mesh must stay private when a later part is cached.
local mixed=player(function(s,p)
    s.rig={}
    p.poses[2]=string.rep("\0",36)
    p.keys[2]=2
    s.parts[2]=triangle()
end)
local left,right=mixed("new"),mixed("new")
local moving,still=part(left).content,left("model").children[2].content
assert(moving~=part(right).content and still==right("model").children[2].content)
left("clear")
assert(moving.dead and not still.dead)
right("seek",1)
clear(right)

local function start(new,opts)
    local result={}
    result.thread=task.spawn(function() result.ok,result.handle=pcall(new,"new",opts) end)
    return result
end

-- A waiting mount reserves the pool before the builder can clear its model.
for _,method in {"CreateSurfaceAppearanceAsync","CreateMeshPartAsync"} do
    local original=api[method]
    local worker
    api[method]=function(...)
        assert(not worker)
        worker=coroutine.running()
        coroutine.yield()
        return original(...)
    end
    local first,waiting=start(create,shared),start(create,shared)
    assert(worker and first.ok==nil and waiting.ok==nil)
    api[method]=original
    local private=create("new")
    assert(coroutine.resume(worker))
    assert(first.ok,first.handle)
    local mesh,map=part(first.handle).content,image(first.handle)
    assert(mesh~=part(private).content and map~=image(private))
    first.handle("clear")
    assert(not mesh.dead and not map.dead)
    task.wait()
    assert(waiting.ok,waiting.handle)
    assert(part(waiting.handle).content==mesh and image(waiting.handle)==map)
    clear(private,waiting.handle)
end
for _,method in {"CreateEditableImage","CreateSurfaceAppearanceAsync","CreateEditableMesh",
    "CreateMeshPartAsync","CreateDataModelContentAsync"} do
    local original=api[method]
    api[method]=function() return nil end
    local ok=pcall(create,"new",{shareStatic=true,freezeStatic=method=="CreateDataModelContentAsync"})
    api[method]=original
    assert(not ok and live==0,method)
    clear(create("new",shared))
end

-- A failed second LOD must leave the first one usable and release its reference.
local keeper=create("new",shared)
local build=api.CreateMeshPartAsync
api.CreateMeshPartAsync=function() error("injected LOD failure") end
local success,message=pcall(create,"new",{shareStatic=true,level=2})
api.CreateMeshPartAsync=build
assert(not success and string.find(message,"injected LOD failure"))
local retry=create("new",{shareStatic=true,level=2})
assert(image(keeper)==image(retry) and not image(keeper).dead and not part(keeper).content.dead)
clear(keeper,retry)

-- A failed second source must not leave the first source in the LOD cache.
local multi=player(function(s) s.parts[2]=triangle() end)
for _,frozenMode in {false,true} do
    local owner=multi("new",{shareStatic=true,freezeStatic=frozenMode,level=2})
    local opts={shareStatic=true,freezeStatic=frozenMode}
    local initial,allocate,count=live,api.CreateEditableMesh,0
    function api:CreateEditableMesh()
        count+=1
        if count==2 then return nil end
        return allocate(self)
    end
    local ok,err=pcall(multi,"new",opts)
    api.CreateEditableMesh=allocate
    assert(not ok and err:find("allocation failed") and count==2)
    assert(live==initial and not image(owner).dead)
    -- Even an error after both sources build must roll back the whole level.
    opts.parent=setmetatable({},{__index=function() error("rejected parent") end})
    ok,err=pcall(multi,"new",opts)
    opts.parent=nil
    assert(not ok and err:find("rejected parent") and live==initial)
    local before=meshes
    local rebuilt,cached=multi("new",opts),multi("new",opts)
    assert(meshes==before+2 and image(cached)==image(owner))
    for i=1,2 do
        assert(rebuilt("model").children[i].content==cached("model").children[i].content)
    end
    clear(owner,rebuilt,cached)
end

-- Cancel the builder after one source. Its private worker finishes the
-- second allocation for the sibling, or both release the incomplete LOD.
for _,fail in {false,true} do
    local owner=multi("new",{shareStatic=true,level=2})
    local initial,before,count,worker=live,meshes,0,nil
    function api:CreateMeshPartAsync(content)
        count+=1
        if count==2 then
            worker=coroutine.running()
            coroutine.yield()
            if fail then error("late failure") end
        end
        return build(self,content)
    end
    local builder,peer=start(multi,shared),start(multi,shared)
    api.CreateMeshPartAsync=build
    assert(worker and count==2 and builder.ok==nil and peer.ok==nil)
    task.cancel(builder.thread)
    assert(coroutine.resume(worker))
    task.wait()
    assert(builder.ok==nil and meshes==before+2)
    if fail then
        assert(peer.ok==false and peer.handle:find("late failure") and live==initial)
        peer=start(multi,shared)
        assert(meshes==before+4)
    else
        assert(peer.ok,peer.handle)
    end
    local winner=peer.handle
    local cached=multi("new",shared)
    for i=1,2 do
        local content=winner("model").children[i].content
        assert(not content.dead and content==cached("model").children[i].content)
    end
    clear(owner,winner,cached)
end

-- Cross the 48,000-index chunk boundary. Compare counts, never gate on time.
local huge=player(function(_,p)
    local indices=p.levels[1]
    for i=4,48003 do indices[i]=(i-1)%3 end
end)

-- A missing or failed second template must not publish the first chunk or
-- retain its resources while an unrelated level keeps the pool alive.
for _,frozenMode in {false,true} do
    for _,throw in {false,true} do
        local owner=huge("new",{shareStatic=true,freezeStatic=frozenMode,level=2})
        local opts={shareStatic=true,freezeStatic=frozenMode}
        local initial,clone,count=live,api.Clone,0
        function api:Clone()
            if self.kind=="part" then
                count+=1
                if count==2 then
                    if throw then error("injected template failure") end
                    return nil
                end
            end
            return clone(self)
        end
        local ok=pcall(huge,"new",opts)
        api.Clone=clone
        assert(count==2 and not ok and live==initial)
        local rebuilt,cached=huge("new",opts),huge("new",opts)
        assert(#rebuilt("model").children==2 and #cached("model").children==2)
        assert(image(owner)==image(cached) and not image(owner).dead)
        clear(owner,rebuilt,cached)
    end
end

for _,share in {false,true} do
    meshes,writes=0,0
    local handles={}
    local start=os.clock()
    for i=1,12 do handles[i]=huge("new",{shareStatic=share}) end
    print(string.format("shareStatic=%s 12 mounts %.3f ms, %d mesh builds, %d map bytes",
        tostring(share),(os.clock()-start)*1000,meshes,writes))
    assert(meshes==(share and 2 or 24) and writes==(share and 4 or 48))
    assert(#handles[12]("model").children==2)
    clear(unpack(handles))
end
