-- Edit mode only, inside the disposable place built by test_asset_lifecycle.py.
local Sync = require(script.Sync)
local json = game:GetService("HttpService")
local history = game:GetService("ChangeHistoryService")
local storage = game:GetService("ServerStorage")
local selection = game:GetService("Selection")
local assets = game:GetService("AssetService")
local doors = json:JSONDecode(script.Doors.Value)
local id = doors[1].index[2][1]
local count = 32
local hosts, selected, owned = {}, {}, {}
local camera, original, folder, templates, control
local phase = "before"

local function own(object)
	table.insert(owned, assert(object))
	return object
end

local function new(class, name, parent)
	local object = Instance.new(class)
	object.Name = name
	object.Parent = parent
	return object
end

local function vec(t)
	return Vector3.new(t[1], t[2], t[3])
end

local function near(a, b)
	assert((a.Position - b.Position).Magnitude < .002 and (a.XVector - b.XVector).Magnitude < .0002
		and (a.YVector - b.YVector).Magnitude < .0002, tostring(a) .. " expected " .. tostring(b))
end

-- This adapter is deliberately limited to the fixture's translated, solid-color boxes.
-- One retained EditableMesh per GLB mesh. No asset IDs, upload or native importer.
local function template(door)
	door.sync = Sync.index(door.index)
	door.file = door.sync.ids[id]
	for _, data in door.meshes do
		local mesh = own(assets:CreateEditableMesh())
		data.object = mesh
		local ids = {}
		for i, point in data.vertices do ids[i] = mesh:AddVertex(vec(point)) end
		for _, face in data.triangles do
			mesh:AddTriangle(ids[face[1]], ids[face[2]], ids[face[3]])
		end
		assert(#mesh:GetFaces() == #data.triangles)
		local part = own(assets:CreateMeshPartAsync(Content.fromObject(mesh),
			{CollisionFidelity = Enum.CollisionFidelity.Box}))
		part.Name, part.Anchored = "Shape", true
		part.Color = Color3.new(table.unpack(data.color))
		assert((part.Size - vec(data.size)).Magnitude < .001)
		data.part = part
	end
	local model = own(new("Model", door.file.name))
	local function build(i, parent, pivot)
		local node = door.nodes[i]
		local world = pivot * CFrame.new(vec(node.position))
		local group = new("Model", node.name, parent)
		if node.mesh > 0 then
			local part = door.meshes[node.mesh].part:Clone()
			part.CFrame, part.Parent = world, group
		end
		for _, child in node.children do build(child, group, world) end
		group.WorldPivot = world
	end
	build(door.root, model, CFrame.identity)
	model.WorldPivot = CFrame.identity
	door.model = model
end

local function host(i)
	local part = new("Part", "Collider")
	part.Anchored, part.Transparency = true, 1
	part.Size = Vector3.new(2, 2, .25)
	part.PivotOffset = CFrame.new(0, -1, 0)
	local scale = ({.75, 1, 1.25, 1.5, 2})[i % 5 + 1]
	local target = part
	if i % 2 == 0 then
		target = new("Model", "Door")
		part.Parent = target
		target.PrimaryPart = part
		target:ScaleTo(scale)
	else
		target:SetAttribute("BRCScale", scale)
	end
	target.Name, target.Parent = "Door" .. i, folder
	target:PivotTo(CFrame.new(((i-1)%8 - 3.5)*5, 2, -math.floor((i-1)/8)*6)
		* CFrame.Angles(.02*(i%3), .13*(i%7-3), -.03*(i%4)))
	target:SetAttribute("DoorNumber", i)
	target:AddTag("LifecycleDoor")
	part:SetAttribute("ColliderId", i)
	local logic = script.Gameplay:Clone()
	logic.Parent = target
	hosts[i] = {target = target, part = part, logic = logic, scale = scale,
		pivot = target:GetPivot(), cf = part.CFrame, size = part.Size, offset = part.PivotOffset}
	selected[i] = target
end

local function checkHost(h, i)
	local target, part = h.target, h.part
	assert(target.Parent == folder and target:HasTag("LifecycleDoor") and target.Gameplay == h.logic)
	assert(require(h.logic)() == i and part:GetAttribute("ColliderId") == i)
	assert(part.Anchored and part.CanCollide and part.CanQuery and part.CanTouch and part.Size == h.size)
	near(part.CFrame, h.cf)
	near(part.PivotOffset, h.offset)
	near(target:GetPivot(), h.pivot)
	if part == target then
		assert(target:GetAttribute("BRCScale") == h.scale)
	else
		assert(target.PrimaryPart == part and part.Parent == target and target:GetScale() == h.scale)
	end
end

local function checkVisual(h, door)
	local visual = h.target.BRCVisual
	assert(h.target:GetAttribute("BRCAsset") == id and visual:GetAttribute("BRCSyncId") == id)
	assert(visual:GetAttribute("BRCSyncDigest") == door.file.sha and visual:GetScale() == h.scale)
	near(visual:GetPivot(), h.pivot)
	local parts = 0
	local function visit(i, parent, frame)
		local node = door.nodes[i]
		local group = parent[node.name]
		local expected = frame * CFrame.new(vec(node.position) * h.scale)
		near(group:GetPivot(), expected)
		if node.mesh > 0 then
			local part, data = group.Shape, door.meshes[node.mesh]
			assert(part.MeshContent.Object == data.object, "Lost linked mesh " .. group:GetFullName())
			assert(part.Anchored and not part.CanCollide and not part.CanTouch and not part.CanQuery)
			assert((part.Size - vec(data.size) * h.scale).Magnitude < .002 and part.Color == data.part.Color)
			near(part.CFrame, expected)
			parts += 1
		end
		for _, child in node.children do visit(child, group, expected) end
	end
	visit(door.root, visual, h.pivot)
	assert(parts == door.file.count and #visual:GetDescendants() == parts + #door.nodes)
	return visual
end

local function snapshot(rev)
	for i, h in hosts do
		checkHost(h, i)
		if rev == 0 then
			assert(not h.target:FindFirstChild("BRCVisual") and h.target:GetAttribute("BRCAsset") == nil)
		else
			local visual = checkVisual(h, doors[if i > count then 1 else rev])
			if i > count then assert(visual == control) end
			if h.first then assert((visual == h.first) == (rev == 1 or i > count)) end
		end
	end
	if rev > 0 then
		local first = hosts[1].target.BRCVisual
		return {digest = first:GetAttribute("BRCSyncDigest"), selected = count, checked = #hosts,
			control = control:GetAttribute("BRCSyncDigest"), depth = first.Entry.Left.Leaf.Shape.Size.Z,
			position = tostring(first:GetPivot().Position), viewport = tostring(camera.ViewportSize)}
	end
end

local function preview(rev, action)
	local plan = Sync.preview(doors[rev].sync, storage, workspace, selection:Get(), if rev == 1 then id else "")
	assert(#plan.rows == #selected)
	for i, row in plan.rows do assert(row.target == selected[i] and row.action == action) end
	assert(plan.changes == (if action == "KEEP" then 0 else #selected))
	return plan
end

local function apply(plan, service)
	local n = Sync.apply(plan, storage, workspace, selection:Get(), service or history)
	assert(n == plan.changes)
end

local function refuseJoint(fn, ...)
	local ok, err = pcall(fn, ...)
	assert(not ok and tostring(err):find("Joint connected", 1, true), tostring(err))
end

local steps = {}
function steps.before()
	assert(not storage:FindFirstChild("BRCSyncTemplates") and not workspace:FindFirstChild("Lifecycle"))
	assert(#selection:Get() == 0, "Start with an empty selection")
	camera = workspace.CurrentCamera
	original = camera.CFrame
	folder = own(new("Folder", "Lifecycle", workspace))
	templates = own(new("Folder", "BRCSyncTemplates", storage))
	template(doors[1])
	template(doors[2])
	doors[1].model.Parent = templates
	for i = 1, count + 1 do host(i) end
	selection:Set(selected)
	local weld = own(new("Weld", "ExternalTemplateJoint", folder))
	weld.Enabled = false
	weld.Part0, weld.Part1 = doors[1].model.Entry.Left.Leaf.Shape, hosts[1].part
	refuseJoint(preview, 1, "ADD")
	weld:Destroy()
	snapshot(0)
	local add = preview(1, "ADD")
	snapshot(0)
	apply(add)
	for _, h in hosts do h.first = own(h.target.BRCVisual) end
	control = table.remove(selected).BRCVisual
	selection:Set({})
	camera.CFrame = CFrame.lookAt(Vector3.new(-10, 5, 13), Vector3.new(-10, 3.2, 0))
	phase = "after"
	local result = snapshot(1)
	result.templateJointRefused = true
	return result
end

function steps.after()
	-- Commit fixture edits separately. Otherwise Studio's subsequent Cancel
	-- can also rewind the unrecorded template change back to revision one.
	local setup = assert(history:TryBeginRecording("DoorFixture", "Prepare door revision"))
	doors[1].model.Parent = nil
	doors[2].model.Parent = templates
	history:FinishRecording(setup, Enum.FinishRecordingOperation.Commit)
	selection:Set(selected)
	local joint = own(new("WeldConstraint", "ExternalJoint", storage))
	joint.Part0 = hosts[1].part
	local pending = preview(2, "REPLACE")
	joint.Part1 = doors[2].model.Entry.Left.Leaf.Shape
	refuseJoint(apply, pending, {}) -- Must fail before recording.
	assert(joint.Part1 == doors[2].model.Entry.Left.Leaf.Shape)
	joint.Part1 = hosts[count].first.Entry.Left.Leaf.Shape
	joint.Parent = folder
	refuseJoint(preview, 2, "REPLACE")
	joint:Destroy()
	snapshot(1)
	local stale = preview(2, "REPLACE")
	local intruder = new("Folder", "Foreign", hosts[count].first)
	local ok, err = pcall(apply, stale)
	assert(not ok and tostring(err):find("Unmanaged child", 1, true) and intruder.Parent == hosts[count].first)
	intruder:Destroy()
	snapshot(1)

	-- Fail after all swaps, before native commit. Sync must cancel and restore every old visual.
	local fault, cancelled = {}, false
	function fault:TryBeginRecording(...) return history:TryBeginRecording(...) end
	function fault:FinishRecording(token, op)
		if op == Enum.FinishRecordingOperation.Commit then
			for _, target in selected do own(target.BRCVisual) end
			snapshot(2)
			error("injected late failure")
		end
		assert(op == Enum.FinishRecordingOperation.Cancel)
		history:FinishRecording(token, op)
		cancelled = true
	end
	ok, err = pcall(apply, preview(2, "REPLACE"), fault)
	assert(not ok and cancelled and tostring(err):find("injected late failure", 1, true)
		and not tostring(err):find("Rollback failed", 1, true), tostring(err))
	snapshot(1)
	-- Native cancellation can select the restored visuals. Reselect the
	-- original hosts just as a user would before a fresh preview.
	selection:Set(selected)
	local plan = preview(2, "REPLACE")
	snapshot(1)
	apply(plan)
	for _, target in selected do own(target.BRCVisual) end
	local result = snapshot(2)
	result.staleJointRefused, result.visualJointRefused = true, true
	result.refused, result.rollback = "foreign child", "late failure cancelled"
	phase = "history"
	return result
end

local function waypoint(can, name)
	assert(can and (name == "BRCSync" or name == "Sync BRC visuals"), "Unexpected history head " .. tostring(name))
end

function steps.history()
	-- Even a separate command to read the result can create a recording
	-- and clear native redo. Inspect both transitions in the same task.
	waypoint(history:GetCanUndo())
	history:Undo()
	local undo = snapshot(1)
	waypoint(history:GetCanRedo())
	history:Redo()
	local redo = snapshot(2)
	selection:Set(selected)
	apply(preview(2, "KEEP"), {}) -- Any attempt to start a recording fails.
	snapshot(2)
	selection:Set({})
	phase = "swing"
	return {undo = undo, redo = redo, unchanged = count}
end

function steps.swing()
	local h = hosts[2]
	local entry = h.target.BRCVisual.Entry
	local hinge, leaf, handle = entry.Left, entry.Left.Leaf.Shape, entry.Left.Leaf.Handle.Shape
	local start, a, b = hinge:GetPivot(), leaf.CFrame, handle.CFrame
	local turn = start * CFrame.Angles(0, math.rad(-70), 0)
	hinge:PivotTo(turn)
	near(hinge:GetPivot(), turn)
	near(leaf.CFrame, turn * start:ToObjectSpace(a))
	near(handle.CFrame, turn * start:ToObjectSpace(b))
	assert((handle.Position - b.Position).Magnitude > .7 * h.scale)
	checkHost(h, 2)
	local right, lintel = entry.Right.Leaf.Shape, entry.Lintel.Shape
	near(right.CFrame, h.pivot * CFrame.new(.5*h.scale, h.scale, 0))
	near(lintel.CFrame, h.pivot * CFrame.new(0, 2.125*h.scale, 0))
	assert(right ~= leaf and right.MeshContent.Object == leaf.MeshContent.Object)
	checkVisual(hosts[1], doors[2])
	phase = "cleanup"
	return {before = tostring(b.Position), after = tostring(handle.Position), shared = true}
end

function steps.cleanup()
	local errors = {}
	local function clean(fn)
		local ok, err = pcall(fn)
		if not ok then table.insert(errors, tostring(err)) end
	end
	if original then
		clean(function() selection:Set({}) end)
		clean(function() camera.CFrame = original end)
	end
	for i = #owned, 1, -1 do clean(function() owned[i]:Destroy() end) end
	assert(#errors == 0, table.concat(errors, "\n"))
	assert(not workspace:FindFirstChild("Lifecycle") and not storage:FindFirstChild("BRCSyncTemplates"))
	phase = "closed"
	return {released = #owned}
end

-- The command host may own a recording until the invocation returns. Run each
-- step after it closes and keep the result in memory (writes would affect undo).
local busy, last
return function(step)
	assert(game.PlaceId == 0 and game:GetService("RunService"):IsEdit(), "Disposable local Edit place only")
	if step == "result" then return if busy then "running" else assert(last, "No step scheduled") end
	assert(not busy, "Step still running")
	assert(step == "cleanup" or step == phase, "Expected " .. phase)
	busy, last = true, nil
	task.defer(function()
		local ok, result = xpcall(function()
			task.wait(.25)
			return steps[step]()
		end, debug.traceback)
		if not ok then result = {error = tostring(result)} end
		result.step, result.ok = step, ok
		last = json:JSONEncode(result)
		busy = false
	end)
	return "scheduled " .. step
end
