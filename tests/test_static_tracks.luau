local fs = require("@lune/fs")
local luau = require("@lune/luau")
local rb = require("@lune/roblox")
local V, C = rb.Vector3, rb.CFrame
local function noop() end
local function one() return 1 end

-- One triangle per track. Only the last sample changes the moving mesh.
local function part(name)
    return {name=name, levels={{0,1,2}}, uv={{0,0},{1,0},{0,1}},
        poses={string.rep("\0",36)}, keys={1,1,1}}
end
local moving, skin, cloth, surface = part("moving"), part("skin"), part("cloth"), part("surface")
moving.poses[2] = string.char(255,63)..string.rep("\0",34)
moving.keys[3] = 2
local function frame(x) return {1,0,0,x,0,1,0,0,0,0,1,0} end
skin.skin = {names={"root"}, rest={frame(0)}, bind=string.rep("\0",90)}
cloth.cloth = {{1,1},{2,0},{3,0}}
surface.mesh_collider = true
local scene = {
    version=1, times={0,1,2}, fps=1, maps={}, particles={{},{},{}}, center={0,0,0}, scale=1,
    parts={part("post"), moving, part("door"), part("wall"), skin, cloth, surface, part("floor")},
    bones={root={poses={frame(0),frame(1),frame(2)}}},
    obstacles={{name="door", shape="box", keys={
        {0,0,0,1,0,0,0,1,1,1}, {2,0,0,1,0,0,0,1,1,1}, {4,0,0,1,0,0,0,1,1,1},
    }}},
}

local parts, bone, current = {}
local function instance(kind)
    local obj = {Destroy=noop, Destroying={Connect=noop}, SetAttribute=noop}
    if kind=="Bone" then bone=obj end
    return obj
end
local function mesh()
    local m = {Destroy=noop, AddUV=one, AddTriangle=one, AddBone=one,
        SetFaceNormals=noop, SetFaceUVs=noop, SetVertexBones=noop, SetVertexBoneWeights=noop,
        normals={}, positions={}}
    function m:AddNormal(n) table.insert(self.normals,n) return #self.normals end
    function m:SetNormal(id,n) self.normals[id]=n end
    function m:AddVertex(v) table.insert(self.positions,v) return #self.positions end
    function m:GetPosition(i) return self.positions[i] end
    function m:SetPosition(i,v) self.positions[i]=v end
    return m
end
local services = {
    JSONDecode=function() return scene end, Base64Decode=function(_,v) return v end,
    CreateSurfaceAppearanceAsync=function() return {Clone=instance,Destroy=noop} end,
    CreateEditableMesh=mesh,
    CreateMeshPartAsync=function(_,content)
        local obj = {mesh=content,HasSkinnedMesh=true}
        table.insert(parts,obj)
        return obj
    end,
}
local env = {
    game={GetService=function() return services end}, task=require("@lune/task"), workspace={},
    Instance={new=instance}, Content={fromObject=function(v) return v end},
    Vector3=V, Vector2=rb.Vector2, Color3=rb.Color3, CFrame=C, Enum=rb.Enum,
    script={FindFirstChildWhichIsA=function() return {Name="clip"} end,
        FindFirstChild=function() return {Value="",GetChildren=function() return {} end} end},
    mountLamps=noop,
    -- Observe dispatch order at the start of each seek, including mount.
    seekLamps=function(active)
        local names = {}
        for _,track in active.tracks do table.insert(names,track.source.name) end
        current=table.concat(names,",")
    end,
}
local source = {}
for _,name in {"Contacts","SurfaceContacts","Dynamics","Scene"} do
    table.insert(source,fs.readFile("studio/"..name..".luau"))
end
local load = luau.load(table.concat(source,"\n"),{environment=env})
-- A non-live mount can cache the door's keys. A later live mount of the
-- same packet must still animate the door without rescanning the post.
local reads = 0
scene.parts[1].keys=setmetatable({}, {__index=function()
    reads+=1
    return 1
end})
local factory = load()
local owner = factory("new")
assert(current=="moving,skin,cloth,surface" and reads==#scene.times)
parts={}
local h = factory("new",{live=true})
assert(reads==#scene.times)
owner("clear")
assert(current=="moving,door,skin,cloth,surface",current)
assert(#parts==#scene.parts)
for i,obj in parts do assert(obj.Name==scene.parts[i].name and obj.Parent==h("model")) end
parts[1].CFrame=C.new(9,0,0)
h("seek",1.5)
assert(current=="moving,door,skin,cloth,surface",current)
assert(parts[1].CFrame.Position.X==9 and parts[2].mesh:GetPosition(1).X==0.5)
assert(parts[3].CFrame.Position.X==3 and bone.Transform.Position.X==1.5)
parts[3].CFrame=C.identity
h("seek",1.5)
assert(parts[3].CFrame.Position.X==3)
h("clear")

local function single(source)
    scene=table.clone(scene)
    scene.parts={source}
    return load()("new")
end
local still = single(part("post"))
assert(still("seek",2)==2 and current=="")
still("clear")
local animated = single(moving)
assert(animated("seek",2)==2 and current=="moving")
animated("clear")

-- A failed upload must invalidate both the requested pose and the previous
-- one. A retry or rewind must repair every partially updated vertex.
local clip = part("retry")
clip.poses[2] = string.rep(string.char(255,63,0,0,0,0,255,127,0,0,0,0),3)
clip.keys[3] = 2
for _,method in {"SetPosition","SetNormal"} do
    for _,target in {2,0} do
        local retry = single(clip)
        local m = parts[#parts].mesh
        local writes = 0
        local original = m[method]
        m[method] = function(...)
            writes+=1
            if writes==2 then error("upload failed") end
            original(...)
        end
        local ok,err = pcall(retry,"seek",2)
        assert(not ok and string.find(err,"upload failed"))
        assert(retry("seek",target)==target)
        for _,p in m.positions do assert(p.X==target/2,method) end
        -- Rewinding to zero normals must restore the mount fallback even
        -- when the failed upload already wrote a different normal.
        local expected = if target==2 then V.xAxis else V.yAxis
        for _,n in m.normals do assert(n==expected,"stale normal after failed "..method) end
        retry("seek",target)
        assert(writes==5,"retry once, then reuse the successful upload")
        retry("clear")
    end
end

-- A synchronous Destroying listener can clear the same handle again.
local closing = single(moving)
local model = closing("model")
local destroys,releases = 0,0
parts[#parts].mesh.Destroy = function() releases+=1 end
function model:Destroy()
    destroys+=1
    if destroys==1 then closing("clear") end
end
closing("clear")
assert(destroys==1 and releases==1 and not pcall(closing,"model"))

-- A bad key outside the first interval must still fail when reached.
for _,keys in {{1,1,2},{1,1}} do
    local bad = part("broken")
    bad.keys=keys
    local broken = single(bad)
    assert(not pcall(broken,"seek",2))
    broken("clear")
end
print("Static track playback checks passed")
