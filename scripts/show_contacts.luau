-- In a fresh managed contact probe only. Capture after the command returns.
local storage = game:GetService("ReplicatedStorage")
local camera = workspace.CurrentCamera
camera.CameraType = Enum.CameraType.Scriptable
camera.FieldOfViewMode = Enum.FieldOfViewMode.Vertical
camera.FieldOfView = 36
camera.CFrame = CFrame.new(0,0,8)
camera.Focus = CFrame.identity
assert(not workspace:FindFirstChild("ContactReview"))
local parent = Instance.new("Folder")
parent.Name = "ContactReview"
parent.Parent = workspace
for i,name in {"Fold","Sphere","Box"} do
    local h = require(storage[name.."Probe"])("new",{
        live=true, parent=parent,
        pivot=CFrame.new(4.05*(i-2),-.4,-1.7)*CFrame.Angles(.53,-.25,0),
    })
    for _=1,72 do h("step",1/60) end
end
return "ContactReview"
