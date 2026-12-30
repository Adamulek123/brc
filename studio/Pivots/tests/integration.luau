-- Run only in the disposable local Edit packet. No URI, plugin or importer.
local json = game:GetService("HttpService")
local assets = game:GetService("AssetService")
local selection = game:GetService("Selection")
local history = game:GetService("ChangeHistoryService")
local Pivots = require(script.Pivots)
local bytes = (script.GLB.Value:gsub("..", function(pair) return string.char(tonumber(pair, 16)) end))
local capture = json:JSONDecode(script.Capture.Value)
local tree = require(script.Hierarchy).read(bytes, json)
local owned, nodes, meshes = {}, {}, {}
local function own(object)
	table.insert(owned, assert(object))
	return object
end

-- This fixture has interleaved positions, uint16 indices and a separate
-- object per recorded reference. Both grips use the same GLB primitive.
local function meshFor(name, token)
	if meshes[token] then return meshes[token] end
	local length = string.unpack("<I4", bytes, 13)
	local doc = json:JSONDecode(bytes:sub(21, 20 + length))
	for _, mesh in doc.meshes do
		if mesh.name ~= name then continue end
		local prim = mesh.primitives[1]
		local pos = doc.accessors[prim.attributes.POSITION + 1]
		local idx = doc.accessors[prim.indices + 1]
		local vertices = doc.bufferViews[pos.bufferView + 1]
		local faces = doc.bufferViews[idx.bufferView + 1]
		assert(idx.componentType == 5123 and vertices.byteStride == 32)
		local object = own(assets:CreateEditableMesh())
		local ids = {}
		for i = 0, pos.count - 1 do
			local x, y, z = string.unpack("<fff", bytes, 29 + length + vertices.byteOffset + i * 32)
			ids[i] = object:AddVertex(Vector3.new(-x, y, -z))
		end
		for i = 0, idx.count - 1, 3 do
			local a, b, c = string.unpack("<I2I2I2", bytes, 29 + length + faces.byteOffset + i * 2)
			object:AddTriangle(ids[a], ids[b], ids[c])
		end
		assert(#object:GetFaces() == 12)
		meshes[token] = object
		return object
	end
	error("Missing mesh " .. name)
end

local function selected()
	local items = selection:Get()
	assert(#items == 1)
	return items[1]
end

local function snapshot(plan, corrected)
	assert(nodes[1]:GetPivot() == plan.frame)
	for _, row in plan.rows do
		local expected = if corrected then row.target else row.before
		assert(row.model:GetPivot() == expected, ("%s expected %s, got %s, in Workspace %s")
			:format(row.model.Name, tostring(expected), tostring(row.model:GetPivot()), tostring(row.model:IsDescendantOf(workspace))))
	end
	for _, row in plan.parts do
		local part = row.part
		assert(part.CFrame == row.cf and part.PivotOffset == row.offset and part.Size == row.size)
		assert(part.MeshSize == row.meshSize and part.MeshContent.Object == row.id)
	end
end

local function swing(index, sign, plan)
	local hinge, leaf, grip = nodes[index], nodes[index + 2], nodes[index + 4]
	local start = hinge:GetPivot()
	assert(start == plan.frame * CFrame.new(sign, 0, 0))
	local turn = start * CFrame.Angles(0, math.rad(sign * 70), 0)
	local delta = turn * start:Inverse()
	local edge = leaf.CFrame:PointToObjectSpace(start.Position)
	local old = grip.Position
	local before = {}
	for _, row in plan.parts do before[row.part] = row.part.CFrame end
	hinge:PivotTo(turn)
	local drift = (leaf.CFrame:PointToWorldSpace(edge) - start.Position).Magnitude
	assert(drift < 0.0005 and (grip.Position - old).Magnitude > 0.8)
	for _, row in plan.parts do
		if row.part == leaf or row.part == grip then
			local expected = delta * row.cf
			assert((row.part.Position - expected.Position).Magnitude < 0.0005)
			assert((row.part.CFrame.XVector - expected.XVector).Magnitude < 0.0001)
		else
			assert(row.part.CFrame == before[row.part])
		end
	end
	hinge:PivotTo(start)
	return drift
end

local function waypoint(can, label)
	assert(can and (label == "BRCPivots" or label == "Restore BRC pivots"), "Unexpected history head " .. tostring(label))
end

local function exercise()
	assert(not workspace:FindFirstChild(capture[1][2]) and #selection:Get() == 0)
	for i, r in capture do
		local item
		if r[6] then
			local object = meshFor(r[2], r[9])
			item = own(assets:CreateMeshPartAsync(Content.fromObject(object), {CollisionFidelity = Enum.CollisionFidelity.Box}))
			assert(item.MeshContent.Object == object)
			item.Size = Vector3.new(r[6], r[7], r[8])
			item.CFrame = CFrame.new(r[3], r[4], r[5])
		else
			item = own(Instance.new("Model"))
			item.WorldPivot = CFrame.new(r[3], r[4], r[5])
		end
		item.Name, item.Parent = r[2], nodes[r[1]]
		nodes[i] = item
	end
	local root = nodes[1]
	-- Isolate fixture creation from the operation being undone. The import
	-- must already exist in Studio's history when the plugin starts.
	local setup = assert(history:TryBeginRecording("BRCPivotFixture"))
	root.Parent = workspace
	history:FinishRecording(setup, Enum.FinishRecordingOperation.Commit)
	task.wait(0.25)
	selection:Set({root})
	local plan = Pivots.preview(tree, selected(), capture[1][2])
	assert(#plan.parts == 5 and #plan.changes == 7)
	assert(plan.groups[1].distinct == 1 and plan.groups[2].distinct == 2)
	snapshot(plan, false)
	assert(Pivots.apply(plan, selected, history) == 7)
	snapshot(plan, true)
	task.wait(0.25)
	-- Never undo an unrelated edit. Keep both transitions in the same task.
	waypoint(history:GetCanUndo())
	history:Undo()
	snapshot(plan, false)
	waypoint(history:GetCanRedo())
	history:Redo()
	snapshot(plan, true)
	assert(#Pivots.preview(tree, root, capture[1][2]).changes == 0)
	local left = swing(3, 1, plan)
	local right = swing(8, -1, plan)
	return {pivots = 7, unchangedParts = 5, undo = true, redo = true, refs = {1, 2, 1},
		leftDrift = left, rightDrift = right}
end

local result
return function()
	assert(game.PlaceId == 0 and game:GetService("RunService"):IsEdit(), "Disposable local Edit place only")
	if result then return result end
	assert(#selection:Get() == 0)
	result = "running"
	-- Let the invoking command close its own recording.
	task.delay(0.5, function()
		local ok, report = xpcall(exercise, debug.traceback)
		if not ok then report = {error = tostring(report)} end
		local errors = {}
		local function clean(fn)
			local success, issue = pcall(fn)
			if not success then table.insert(errors, tostring(issue)) end
		end
		clean(function() selection:Set({}) end)
		for i = #owned, 1, -1 do clean(function() owned[i]:Destroy() end) end
		report.cleaned = #errors == 0 and not workspace:FindFirstChild(capture[1][2])
		report.cleanupErrors = errors
		report.ok = ok and report.cleaned
		result = json:JSONEncode(report)
	end)
	return "scheduled"
end
