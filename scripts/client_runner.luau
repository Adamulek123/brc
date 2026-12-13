-- Disposable local client only. Never publish this place.
if not game:IsLoaded() then game.Loaded:Wait() end
local storage=game:GetService("ReplicatedStorage")
local run=game:GetService("RunService")
assert(run:IsStudio() and run:IsClient() and game.PlaceId==0)
local profiler=require(storage:WaitForChild("Profile"))
local camera=workspace.CurrentCamera
camera.CameraType=Enum.CameraType.Scriptable
camera.CFrame=CFrame.new(0,0,8)
camera.Focus=CFrame.identity
camera.FieldOfView=36
local scenes={}
for _,s in storage:GetChildren() do
    if s:IsA("ModuleScript") and s.Name~="Profile" then table.insert(scenes,s) end
end
table.sort(scenes,function(a,b) return a.Name<b.Name end)
for _,module in scenes do
    local ok,report=pcall(profiler,module,{live=true,pivot=CFrame.Angles(.48,-.2,0)},120)
    local result=game.HttpService:JSONEncode({scene=module.Name,ok=ok,result=report})
    storage:SetAttribute(module.Name,result)
    print("BRCProfile",result)
end
storage:SetAttribute("Finished",#scenes)
