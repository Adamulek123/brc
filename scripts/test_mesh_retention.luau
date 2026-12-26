-- From the checkout root with Lune 0.10.4: lune run scripts/test_mesh_retention.luau
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local rb = require("@lune/roblox")
local player = luau.load("local game,script,Instance,Vector3,Vector2,CFrame,Color3,Content,Enum,workspace,mountLamps,seekLamps = ...\n"
    ..fs.readFile("studio/Dynamics.luau").."\n"..fs.readFile("studio/Scene.luau"),
    {environment={task=require("@lune/task")}})

-- Wait for weak values to expire without relying on a particular heap size.
local function collect()
    local probe = setmetatable({}, {__mode="v"})
    for _=1,3 do
        probe[1]={}
        for _=1,16384 do
            buffer.create(2048)
            if not probe[1] then break end
        end
        assert(not probe[1],"GC did not run")
    end
end

local function noop() end
local function one() return 1 end
local function check(kind,shared)
    local pose = string.rep("\0",36)
    local part = {name=kind,uv={{0,0},{1,0},{0,1}},levels={{0,1,2}},poses={pose},keys={1,1,1}}
    if kind=="native" or kind=="sampled" then
        part.skin={bind=string.rep("\0",90),names={}}
        part.poses[2],part.keys[3]=pose,2
    elseif kind=="sparse" then
        -- The length operator can return 1 even though a later key resolves.
        part.poses[5],part.keys[3]=pose,5
    elseif kind=="missing" then
        part.keys[3]=2
    end
    local scene = {version=1,times={0,1,2},fps=1,parts={part},maps={},particles={{},{},{}}}
    if shared then scene.rig={} end
    local refs = setmetatable({}, {__mode="v"})
    local writes = 0
    local mesh = {
        -- Object IDs make the lifetime of the vertex lookup observable.
        AddVertex=function()
            local id={}
            refs.id=id
            return id
        end,
        AddUV=one,AddNormal=one,AddTriangle=one,SetFaceUVs=noop,SetFaceNormals=noop,
        SetVertexBones=noop,SetVertexBoneWeights=noop,
        SetPosition=function() writes+=1 end,Destroy=noop,
    }
    local services = {
        JSONDecode=function() return scene end,
        Base64Decode=function(_,bytes) refs.pose=bytes return bytes end,
        CreateEditableMesh=function() return mesh end,
        CreateMeshPartAsync=function() return {HasSkinnedMesh=true} end,
        CreateSurfaceAppearanceAsync=function() return {Clone=function() return {} end,Destroy=noop} end,
        CreateDataModelContentAsync=function() return true,{} end,
    }
    local script = {
        FindFirstChildWhichIsA=function() return {Name="clip"} end,
        FindFirstChild=function() return {Value="",GetChildren=function() return {} end} end,
    }
    local instance = {new=function() return {Destroying={Connect=noop},Destroy=noop} end}
    local enum = {AlphaMode={},CollisionFidelity={},CreateContentResult={Success=true}}
    local api = player({GetService=function() return services end},script,instance,rb.Vector3,rb.Vector2,
        rb.CFrame,rb.Color3,{fromObject=noop},enum,{},noop,noop)
    local handle = api("new",{sampled=kind=="sampled",freezeStatic=kind=="frozen"})
    collect()
    if kind=="sampled" or kind=="sparse" then
        assert(refs.id and refs.pose,kind)
        handle("seek",2)
        assert(writes==3,kind)
    else
        assert(not refs.id and not refs.pose,kind)
        assert(pcall(handle,"seek",2)==(kind~="missing"),kind)
        assert(writes==0,kind)
    end
    handle("clear")
    collect()
    assert(next(refs)==nil,kind)
end

for _,kind in {"static","native","frozen","sampled","sparse","missing"} do check(kind) end
check("native",true)
check("sampled",true)
print("Mesh retention checks passed")
