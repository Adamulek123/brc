"""Offline player regressions. Run with Lune 0.10.4 on PATH or pass its path."""

import subprocess
import sys
from pathlib import Path


STUDIO = Path(__file__).resolve().parents[1] / "studio"
PRELUDE = """
local r=require("@lune/roblox")
local Vector3,Vector2,CFrame,Color3=r.Vector3,r.Vector2,r.CFrame,r.Color3
local Enum={AlphaMode=r.Enum.AlphaMode,CollisionFidelity=r.Enum.CollisionFidelity,CreateContentResult={Success=1}}
"""

CONTACTS = """
local function centered(previousZ,degenerate)
    local face={}
    for _,v in {Vector3.new(-2,-1,0),Vector3.new(2,0.5,0),Vector3.new(0,2,0)} do
        if degenerate then v=Vector3.new(v.X,0,0) end
        table.insert(face,{x=v,old=v,pin=0})
    end
    local sim={points=face,faces={face},faceContacts=0}
    collideFaces(sim,{{frame=CFrame.identity,previous=CFrame.new(0,0,previousZ),half=Vector3.one*0.1}})
    if degenerate then
        assert(sim.faceContacts==0)
    else
        assert(sim.faceContacts==3)
        local expected=previousZ>0 and -0.108 or 0.108
        for _,p in face do assert(math.abs(p.x.Z-expected)<1e-6) end
    end
end
centered(0)
centered(0.1)
centered(-0.1)
centered(0,true)

local wind=Vector3.new(2,0,0)
local disabled=setmetatable({},{__index=function() error("read disabled obstacles") end})
local sim=clothState(disabled,{},1,{collisions=false,wind=wind})
assert(#sim.colliders==0 and sim.wind==wind)
setObstacles(sim,CFrame.identity,{{frame=CFrame.identity,radius=1}})
assert(#sim.extra==1)
local defaults=clothState({colliders={{0,0,0,1}}},{},1,{})
assert(#defaults.colliders==1 and defaults.wind==Vector3.zero)
"""

MOUNTS = """
-- Control the two yielding allocations and let Lune schedule waiting mounts.
local task=require("@lune/task")
local images,meshes,models,templates=0,0,0,0
local cloneFailure
local pending
local function pause(phase)
    assert(not pending,"duplicate allocation")
    pending={phase=phase,thread=coroutine.running()}
    assert(coroutine.yield(),phase.." failure")
end
local function finish(phase,success)
    assert(pending and pending.phase==phase,"expected "..phase)
    local worker=pending.thread
    pending=nil
    assert(coroutine.status(worker)=="suspended","allocation worker was cancelled")
    local ok,err=coroutine.resume(worker,success~=false)
    assert(ok,err)
end
local function resource(release)
    return {Clone=function() return resource() end,Destroy=release or function() end,
        Destroying={Connect=function() return {Disconnect=function() end} end}}
end
local Instance={}
local workspace={CurrentCamera={}}
Enum.CameraType={Scriptable=1}
Enum.FieldOfViewMode={Vertical=1}
function Instance.new(kind)
    assert(kind=="Model")
    models+=1
    return resource(function() models-=1 end)
end
local Content={fromObject=function(x) return x end}
local services={}
local game={GetService=function() return services end}
local src={Name="test",Value="",GetChildren=function() return {} end}
local script={FindFirstChild=function() return src end,FindFirstChildWhichIsA=function() return src end}
local part={name="a",poses={string.rep("a",36)},keys={1},levels={{0,1,2},{0,1,2}},uv={{0,0},{1,0},{0,1}}}
local scene={version=1,parts={part},maps={ColorMap={size=1,rgba="abcd"}},rig={},times={0},fps=30,particles={{}}}
function services:JSONDecode() return scene end
function services:Base64Decode(data) return data end
function services:CreateEditableImage()
    images+=1
    local image=resource(function() images-=1 end)
    image.WritePixelsBuffer=function() end
    return image
end
local faceCounts={}
function services:CreateEditableMesh()
    meshes+=1
    local mesh=resource(function() meshes-=1 end)
    local index=#faceCounts+1
    faceCounts[index]=0
    function mesh:AddTriangle()
        faceCounts[index]+=1
        return faceCounts[index]
    end
    return setmetatable(mesh,{__index=function() return function() return 1 end end})
end
function services:CreateSurfaceAppearanceAsync()
    pause("surface")
    return resource()
end
function services:CreateDataModelContentAsync()
    pause("freeze")
    return Enum.CreateContentResult.Success,"frozen"
end
function services:CreateMeshPartAsync()
    pause("mesh")
    local piece=resource()
    function piece:Clone()
        if cloneFailure then
            cloneFailure.remaining-=1
            if cloneFailure.remaining==0 then
                if cloneFailure.throws then error("template failure") end
                return nil
            end
        end
        templates+=1
        return resource(function() templates-=1 end)
    end
    return piece
end
local create=(function()
"""

