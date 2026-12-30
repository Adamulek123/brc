-- Only for a fresh, registered local Edit copy of acceptance.project.json.
local Audit = require(script.Audit)
local Findings = require(script.Findings)
local Shadows = require(script.Shadows)
local history = game:GetService("ChangeHistoryService")
local selection = game:GetService("Selection")
local json = game:GetService("HttpService")

local function guard()
	assert(game.PlaceId == 0 and game:GetService("RunService"):IsEdit(), "Disposable local Edit place only")
end

local function waypoint(can, label)
	assert(can and (label == "BRCAudit" or label == "Disable decorative shadows"),
		"Unexpected history head · " .. tostring(label))
end

local function exercise()
	local root = workspace.AuditFixture
	local trim, control = root.Trim, root.Control
	local before = trim.CFrame
	local function check(expected)
		assert(trim.Parent == root and trim.CFrame == before and trim.CastShadow == expected)
		assert(trim.Anchored and not trim.CanCollide and not trim.CanTouch and not trim.CanQuery)
		assert(control.Parent == root and control.CanCollide and control.CastShadow)
	end
	local function scan()
		return Findings.scan(Audit, Shadows, workspace, {root}, nil, {triangles = 16000, bytes = 16777216}, guard)
	end
	check(true)
	local snapshot = scan()
	assert(snapshot.raw.parts == 2 and #snapshot.entries == 1)
	local row = snapshot.entries[1]
	assert(row.category == "Shadows" and #row.nodes == 1 and row.nodes[1] == trim)
	selection:Set(row.nodes)
	local old = Shadows.preview(row.nodes, workspace, selection)
	selection:Set({control})
	assert(not pcall(Shadows.apply, old, workspace, selection, history, guard))
	check(true)
	selection:Set(row.nodes)
	local plan = Shadows.preview(row.nodes, workspace, selection)
	check(true)
	assert(Shadows.apply(plan, workspace, selection, history, guard) == 1)
	check(false)
	assert(#scan().entries == 0)
	task.wait(0.25)
	guard()
	waypoint(history:GetCanUndo())
	history:Undo()
	check(true)
	waypoint(history:GetCanRedo())
	history:Redo()
	check(false)
	waypoint(history:GetCanUndo())
	history:Undo()
	check(true)
	return {ok = true, undo = true, redo = true, restored = true, staleRejected = true, raw = snapshot.raw}
end

local result
return function()
	guard()
	if result then return result end
	assert(#selection:Get() == 0 and #workspace.AuditFixture:GetChildren() == 2)
	result = "running"
	task.delay(0.5, function()
		local ok, report = xpcall(exercise, debug.traceback)
		if not ok then report = {ok = false, error = tostring(report)} end
		local clean, problem = pcall(function() selection:Set({}) end)
		if not clean then report.ok, report.cleanupError = false, tostring(problem) end
		result = json:JSONEncode(report)
	end)
	return "scheduled"
end
