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
local images,meshes=0,0
local function resource(release)
    return {Clone=function() return resource() end,Destroy=release or function() end,
        Destroying={Connect=function() return {Disconnect=function() end} end}}
end
local Instance={new=function() return resource() end}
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
function services:CreateEditableMesh()
    meshes+=1
    return setmetatable(resource(function() meshes-=1 end),{__index=function() return function() return 1 end end})
end
function services:CreateSurfaceAppearanceAsync()
    assert(coroutine.yield("surface"),"surface failure")
    return resource()
end
function services:CreateDataModelContentAsync()
    return Enum.CreateContentResult.Success,"frozen"
end
function services:CreateMeshPartAsync()
    assert(coroutine.yield("mesh"),"mesh failure")
    return resource()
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
    function result:advance(success)
        local ok,phase=coroutine.resume(thread,success)
        assert(ok,phase)
        return phase
    end
    return result
end
for _,failure in {"surface","mesh","none"} do
    local first,second=mount(1),mount(1)
    assert(first:advance()=="surface")
    assert(second:advance()==nil and images==1)
    local phase=first:advance(failure~="surface")
    if failure~="surface" then
        assert(phase=="mesh")
        task.wait()
        assert(meshes==1 and second.ok==nil)
        first:advance(failure~="mesh")
    end
    if failure=="none" then
        assert(first.ok,first.handle)
        first.handle("clear")
        assert(images==1 and meshes==1)
        task.wait()
        assert(second.ok,second.handle)
        local other=mount(2)
        assert(other:advance()=="mesh" and images==1 and meshes==2)
        other:advance(true)
        assert(other.ok,other.handle)
        other.handle("clear")
        local frozen=mount(1,true)
        assert(frozen:advance()=="surface" and images==2)
        assert(frozen:advance(true)=="mesh" and meshes==2)
        frozen:advance(true)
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
    assert(images==0 and meshes==0)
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
