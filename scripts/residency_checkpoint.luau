-- Untimed lineup. The caller supplies z and removes the folder after capture.
local camera = workspace.CurrentCamera
local storage = game.ReplicatedStorage
assert(game.PlaceId == 0 and game:GetService("RunService"):IsEdit())
assert(not workspace:FindFirstChild("Lineup"))
camera.CameraType = Enum.CameraType.Scriptable
camera.FieldOfView = 45
camera.CFrame = CFrame.lookAt(Vector3.new(0, 5, z), Vector3.zero)
camera.Focus = CFrame.identity
local folder = Instance.new("Folder", workspace)
folder.Name = "Lineup"
local resources = {}
for i, key in {"Vase", "Stove", "Cat"} do
	local model = require(storage.BuildMesh)(storage[key.."High"], "Automatic", resources)
	local size = model:GetExtentsSize()
	model:ScaleTo(model:GetScale()*10/math.max(size.X, size.Y, size.Z))
	model.PrimaryPart = nil
	model.WorldPivot = CFrame.new(model:GetBoundingBox().Position)
	model:PivotTo(CFrame.new((i-2)*11, 0, 0))
	model.Parent = folder
end
task.wait(0.7)
return game.Stats.SceneTriangleCount