RACES = """
end)()
local function mount(level,frozen)
    local result={}
    local thread=coroutine.create(function()
        result.ok,result.handle=pcall(create,"new",{level=level,freezeStatic=frozen})
    end)
    function result:cancel()
        assert(self.ok==nil)
        task.cancel(thread)
    end
    local ok,err=coroutine.resume(thread)
    assert(ok,err)
    return result
end
local function released()
    assert(not pending and images==0 and meshes==0 and models==0 and templates==0)
    assert(not scene.shared and not scene.frozen)
end

-- A cancelled inspection can be retried before its old worker finishes.
local previous=task.spawn(create,"test",1)
task.cancel(previous)
local inspected
task.spawn(function() inspected=create("test",1) end)
finish("surface")
task.wait()
finish("mesh")
task.wait()
assert(inspected=="test" and models==1)
create("clear")
released()

for _,failure in {"surface","mesh","none"} do
    local first,second=mount(1),mount(1)
    assert(second.ok==nil and images==1)
    finish("surface",failure~="surface")
    if failure~="surface" then
        task.wait()
        assert(meshes==1 and second.ok==nil)
        finish("mesh",failure~="mesh")
    end
    if failure=="none" then
        assert(first.ok,first.handle)
        first.handle("clear")
        assert(images==1 and meshes==1)
        task.wait()
        assert(second.ok,second.handle)
        local other=mount(2)
        assert(images==1 and meshes==2)
        finish("mesh")
        assert(other.ok,other.handle)
        other.handle("clear")
        local frozen=mount(1,true)
        assert(images==2)
        finish("surface")
        finish("freeze")
        assert(meshes==2)
        finish("mesh")
        assert(frozen.ok,frozen.handle)
        frozen.handle("clear")
        assert(images==1 and meshes==2)
        second.handle("clear")
    else
        task.wait()
        for _,m in {first,second} do
            assert(m.ok==false and string.find(m.handle,failure.." failure"))
        end
    end
    released()
end

-- A live first LOD keeps the scene cached during a cancelled second build.
local keeper=mount(1)
finish("surface")
finish("mesh")
assert(keeper.ok)
local abandoned=mount(2)
abandoned:cancel()
finish("mesh")
assert(meshes==1 and images==1 and models==1,"abandoned LOD retained")
local failed,waiting=mount(2),mount(2)
failed:cancel()
finish("mesh",false)
task.wait()
assert(waiting.ok==false and string.find(waiting.handle,"mesh failure"))
assert(meshes==1 and images==1 and models==1)
local owner,joined=mount(2),mount(2)
owner:cancel()
finish("mesh")
task.wait()
assert(joined.ok,"cancelled builder stranded a waiting LOD 2 mount")
local retry=mount(2)
assert(retry.ok and meshes==2,"LOD 2 retry did not reuse the completed build")
retry.handle("clear")
joined.handle("clear")
keeper.handle("clear")
released()

-- A later source may fail after both callers have used the first template.
scene.parts[2]=table.clone(part)
local base=mount(1)
finish("surface")
finish("mesh")
finish("mesh")
assert(base.ok and meshes==2)
local partial,peer=mount(2),mount(2)
finish("mesh")
task.wait()
partial:cancel()
finish("mesh",false)
task.wait()
assert(peer.ok==false and string.find(peer.handle,"mesh failure"))
assert(meshes==2 and images==1 and models==1,"partial LOD retained")
local rebuilt=mount(2)
finish("mesh")
finish("mesh")
assert(rebuilt.ok and meshes==4)
rebuilt.handle("clear")
base.handle("clear")
released()
scene.parts[2]=nil

-- Match the resource report at the split and one triangle over.
local small=part.levels[2]
local function indices(count)
    local result=table.create(count)
    for i=1,count do result[i]=(i-1)%3 end
    return result
end
local function checkSplit(level,expected)
    part.levels[2]=level
    table.clear(faceCounts)
    local result=mount(2)
    finish("surface")
    for i,faces in expected do
        assert(faceCounts[i]==faces,"wrong triangle count for chunk "..i)
        finish("mesh")
    end
    assert(result.ok and meshes==#expected and templates==#expected,"wrong split for "..#level.." indices")
    result.handle("clear")
    released()
    part.levels[2]=small
end
checkSplit(indices(48000),{16000})
checkSplit(indices(48003),{16000,1})

-- Fail the second chunk's Clone while another level holds the cache.
part.levels[2]=indices(48003)
for _,throws in {false,true} do
    local keep=mount(1)
    finish("surface")
    finish("mesh")
    assert(keep.ok and templates==1)
    cloneFailure={remaining=2,throws=throws}
    local a,b=mount(2),mount(2)
    finish("mesh")
    finish("mesh")
    assert(a.ok==false,"incomplete template set accepted")
    cloneFailure=nil
    -- Retry before the failure notification reaches the other worker.
    local again=mount(2)
    task.wait()
    assert(b.ok==false and models==2 and templates==1 and meshes==2)
    finish("mesh")
    finish("mesh")
    local warm=mount(2)
    assert(again.ok and warm.ok and templates==3 and meshes==3)
    warm.handle("clear")
    again.handle("clear")
    keep.handle("clear")
    released()
end
part.levels[2]=small

local frozen=mount(1,true)
finish("surface")
frozen:cancel()
local replacement=mount(1,true)
finish("freeze")
finish("mesh")
task.wait()
assert(replacement.ok and meshes==0 and images==1 and models==1)
replacement.handle("clear")
released()

for _,phase in {"surface","mesh"} do
    for _,cancel in {"owner","waiter","both","deferred"} do
        local a,b=mount(1),mount(1)
        if phase=="mesh" then
            finish("surface")
            task.wait()
        end
        if cancel=="owner" or cancel=="both" then a:cancel() end
        if cancel=="waiter" or cancel=="both" then b:cancel() end
        finish(phase)
        if cancel=="deferred" then b:cancel() end
        task.wait()
        if cancel~="both" then
            if phase=="surface" then
                finish("mesh")
                task.wait()
            end
            local survivor=if cancel=="owner" then b else a
            assert(survivor.ok and images==1 and meshes==1 and models==1)
            survivor.handle("clear")
        end
        released()
    end
end
"""


def source(name):
    return (STUDIO / f"{name}.luau").read_text(encoding="utf-8")


if __name__ == "__main__":
    lune = sys.argv[1] if len(sys.argv) > 1 else "lune"
    physics = "\n".join(map(source, ("SurfaceContacts", "Contacts", "Dynamics")))
    player = "\n".join((physics, source("Lamps"), source("Scene")))
    for code in (physics + CONTACTS, MOUNTS + player + RACES):
        subprocess.run(
            [lune, "run", "-"], input=PRELUDE + code, encoding="utf-8", check=True
        )
