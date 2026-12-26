-- Local Studio preview only. Copy just CompiledScene to reuse the module.
local run = game:GetService("RunService")
if not run:IsStudio() or not run:IsClient() or game.PlaceId ~= 0 then return end
if not game:IsLoaded() then game.Loaded:Wait() end

local gui = Instance.new("ScreenGui")
gui.Name = "BRCPreview"
gui.ResetOnSpawn = false
gui.Parent = game:GetService("Players").LocalPlayer:WaitForChild("PlayerGui")
local status = Instance.new("TextLabel")
status.AnchorPoint = Vector2.new(0.5, 1)
status.Position = UDim2.new(0.5, 0, 1, -18)
status.Size = UDim2.new(0.85, 0, 0, 34)
status.BackgroundColor3 = Color3.fromRGB(21, 28, 37)
status.BackgroundTransparency = 0.1
status.BorderSizePixel = 0
status.TextColor3 = Color3.fromRGB(240, 244, 250)
status.Font = Enum.Font.GothamMedium
status.TextSize = 14
status.TextWrapped = true
status.Text = "Loading BRC model..."
status.Parent = gui
local limit = Instance.new("UISizeConstraint")
limit.MaxSize = Vector2.new(400, 180)
limit.Parent = status
Instance.new("UICorner", status)

local function preview()
    local module = game:GetService("ReplicatedStorage"):WaitForChild("CompiledScene", 15)
    assert(module, "Missing ReplicatedStorage.CompiledScene")
    local create = require(module)
    local handle = create("new", {parent = workspace, freezeStatic = freezeStatic})
    local model = handle("model")
    local box, size = model:GetBoundingBox()
    local center = box.Position
    local radius = math.max(0.5, size.Magnitude * 0.5)
    local camera = workspace.CurrentCamera
    camera.CameraType = Enum.CameraType.Scriptable
    camera.FieldOfViewMode = Enum.FieldOfViewMode.Vertical
    camera.FieldOfView = 36
    local yaw, pitch, zoom = 0.3, -0.65, 1
    local function frame()
        local view = camera.ViewportSize
        local aspect = math.min(1, view.X / math.max(1, view.Y))
        local distance = radius * zoom / math.sin(math.atan(math.tan(math.rad(18)) * aspect))
        camera.Focus = CFrame.new(center)
        camera.CFrame = camera.Focus * CFrame.fromOrientation(pitch, yaw, 0) * CFrame.new(0, 0, distance)
    end
    frame()
    camera:GetPropertyChangedSignal("ViewportSize"):Connect(frame)
    local input = game:GetService("UserInputService")
    local drag
    input.InputBegan:Connect(function(event, consumed)
        if consumed then return end
        if event.UserInputType == Enum.UserInputType.MouseButton1 then
            drag = event.Position
        elseif event.KeyCode == Enum.KeyCode.R then
            yaw, pitch, zoom = 0.3, -0.65, 1
            frame()
        end
    end)
    input.InputEnded:Connect(function(event)
        if event.UserInputType == Enum.UserInputType.MouseButton1 then drag = nil end
    end)
    input.InputChanged:Connect(function(event, consumed)
        if consumed then return end
        if event.UserInputType == Enum.UserInputType.MouseWheel then
            zoom = math.clamp(zoom * 0.88 ^ event.Position.Z, 0.25, 4)
        elseif drag and event.UserInputType == Enum.UserInputType.MouseMovement then
            local delta = event.Position - drag
            drag = event.Position
            yaw -= delta.X * 0.01
            pitch = math.clamp(pitch - delta.Y * 0.01, -1.55, 1.55)
        else
            return
        end
        frame()
    end)
    if frames > 1 then handle("play", 1) end
    status.Text = "Drag to orbit     /     Wheel to zoom     /     R to reset"
    print("BRC preview ready", model.Name, size, frames)
end

local ok, failure = pcall(preview)
if not ok then
    warn("BRC preview failed:", failure)
    status.Size = UDim2.new(0.9, 0, 0, 150)
    status.Text = "BRC preview failed. See Output for details.\nCheck mesh and image permissions or try a smaller build.\n\n" .. tostring(failure):sub(1, 200)
end
