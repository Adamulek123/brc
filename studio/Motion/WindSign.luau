-- Optional ModuleScript. See docs/wind-sign.md for the two local imports.
-- One client owns each decorative Panel. Never rotate gameplay geometry.
local RunService = game:GetService("RunService")
local MAX_SIGNS = 32
local PERIOD = 1 / 30
local MAX_ANGLE = math.rad(25)
local FULL_WIND = 20

local active = {}
local count = 0
local connection
local elapsed = 0

local function child(parent, name, class)
    local found
    for _, item in parent:GetChildren() do
        if item.Name == name then
            assert(not found, "Duplicate " .. name)
            found = item
        end
    end
    assert(found and found:IsA(class), "Expected " .. name .. " (" .. class .. ")")
    return found
end

local function visualOnly(panel)
    return panel.Anchored and not panel.CanCollide and not panel.CanTouch and not panel.CanQuery
end

local function stop(state)
    local panel = state.panel
    if not panel then return end
    active[panel] = nil
    count -= 1
    if count == 0 then
        connection:Disconnect()
        connection = nil
        elapsed = 0
    end

    local rail, hinge, model, rest = state.rail, state.hinge, state.model, state.rest
    local frame = state.frame
    table.clear(state) -- a retained stop function must release the instances
    if panel.Parent == model and visualOnly(panel) then
        if rail.Parent == model and hinge.Parent == rail then frame = hinge.WorldCFrame end
        panel:PivotTo(frame * rest)
    end
end

local function step(dt)
    elapsed += dt
    if elapsed < PERIOD then return end
    -- Drop excess time on a hitch. Never replay a backlog of pivot writes.
    local seconds = math.min(elapsed, 0.1)
    elapsed = 0
    local response = 1 - math.exp(-6 * seconds)
    local wind = workspace.GlobalWind
    for panel, state in active do
        local model, rail, hinge = state.model, state.rail, state.hinge
        if not model:IsDescendantOf(workspace) or panel.Parent ~= model
            or rail.Parent ~= model or hinge.Parent ~= rail
            or not rail.Anchored or not visualOnly(panel) then
            stop(state)
            continue
        end

        local frame = hinge.WorldCFrame
        local strength = math.clamp(wind:Dot(frame.LookVector) / FULL_WIND, -1, 1)
        if math.abs(strength) < 1e-4 then strength = 0 end
        state.phase = (state.phase + seconds * math.pi / 2) % (2 * math.pi)
        local target = MAX_ANGLE * strength * (0.9 + 0.1 * math.sin(state.phase))
        local angle = state.angle + (target - state.angle) * response
        if target == 0 and math.abs(angle) < 1e-5 then angle = 0 end
        if angle ~= state.angle or frame ~= state.frame then
            state.angle, state.frame = angle, frame
            panel:PivotTo(frame * CFrame.Angles(angle, 0, 0) * state.rest)
        end
    end
end

local function attach(model)
    assert(RunService:IsClient(), "WindSign requires a client")
    assert(model:IsA("Model") and model:IsDescendantOf(workspace), "Place the sign in Workspace first")
    local rail = child(model, "Rail", "MeshPart")
    local hinge = child(rail, "Hinge", "Attachment")
    local panel = child(model, "Panel", "MeshPart")
    assert(rail.Anchored and panel.Anchored, "Anchor both sign meshes")
    assert(visualOnly(panel), "Use a visual-only Panel")
    assert(not active[panel], "Panel already attached")
    assert(count < MAX_SIGNS, "WindSign limit reached")

    local frame = hinge.WorldCFrame
    local state = {
        model = model, rail = rail, hinge = hinge, panel = panel,
        frame = frame, rest = frame:ToObjectSpace(panel:GetPivot()),
        angle = 0, phase = 0,
    }
    active[panel] = state
    count += 1
    if not connection then
        connection = RunService.Heartbeat:Connect(step)
    end
    return function() stop(state) end
end

return {attach = attach}
