-- Used only in a dedicated, operator-approved test place. No network export.
if not game:IsLoaded() then game.Loaded:Wait() end
local run = game:GetService("RunService")
local storage = game:GetService("ReplicatedStorage")
assert(run:IsClient())
local studio = run:IsStudio()
assert((studio and game.PlaceId == 0) or (not studio and config.place > 0 and game.PlaceId == config.place),
    "Wrong place for this BRC test")
local player = game:GetService("Players").LocalPlayer
local gui = Instance.new("ScreenGui")
gui.Name = "BRCMeasurements"
gui.ResetOnSpawn = false
gui.Parent = player:WaitForChild("PlayerGui")
local function line(kind, y, height)
    local box = Instance.new(kind)
    box.Size = UDim2.new(0.94, 0, 0, height)
    box.Position = UDim2.new(0.03, 0, 0, y)
    box.BackgroundColor3 = Color3.fromRGB(21, 28, 38)
    box.TextColor3 = Color3.fromRGB(230, 239, 249)
    box.Font = Enum.Font.Code
    box.TextSize = 14
    box.TextWrapped = true
    box.Text = ""
    box.Parent = gui
    return box
end
local title = line("TextLabel", 4, 36)
title.Text = "BRC    Preparing test"
local profile = require(storage:WaitForChild("Profile"))
local camera = workspace.CurrentCamera
camera.FieldOfView = 36
local scenes = {}
for _, child in storage:GetChildren() do
    if child:IsA("ModuleScript") and child.Name ~= "Profile" then
        table.insert(scenes, child)
    end
end
table.sort(scenes, function(a,b) return a.Name < b.Name end)
assert(#scenes == config.count, "Unexpected test modules")
local rows = {}
local misses, worst = 0, 0
for i, module in scenes do
    title.Text = string.format("BRC    %d / %d    %s", i, #scenes, module.Name)
    local ok, result = pcall(profile, module, {pivot=CFrame.Angles(.48, -.2, 0)}, config.samples)
    if ok then
        worst = math.max(worst, result.frameMs.p95)
    else
        result = tostring(result):sub(1, 320)
    end
    if not ok or not result.frameBudget30 then misses += 1 end
    local entry = {scene=module.Name, ok=ok, result=result}
    table.insert(rows, entry)
    if studio then storage:SetAttribute(module.Name, game.HttpService:JSONEncode(entry)) end
end
local report = game.HttpService:JSONEncode({
    run=config.run, studio=studio, place=game.PlaceId, trials=rows
})
title.Text = string.format("%s    %d scenes    %d load or frame misses    worst p95 %.2f ms",
    studio and "Studio" or "Client", #rows, misses, worst)
local help = line("TextLabel", 44, 44)
help.Text = "Select the report below, then choose Select All and Copy. Save as a JSON file for scoring."
local output = line("TextBox", 93, 48)
output.ClearTextOnFocus = false
output.MultiLine = false
output.TextWrapped = false
output.ClipsDescendants = true
output.TextXAlignment = Enum.TextXAlignment.Left
output.Text = report
output.Focused:Connect(function()
    output.CursorPosition = #output.Text + 1
    output.SelectionStart = 1
end)
if studio then
    storage:SetAttribute("BRCPhoneReport", report)
    storage:SetAttribute("Finished", #rows)
end
