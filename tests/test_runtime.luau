-- Edit mode only in the unpublished place produced by runtime_probe.py.
local storage = game:GetService("ReplicatedStorage")
local camera = workspace.CurrentCamera
local view = camera.CFrame
local cloth = require(storage.ClothProbe)
local rig = require(storage.SkinProbe)
assert(not pcall(rig,"clear"),"Inspection API should be unavailable")
local parent = Instance.new("Folder")
parent.Parent = workspace
local function check()
    local a = cloth("new",{parent=parent,live=true,pivot=CFrame.new(-2,0,0)})
    local b = cloth("new",{parent=parent,live=true,pivot=CFrame.new(2,0,0)})
    a("wind",Vector3.new(-6,0,0))
    b("wind",Vector3.new(6,0,0))
    local start = os.clock()
    for i=1,90 do
        a("step",1/60)
        b("step",1/60)
    end
    local meanMs = (os.clock()-start)*1000/180
    local x,y = a("stats"),b("stats")
    assert(y.meanX-x.meanX>0.1 and x.steps==90 and y.steps==90)
    for _,s in {x,y} do
        assert(s.pinDrift<1e-5 and s.penetration<1e-4 and s.displacement>0.1)
    end
    a("play")
    a("clear")
    assert(b("model").Parent==parent and #parent:GetChildren()==1)
    b("clear")
    local h = rig("new",{parent=parent,level=2,pivot=CFrame.new(0,0,-1)})
    local part = h("model"):FindFirstChildWhichIsA("MeshPart")
    assert(part.HasSkinnedMesh and not part.CanCollide and part.Position.Z==-1)
    local poses = {}
    for _,v in part:GetDescendants() do
        if v:IsA("Bone") then poses[v]=v.Transform end
    end
    h("seek",0.31)
    local changed = 0
    for v,startPose in poses do
        if v.Transform~=startPose then changed+=1 end
    end
    assert(changed>0 and view==camera.CFrame)
    h("play")
    h("model"):Destroy()
    task.wait()
    assert(not pcall(h,"model") and #parent:GetChildren()==0)
    return game.HttpService:JSONEncode({left=x,right=y,stepMs=meanMs,moving=changed})
end
local ok,result = pcall(check)
parent:Destroy()
assert(ok,result)
return result
