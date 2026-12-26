-- From the checkout root with Lune 0.10.4: lune run scripts/test_skeleton.luau
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local rb = require("@lune/roblox")
local skeleton, animate = luau.load("local CFrame, Vector3, Instance = ...\n"
    ..fs.readFile("studio/Dynamics.luau").."\nreturn skeleton, animate")(rb.CFrame, rb.Vector3, rb.Instance)

local function matrix(x)
    return {1,0,0,x, 0,1,0,0, 0,0,1,0}
end

local function packet(scale)
    return {center={0,0,0}, scale=scale, bones={
        root={poses={matrix(1),matrix(3)}},
        tip={parent="root",poses={matrix(5),matrix(9)}},
        other={poses={matrix(2),matrix(6)}},
    }}
end

local function mount(scene, names, rest)
    local mesh = {}
    function mesh:AddBone(info)
        table.insert(self,info)
        return #self
    end
    return skeleton(scene,{names=names,rest=rest},mesh)
end

local function destroy(rig)
    for _,joint in rig.ordered do joint.bone:Destroy() end
end

local scene = packet(1)
local a = mount(scene,{"root","tip"},{matrix(1),matrix(4)})
local b = mount(scene,{"tip","root","other"},{matrix(8),matrix(2),matrix(3)})
local tip, sibling = a.byIndex[2], b.byIndex[1]
assert(tip.frames==sibling.frames and table.isfrozen(tip.frames))
assert(tip.parent.frames==sibling.parent.frames and tip.parent~=sibling.parent)
assert(b.byIndex[3].frames~=tip.frames and tip.bone~=sibling.bone)
assert(tip.bone.CFrame.X==3 and sibling.bone.CFrame.X==6)

animate(a,1,2,0.5)
animate(b,1,2,1)
assert(tip.world.X==7 and sibling.world.X==9)
assert(tip.bone.Transform.X==2 and sibling.bone.Transform.X==0)
assert(b.byIndex[3].bone.Transform.X==3)
destroy(b)
tip.bone.CFrame = rb.CFrame.new(4,0,0)
tip.bone.Transform = rb.CFrame.identity
animate(a,1,2,0.5)
assert(tip.bone.Transform.X==1)

-- A separate packet may use the same names at another scale. A bad second
-- pose must not publish the first pose as a complete track on retry.
local nextScene = packet(2)
nextScene.bones.tip.poses[2] = false
assert(not pcall(mount,nextScene,{"tip"},{matrix(1)}))
nextScene.bones.tip.poses[2] = matrix(9)
local c = mount(nextScene,{"tip"},{matrix(1)})
animate(c,1,2,1)
assert(c.byIndex[1].frames~=tip.frames and c.byIndex[1].bone.Transform.X==16)
destroy(c)
destroy(a)
print("Native skeleton pose sharing and isolation passed")
