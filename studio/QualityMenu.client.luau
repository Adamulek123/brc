-- Example LocalScript for StarterPlayerScripts. Replace the buttons with your own settings UI.
local storage = game:GetService("ReplicatedStorage")
local player = game:GetService("Players").LocalPlayer
local playerGui = player:WaitForChild("PlayerGui")
local module = storage:WaitForChild("BRCQuality")
local Quality = require(module)
local controller = Quality.start()

local gui = Instance.new("ScreenGui")
gui.Name = "PropQuality"
gui.ResetOnSpawn = false
local selected = "Auto"
local buttons = {}

local function refresh()
	local effective = controller:GetQuality()
	if not effective then return end
	for name, button in buttons do
		button.BackgroundColor3 = if name == selected then Color3.fromRGB(38, 101, 140) else Color3.fromRGB(37, 39, 43)
		button.Text = if name == "Auto" and selected == name then "Auto · " .. effective else name
	end
end

for index, name in {"Auto", "Low", "Medium", "High"} do
	local button = Instance.new("TextButton")
	button.Name = name
	button.AnchorPoint = Vector2.new(0, 1)
	button.Position = UDim2.new((index - 1) / 4, 1, 1, -8)
	button.Size = UDim2.new(0.25, -2, 0, 44)
	button.TextSize = 14
	button.TextColor3 = Color3.new(1, 1, 1)
	button.Activated:Connect(function()
		selected = name
		controller:SetQuality(name)
	end)
	button.Parent = gui
	buttons[name] = button
end
controller.Changed:Connect(refresh)
refresh()
local teardown = {}
local function stop()
	for _, connection in teardown do connection:Disconnect() end
	table.clear(teardown)
	controller:Destroy()
end
local function close()
	stop()
	gui:Destroy()
end
table.insert(teardown, script.Destroying:Connect(close))
table.insert(teardown, module.Destroying:Connect(close))
table.insert(teardown, gui.Destroying:Connect(stop))
gui.Parent = playerGui
