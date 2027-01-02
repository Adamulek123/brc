-- Only static GLB visuals are disposable. The placement and its gameplay
-- children stay in the data model throughout the transaction.
local Sync = {}

-- Offline hosts may return a new userdata for the same Instance on each lookup.
function Sync.key(node)
	return node
end
local SLOT = "BRCVisual"
local OWNER = "BRCSyncNode"
local ROOT_KEYS = {
	BRCSyncId = true, BRCSyncDigest = true, BRCSyncMin = true, BRCSyncMax = true, BRCSyncParts = true,
}
local allowed = {Model = true, Folder = true, MeshPart = true, SurfaceAppearance = true}

local function finite(n)
	return type(n) == "number" and n > -math.huge and n < math.huge
end

local function digest(s)
	return type(s) == "string" and #s == 64 and s:match("^[0-9a-f]+$")
end

local function boundsValid(lo, hi)
	return typeof(lo) == "Vector3" and typeof(hi) == "Vector3"
		and finite(lo.Magnitude) and finite(hi.Magnitude)
		and lo.X <= hi.X and lo.Y <= hi.Y and lo.Z <= hi.Z and (hi - lo).Magnitude > 0
end

local function glbIndex(data)
	assert(type(data) == "table" and data[1] == "brc-sync-1" and #data >= 2 and #data <= 513,
		"Choose sync.json from prepare.py")
	local ids, files = {}, {}
	for i = 2, #data do
		local row = data[i]
		assert(type(row) == "table" and #row == 9, "Invalid sync row")
		local id, sha, count = row[1], row[2], row[3]
		local stem, suffix
		if type(id) == "string" then
			stem, suffix = id:match("^([%w_%-]+)_([0-9a-f]+)$")
		end
		assert(stem and #stem <= 48 and #suffix == 12 and digest(sha), "Invalid ID or digest")
		assert(not ids[id], "Duplicate asset ID " .. id)
		assert(finite(count) and count % 1 == 0 and count >= 1 and count <= 512, "Invalid part count")
		for n = 4, 9 do
			assert(finite(row[n]), "Invalid bounds for " .. id)
		end
		local lo = Vector3.new(row[4], row[5], row[6])
		local hi = Vector3.new(row[7], row[8], row[9])
		assert(boundsValid(lo, hi), "Invalid bounds for " .. id)
		local name = "BRC_" .. sha
		local file = files[name]
		assert(not file or (file.lo == lo and file.hi == hi and file.count == count),
			"Conflicting rows for " .. name)
		files[name] = file or {name = name, sha = sha, lo = lo, hi = hi, count = count}
		ids[id] = files[name]
	end
	return {ids = ids, files = files}
end

function Sync.index(data)
	if type(data) ~= "table" or data.schema == nil then return glbIndex(data) end
	assert(data.schema == "brc.replacement.v1", "Expected a prepared replacement.json")
	local index = glbIndex(data.sync)
	local hosts, sources = data.hosts, data.sources
	assert(type(hosts) == "table" and #hosts >= 1 and #hosts <= 1000 and type(sources) == "table",
		"Invalid replacement batch")
	index.hosts, index.count, index.sources = {}, #hosts, sources
	local covered = {}
	for i = 1, #hosts do
		local row = hosts[i]
		local key = row.key
		local source = sources[row.id]
		assert(type(key) == "string" and #key <= 64 and key:match("^[%w_%-]+$") and not index.hosts[key]
			and index.ids[row.id] and digest(row.from) and digest(row.content)
			and source and source.content == row.content and source.sha256 == index.ids[row.id].sha
			and finite(source.triangles) and finite(source.output_triangles)
			and finite(row.scale) and type(row.pivot) == "table" and #row.pivot == 12,
			"Invalid or duplicate replacement host")
		for n = 1, 12 do assert(finite(row.pivot[n]), "Invalid audited pivot") end
		index.hosts[key], covered[row.id] = row, true
	end
	for id in index.ids do assert(covered[id], "Unreviewed ID in Sync index") end
	return index
end

local function rigid(cf)
	local x, y, z = cf.XVector, cf.YVector, cf.ZVector
	return finite(cf.Position.Magnitude) and math.abs(x.Magnitude - 1) < 0.0001
		and math.abs(y.Magnitude - 1) < 0.0001 and math.abs(z.Magnitude - 1) < 0.0001
		and (x:Cross(y) - z).Magnitude < 0.0001
end

local function aligned(a, b)
	return (a.Position - b.Position).Magnitude <= 0.002
		and (a.XVector - b.XVector).Magnitude <= 0.0001
		and (a.YVector - b.YVector).Magnitude <= 0.0001
end

local function checkBounds(root, parts, scale, file)
	local pivot = root:GetPivot()
	assert(rigid(pivot), "Invalid pivot on " .. root.Name)
	local lo, hi
	for _, part in parts do
		local size = part.Size
		assert(rigid(part.CFrame) and finite(size.Magnitude) and math.min(size.X, size.Y, size.Z) > 0,
			"Invalid mesh transform on " .. part.Name)
		local relative = pivot:ToObjectSpace(part.CFrame)
		for x = -1, 1, 2 do
			for y = -1, 1, 2 do
				for z = -1, 1, 2 do
					local corner = (relative * (size * Vector3.new(x, y, z) * 0.5)) / scale
					lo = if lo then lo:Min(corner) else corner
					hi = if hi then hi:Max(corner) else corner
				end
			end
		end
	end
	for _, axis in {"X", "Y", "Z"} do
		local tolerance = math.max(0.02, (file.hi[axis] - file.lo[axis]) * 0.01)
		assert(math.abs(lo[axis] - file.lo[axis]) <= tolerance and math.abs(hi[axis] - file.hi[axis]) <= tolerance,
			("Scale or scene pivot mismatch on %s (%s %.3f..%.3f, expected %.3f..%.3f)")
				:format(root.Name, axis, lo[axis], hi[axis], file.lo[axis], file.hi[axis]))
	end
end

local function inspect(root, file, scale, managed, watched, workspace)
	assert(root.ClassName == "Model" and not root.PrimaryPart, "Use a Model with a scene pivot and no PrimaryPart")
	assert(math.abs(root:GetScale() - scale) < 0.00001 * scale, "Model scale mismatch on " .. root.Name)
	local nodes = root:GetDescendants()
	assert(#nodes <= 1024, "Visual exceeds 1024 descendants")
	table.insert(nodes, root)
	local parts = {}
	for _, node in nodes do
		assert(allowed[node.ClassName] and node.Archivable, "Unsafe visual child " .. node:GetFullName())
		assert(#node:GetTags() == 0, "Move tags outside " .. node:GetFullName())
		for key in node:GetAttributes() do
			assert(managed and (key == OWNER or (node == root and ROOT_KEYS[key])),
				"Unexpected metadata on " .. node:GetFullName())
		end
		if managed then
			assert(node:GetAttribute(OWNER) == 1, "Unmanaged child in " .. root:GetFullName())
		end
		if node.ClassName == "MeshPart" then
			-- Only existing placements are in the physics world. Templates and
			-- detached clones still get the structural checks and endpoint scan.
			if workspace then
				assert(node:IsDescendantOf(workspace), "Visual left Workspace")
				assert(#node:GetJoints() == 0, "Joint connected to visual " .. node:GetFullName())
			end
			if managed then
				assert(node.Anchored and not node.CanCollide and not node.CanQuery and not node.CanTouch,
					"Gameplay physics found inside " .. root:GetFullName())
			end
			table.insert(parts, node)
		elseif node.ClassName == "SurfaceAppearance" then
			assert(node.Parent.ClassName == "MeshPart", "Detached surface in " .. root.Name)
		elseif node.ClassName == "Model" and node.PrimaryPart then
			-- A Model can otherwise reference a gameplay part during PivotTo.
			error("Remove visual PrimaryPart from " .. node.Name)
		end
		if watched then
			watched[Sync.key(node)] = {node = node, parent = node.Parent}
		end
	end
	assert(#parts == file.count, "Mesh count mismatch on " .. root.Name)
	checkBounds(root, parts, scale, file)
	return #nodes
end

local function templates(index, storage, watched)
	local folder, total = nil, 0
	for _, child in storage:GetChildren() do
		if child.Name == "BRCSyncTemplates" then
			assert(not folder, "Duplicate BRCSyncTemplates folders")
			folder = child
		end
	end
	assert(folder and folder.ClassName == "Folder", "Create ServerStorage/BRCSyncTemplates")
	local models = {}
	for _, child in folder:GetChildren() do
		local name = child.Name
		local file = index.files[name]
		assert(file, "Unexpected template " .. name)
		assert(not models[name], "Duplicate template " .. name)
		local cost = inspect(child, file, 1, false, watched)
		total += cost
		assert(total <= 20000, "Over 20,000 template instances. Split this delivery.")
		models[name] = {model = child, cost = cost}
	end
	for name in index.files do
		assert(models[name], "Missing template " .. name)
	end
	return models
end

local function placement(target, workspace, selected)
	assert(target:IsDescendantOf(workspace), "Select placements inside Workspace")
	local ancestor = target
	while ancestor ~= workspace do
		assert(ancestor:GetAttribute(OWNER) == nil and (ancestor == target or not selected[Sync.key(ancestor)]),
			"Nested placements or managed selection")
		assert(not ancestor:FindFirstChildOfClass("PackageLink"), "Unlink the package before sync")
		ancestor = ancestor.Parent
	end
	assert(not target:HasTag("BRCProp"), "Remove the runtime quality binding before static sync")
	local anchor, scale
	if target.ClassName == "Model" then
		anchor = target.PrimaryPart
		assert(anchor and anchor:IsDescendantOf(target) and target:GetAttribute("BRCScale") == nil,
			"Use a Model with an anchored gameplay PrimaryPart and native Model scale")
		scale = target:GetScale()
	else
		assert(target:IsA("BasePart"), "Select anchored parts or Models")
		anchor = target
		scale = target:GetAttribute("BRCScale")
		if scale == nil then scale = 1 end
	end
	assert(anchor.Anchored and finite(scale) and scale >= 0.01 and scale <= 100,
		"Expected anchored placement with scale 0.01 to 100")
	local pivot = target:GetPivot()
	assert(rigid(pivot), "Invalid placement pivot")
	local old
	for _, child in target:GetChildren() do
		if child.Name == SLOT or child:GetAttribute(OWNER) ~= nil then
			assert(child.Name == SLOT and child:GetAttribute(OWNER) == 1 and not old,
				"Ambiguous or unmanaged BRCVisual under " .. target:GetFullName())
			old = child
		end
	end
	assert(not old or not anchor:IsDescendantOf(old), "Gameplay PrimaryPart inside BRCVisual")
	return old, pivot, scale, anchor
end

-- Nine significant digits round-trip a Vector3's float32 components. Some
-- hosts quantize Vector3 attributes even when the mesh itself is unchanged.
local function encodeBound(v)
	return ("%.9g,%.9g,%.9g"):format(v.X, v.Y, v.Z)
end

local function decodeBound(value)
	if typeof(value) == "Vector3" then return value end
	assert(type(value) == "string" and #value <= 64, "Invalid stored bound")
	local xyz = string.split(value, ",")
	local x, y, z = tonumber(xyz[1]), tonumber(xyz[2]), tonumber(xyz[3])
	assert(#xyz == 3 and finite(x) and finite(y) and finite(z), "Invalid stored bound")
	return Vector3.new(x, y, z)
end

local function matchesBound(stored, expected, legacy)
	if stored == expected then return true end
	if not legacy then return false end
	-- Older visuals used Vector3 attributes. Lune 0.10.4 stores those
	-- rounded to 1/65536 stud. Accept only that exact alternative.
	local function rounded(n)
		return math.round(n * 65536) / 65536
	end
	return stored == Vector3.new(rounded(expected.X), rounded(expected.Y), rounded(expected.Z))
end

local function previous(old, id, pivot, scale, watched, workspace)
	local lo, hi = old:GetAttribute("BRCSyncMin"), old:GetAttribute("BRCSyncMax")
	assert(typeof(lo) == typeof(hi), "Inconsistent stored bounds")
	local info = {
		sha = old:GetAttribute("BRCSyncDigest"), count = old:GetAttribute("BRCSyncParts"),
		lo = decodeBound(lo), hi = decodeBound(hi), legacy = typeof(lo) == "Vector3",
	}
	assert(id == old:GetAttribute("BRCSyncId") and digest(info.sha) and boundsValid(info.lo, info.hi),
		"Invalid managed visual or reassigned ID")
	info.cost = inspect(old, info, scale, true, watched, workspace)
	assert(aligned(old:GetPivot(), pivot), "Managed visual has moved from its anchor")
	return info
end

local function checkReferences(container, removed, watched, placements)
	local replacing = next(removed) ~= nil
	for _, node in container:GetDescendants() do
		if placements then
			local key = node:GetAttribute("BRCPlacement")
			assert(not placements[key] or placements[key] == node, "Duplicate BRCPlacement in Workspace")
		end
		-- An externally parented joint need not be active or fully connected.
		-- Check both endpoints even for ADD and KEEP batches.
		if node:IsA("JointInstance") or node:IsA("WeldConstraint") or node:IsA("NoCollisionConstraint") then
			local a, b = node.Part0, node.Part1
			if (a and watched[Sync.key(a)]) or (b and watched[Sync.key(b)]) then
				error("Joint connected to visual at " .. node:GetFullName())
			end
		end
		if not replacing then continue end
		local ref
		if node:IsA("ObjectValue") then
			ref = node.Value
		elseif node:IsA("Model") then
			ref = node.PrimaryPart
		elseif node:IsA("Highlight") or node:IsA("BillboardGui") or node:IsA("SurfaceGui") then
			ref = node.Adornee
		end
		if ref and removed[Sync.key(ref)] then
			error("Gameplay reference to disposable visual at " .. node:GetFullName())
		end
	end
end

local function checkHost(index, row, placements)
	local key = row.target:GetAttribute("BRCPlacement")
	local host = index.hosts[key]
	assert(host and not placements[key] and host.id == row.current and row.from
		and (row.from == host.from or row.from == row.file.sha), "Selection or visual differs from audit")
	assert(math.abs(row.scale - host.scale) <= 1e-6, "Scale differs from audit")
	local components = {row.pivot:GetComponents()}
	for i = 1, 12 do
		assert(math.abs(components[i] - host.pivot[i]) <= 1e-5, "Pivot differs from audit")
	end
	placements[key], row.key = row.target, key
	return host.from ~= row.file.sha
end

function Sync.preview(index, storage, workspace, selection, bind)
	assert(#selection > 0 and #selection <= 1000, "Select 1–1000 placements")
	assert(not index.hosts or (#selection == index.count and bind == ""), "Select exactly the audited hosts. Leave binding blank.")
	local plan = {rows = {}, changes = 0, watched = {}, selected = {}, index = index, bind = bind}
	local models = templates(index, storage, plan.watched)
	local removed, cost, existing = {}, 0, 0
	for _, target in selection do
		assert(not plan.selected[Sync.key(target)], "Duplicate selection")
		plan.selected[Sync.key(target)] = true
	end
	for _, target in selection do
		local old, pivot, scale, anchor = placement(target, workspace, plan.selected)
		local current = target:GetAttribute("BRCAsset")
		local id = current
		if id == nil and not old and bind ~= "" then id = bind end
		assert(bind == "" or bind == id, "Cannot rebind an existing placement")
		local file = index.ids[id]
		assert(file, "Missing GLB asset ID for " .. target:GetFullName() .. " (" .. tostring(id) .. ")")
		local model = models[file.name]
		local before = old and previous(old, id, pivot, scale, plan.watched, workspace)
		existing += if before then before.cost else 0
		assert(existing <= 20000, "Over 20,000 existing visual instances. Select a smaller batch.")
		local action = if not old then "ADD" elseif before.sha == file.sha then "KEEP" else "REPLACE"
		-- An unchanged alias can still attest the outgoing digest during replacement.
		local known = before and index.files["BRC_" .. before.sha]
		if known then
			assert(before.count == known.count and matchesBound(before.lo, known.lo, before.legacy)
				and matchesBound(before.hi, known.hi, before.legacy),
				"Same digest with different import scale or geometry")
		end
		if action ~= "KEEP" then
			cost += model.cost
			assert(cost <= 20000, "Over 20,000 new instances. Select a smaller batch.")
			plan.changes += 1
			if old then
				removed[Sync.key(old)] = true
				for _, node in old:GetDescendants() do removed[Sync.key(node)] = true end
			end
		end
		table.insert(plan.rows, {
			target = target, path = target:GetFullName(), anchor = anchor, current = current,
			id = id, file = file, template = model.model, old = old, from = before and before.sha,
			action = action, pivot = pivot, scale = scale, before = before,
		})
	end
	local placements
	if index.hosts then
		placements = {}
		local expected = 0
		for _, row in plan.rows do
			if checkHost(index, row, placements) then expected += 1 end
		end
		assert(plan.changes == 0 or plan.changes == expected, "Partial replacement. Audit again.")
	end
	checkReferences(workspace, removed, plan.watched, placements)
	checkReferences(storage, removed, plan.watched)
	return plan
end

local function build(row, watched)
	local copy = assert(row.template:Clone(), "Cannot clone template")
	copy.Name = SLOT
	local file = row.file
	copy:SetAttribute("BRCSyncId", row.id)
	copy:SetAttribute("BRCSyncDigest", file.sha)
	copy:SetAttribute("BRCSyncParts", file.count)
	copy:SetAttribute("BRCSyncMin", encodeBound(file.lo))
	copy:SetAttribute("BRCSyncMax", encodeBound(file.hi))
	copy:SetAttribute(OWNER, 1)
	for _, node in copy:GetDescendants() do
		node:SetAttribute(OWNER, 1)
		if node.ClassName == "MeshPart" then
			node.Anchored = true
			node.CanCollide = false
			node.CanTouch = false
			node.CanQuery = false
		end
	end
	copy:ScaleTo(row.scale)
	copy:PivotTo(row.pivot)
	local saved = previous(copy, row.id, row.pivot, row.scale, watched)
	assert(saved.lo == file.lo and saved.hi == file.hi and saved.sha == file.sha and saved.count == file.count,
		"Visual metadata changed during storage")
	return copy
end

function Sync.apply(plan, storage, workspace, selection, history)
	assert(not plan.used, "Preview again before applying")
	plan.used = true
	local now = Sync.preview(plan.index, storage, workspace, selection, plan.bind)
	local stale = "Selection or scene changed. Preview again."
	assert(#now.rows == #plan.rows, stale)
	for key, entry in plan.watched do
		assert(now.watched[key] and now.watched[key].parent == entry.parent, stale)
	end
	for key in now.watched do assert(plan.watched[key], stale) end
	local changes = {}
	for i, row in now.rows do
		for _, key in {"target", "path", "anchor", "current", "id", "key", "template", "old", "from", "action", "pivot", "scale"} do
			assert(row[key] == plan.rows[i][key], stale)
		end
		if row.action ~= "KEEP" then
			row.copy = build(row, now.watched)
			table.insert(changes, row)
		end
	end
	if #changes == 0 then return 0 end
	local recording = assert(history:TryBeginRecording("BRCSync", "Sync BRC visuals"), "Studio undo unavailable")
	local started = 0
	local ok, err = pcall(function()
		local removed = {}
		for i, row in changes do
			-- Recording startup and earlier swaps can trigger other plugins.
			-- Check each host and its disposable subtree immediately before removal.
			local old, pivot, scale, anchor = placement(row.target, workspace, now.selected)
			assert(old == row.old and anchor == row.anchor and scale == row.scale and pivot == row.pivot,
				"Placement changed during apply")
			assert(row.target:GetAttribute("BRCAsset") == row.current, stale)
			if row.key then assert(row.target:GetAttribute("BRCPlacement") == row.key, stale) end
			if old then
				local nodes = {}
				local live = previous(old, row.id, pivot, scale, nodes, workspace)
				local saved = row.before
				assert(live.sha == saved.sha and live.count == saved.count and live.cost == saved.cost
					and live.lo == saved.lo and live.hi == saved.hi and live.legacy == saved.legacy, stale)
				for key, entry in nodes do
					assert(now.watched[key] and now.watched[key].parent == entry.parent, stale)
					removed[key] = true
				end
			end
			started = i
			if row.old then row.old.Parent = nil end
			if row.current == nil then
				row.target:SetAttribute("BRCAsset", row.id)
				row.bound = true
			end
			row.copy.Parent = row.target
			assert(row.copy.Parent == row.target and row.target:GetAttribute("BRCAsset") == row.id
				and aligned(row.target:GetPivot(), row.pivot),
				"Placement changed during apply")
		end
		checkReferences(workspace, removed, now.watched)
		checkReferences(storage, removed, now.watched)
		if plan.index.hosts then
			local after = Sync.preview(plan.index, storage, workspace, selection, "")
			assert(after.changes == 0, stale)
			for i, live in after.rows do
				local row = now.rows[i]
				assert(live.key == row.key and live.anchor == row.anchor and live.old == (row.copy or row.old)
					and live.pivot == row.pivot and live.scale == row.scale, stale)
			end
		end
		history:FinishRecording(recording, Enum.FinishRecordingOperation.Commit)
	end)
	if not ok then
		local errors = {tostring(err)}
		local function recover(fn)
			local restored, problem = pcall(fn)
			if not restored then table.insert(errors, "Rollback failed: " .. tostring(problem)) end
		end
		-- Cancel can undo manual reparenting too. Close the recording first,
		-- then repair any remaining changes even if cancellation failed.
		recover(function() history:FinishRecording(recording, Enum.FinishRecordingOperation.Cancel) end)
		for i = started, 1, -1 do
			local row = changes[i]
			if row.copy.Parent then recover(function() row.copy.Parent = nil end) end
			if row.bound then
				recover(function()
					if row.target:GetAttribute("BRCAsset") == row.id then
						row.target:SetAttribute("BRCAsset", nil)
					end
				end)
			end
			if row.old and row.old.Parent ~= row.target then
				recover(function() row.old.Parent = row.target end)
			end
		end
		error(table.concat(errors, "\n"), 0)
	end
	return #changes
end

return Sync
