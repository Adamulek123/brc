local Pivots = {}

-- Studio's observed scene-origin import bakes a Y half-turn into the
-- coordinates. Part axes remain parallel to the placement's local axes.
local function imported(v)
	return Vector3.new(-v.X, v.Y, -v.Z)
end

local function close(a, b)
	return (a.Position - b.Position).Magnitude <= 0.0005
		and (a.XVector - b.XVector).Magnitude <= 0.0001
		and (a.YVector - b.YVector).Magnitude <= 0.0001
		and (a.ZVector - b.ZVector).Magnitude <= 0.0001
end

function Pivots.geometry(part)
	local id = part.MeshId
	if id ~= "" then return part.MeshSize, id end
	-- Local EditableMesh instances have object identity instead of an asset URI.
	return part.MeshSize, assert(part.MeshContent.Object, "Missing mesh reference: " .. part.Name)
end

local function children(model)
	assert(not model.PrimaryPart and model:GetScale() == 1, "PrimaryPart or scaled model: " .. model.Name)
	local result = {}
	for _, child in model:GetChildren() do
		if child:IsA("Model") or child:IsA("BasePart") then
			assert(not result[child.Name], "Ambiguous child: " .. child.Name)
			result[child.Name] = child
		end
	end
	return result
end

local function take(items, name, class)
	local child = items[name]
	assert(child and child.ClassName == class, "Missing " .. class .. ": " .. name)
	items[name] = nil
	return child
end

function Pivots.preview(tree, root, filename)
	assert(root.ClassName == "Model" and root.Name == filename, "Select the original outer import Model")
	local frame = root:GetPivot()
	assert(frame.Position.Magnitude <= 10000 and math.abs(frame.XVector.Magnitude - 1) < 0.00001
		and math.abs(frame.YVector.Magnitude - 1) < 0.00001
		and math.abs(frame.XVector:Dot(frame.YVector)) < 0.00001
		and (frame.XVector:Cross(frame.YVector) - frame.ZVector).Magnitude < 0.00001, "Invalid placement frame")
	local plan = {tree = tree, root = root, filename = filename, parent = root.Parent, frame = frame,
		rows = {}, parts = {}, changes = {}, groups = {}}
	local counts, groups = {}, {}
	local function visit(node, siblings)
		local label = node.name
		if node.mesh then
			counts[label] = (counts[label] or 0) + 1
			label ..= (if counts[label] == 1 then "" else tostring(counts[label])) .. "_Node"
		end
		local model = take(siblings, label, "Model")
		local items = children(model)
		local target = frame * CFrame.new(imported(node.origin))
		local before = model:GetPivot()
		local row = {model = model, before = before, target = target}
		table.insert(plan.rows, row)
		if not close(before, target) then
			assert(close(before, frame), "Custom pivot: " .. label)
			table.insert(plan.changes, row)
		end
		local mesh = node.mesh
		if mesh then
			local part = take(items, mesh.name, "MeshPart")
			local size, id = Pivots.geometry(part)
			assert((size - mesh.size).Magnitude <= 0.0001 and (part.Size - mesh.size).Magnitude <= 0.0001
				and close(part.CFrame, frame * CFrame.new(imported(node.origin + mesh.center))),
				"Mesh reference, size, scale or pose mismatch: " .. label)
			table.insert(plan.parts, {part = part, cf = part.CFrame, size = part.Size, meshSize = size, id = id, offset = part.PivotOffset})
			if not groups[mesh] then
				groups[mesh] = {name = mesh.name, ids = {}, count = 0, distinct = 0}
				table.insert(plan.groups, groups[mesh])
			end
			local group = groups[mesh]
			group.count += 1
			if not group.ids[id] then
				group.ids[id] = true
				group.distinct += 1
			end
		end
		for _, child in node.children do visit(child, items) end
		assert(not next(items), "Unexpected geometry or model under " .. label)
	end
	local outer = children(root)
	visit(tree, outer)
	assert(not next(outer), "Unexpected outer geometry or model")
	local total = 0
	for _, child in root:GetDescendants() do
		if child:IsA("BasePart") or child:IsA("Model") then
			total += 1
		end
	end
	assert(total == #plan.rows + #plan.parts, "Hidden geometry or model")
	return plan
end

local function recheck(plan, selected, applied)
	local stale = "Selection or import changed. Preview again."
	assert(selected() == plan.root, stale)
	local now = Pivots.preview(plan.tree, plan.root, plan.filename)
	assert(now.frame == plan.frame and now.parent == plan.parent, stale)
	for i, row in plan.rows do
		local current = now.rows[i]
		assert(current.model == row.model and (if applied then close(current.before, row.target)
			else current.before == row.before), stale)
	end
	for i, part in plan.parts do
		for key, value in part do assert(now.parts[i][key] == value, stale) end
	end
end

function Pivots.apply(plan, selected, history)
	assert(not plan.used, "Preview again before applying")
	plan.used = true
	recheck(plan, selected, false)
	if #plan.changes == 0 then return 0 end
	local recording = assert(history:TryBeginRecording("BRCPivots", "Restore BRC pivots"), "Studio undo unavailable")
	local started = 0
	local ok, err = pcall(function()
		recheck(plan, selected, false)
		for i, row in plan.changes do
			assert(not row.model.PrimaryPart and row.model:GetPivot() == row.before, "Pivot changed during apply")
			started = i
			row.model.WorldPivot = row.target
		end
		recheck(plan, selected, true)
		history:FinishRecording(recording, Enum.FinishRecordingOperation.Commit)
	end)
	if not ok then
		local errors = {tostring(err)}
		local function recover(fn)
			local success, issue = pcall(fn)
			if not success then table.insert(errors, "Rollback failed: " .. tostring(issue)) end
		end
		recover(function() history:FinishRecording(recording, Enum.FinishRecordingOperation.Cancel) end)
		for i = started, 1, -1 do
			local row = plan.changes[i]
			recover(function()
				if row.model:GetPivot() ~= row.before then row.model.WorldPivot = row.before end
				assert(close(row.model:GetPivot(), row.before), "Check " .. row.model.Name)
			end)
		end
		error(table.concat(errors, "\n"), 0)
	end
	return #plan.changes
end

return Pivots
