-- Offline fixtures. Lune supplies Roblox instances, attributes, tags, vectors,
-- CFrames and cloning. Studio history and engine transforms are stand-ins.
local rb = require("@lune/roblox")
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local process = require("@lune/process")
local serde = require("@lune/serde")
local Instance, Vector3, CFrame = rb.Instance, rb.Vector3, rb.CFrame
local root = "studio/Sync/"
local source = fs.readFile(root .. "Sync.luau")
local Sync = luau.load(source, {environment = {Vector3 = Vector3, Enum = rb.Enum}})()
function Sync.key(node) return node:GetDebugId() end
local ui = fs.readFile(root .. "Plugin.server.luau")
luau.compile(ui)
if process.args[1] then
	local package = rb.deserializeModel(fs.readFile(process.args[1]))
	assert(#package == 1 and package[1].ClassName == "Script" and #package[1]:GetChildren() == 1)
	assert(package[1].Source:gsub("\r", "") == ui:gsub("\r", ""))
	assert(package[1].Sync.Source:gsub("\r", "") == source:gsub("\r", ""))
	print("Rojo package verified")
end

local function new(class, name, parent)
	local node = Instance.new(class)
	node.Name = name
	node.Parent = parent
	return node
end

local workspace = new("Folder", "Workspace")
local scales, pivots, joints = {}, {}, {}
local jointCalls = 0
rb.implementMethod("BasePart", "GetJoints", function(self)
	assert(self:IsDescendantOf(workspace), "GetJoints outside Workspace: " .. self:GetFullName())
	jointCalls += 1
	return joints[self:GetDebugId()] or {}
end)
rb.implementMethod("BasePart", "GetPivot", function(self) return self.CFrame * self.PivotOffset end)
rb.implementMethod("Model", "GetScale", function(self) return scales[self:GetDebugId()] or 1 end)
rb.implementMethod("Model", "GetPivot", function(self)
	return if self.PrimaryPart then self.PrimaryPart:GetPivot() else pivots[self:GetDebugId()] or CFrame.identity
end)
rb.implementMethod("Model", "ScaleTo", function(self, scale)
	local ratio = scale / self:GetScale()
	scales[self:GetDebugId()] = scale
	local origin = self:GetPivot().Position
	for _, part in self:GetDescendants() do
		if part:IsA("BasePart") then
			part.Size *= ratio
			part.CFrame += (part.CFrame.Position - origin) * (ratio - 1)
		end
	end
end)
rb.implementMethod("Model", "PivotTo", function(self, pivot)
	local transform = pivot * self:GetPivot():Inverse()
	pivots[self:GetDebugId()] = pivot
	for _, part in self:GetDescendants() do
		if part:IsA("BasePart") then part.CFrame = transform * part.CFrame end
	end
end)

local failures = 0
local function blocked(reason, fn)
	local ok, err = pcall(fn)
	assert(not ok and tostring(err):find(reason, 1, true), ("Expected '%s', got %s"):format(reason, tostring(err)))
	failures += 1
end

local a, b = string.rep("a", 64), string.rep("b", 64)
local oak, ash = "Oak_123456abcdef", "Ash_aa00bb00cc00"
local function row(id, hash)
	return {id, hash, 1, -1, 0, -2, 1, 6, 2}
end
local version = "brc-sync-1"
local function index(hash)
	return Sync.index({version, row(oak, hash), row(ash, hash)})
end
blocked("Duplicate asset", function() Sync.index({version, row(oak, a), row(oak, a)}) end)
blocked("Invalid ID", function() Sync.index({version, row(oak, "bad")}) end)
blocked("Invalid bounds", function()
	local bad = row(oak, a)
	bad[4] = 0/0
	Sync.index({version, bad})
end)
blocked("Conflicting rows", function()
	local bad = row(oak, a)
	bad[4] = -3
	Sync.index({version, bad, row(ash, a)})
end)

local storage = new("Folder", "ServerStorage")
local folder = new("Folder", "BRCSyncTemplates", storage)
local function imported(hash)
	local model = new("Model", "BRC_" .. hash, folder)
	local mesh = new("MeshPart", "Trunk", new("Folder", "Geometry", model))
	mesh.Size = Vector3.new(2, 6, 4)
	mesh.CFrame = CFrame.new(0, 3, 0)
	mesh.CanCollide = true
	new("SurfaceAppearance", "Bark", mesh)
	return model, mesh
end
local model, mesh = imported(a)
local tree = new("Part", "Tree", workspace)
tree.Anchored = true
tree.PivotOffset = CFrame.new(1, 2, -1)
tree.CFrame = CFrame.new(-20, 2, 30) * CFrame.Angles(0, 0.4, 0)
tree:SetAttribute("BRCScale", 1.5)
local function preview(list, hash, bind)
	return Sync.preview(index(hash or a), storage, workspace, list or {tree}, bind or "")
end
local history = {began = 0, committed = 0, cancelled = 0}
function history:TryBeginRecording()
	if self.locked then return nil end
	self.began += 1
	return "fixture"
end
function history:FinishRecording(token, op)
	assert(token == "fixture")
	if op == rb.Enum.FinishRecordingOperation.Commit then
		if self.fail then error("commit fault") end
		self.committed += 1
	else
		assert(op == rb.Enum.FinishRecordingOperation.Cancel)
		self.cancelled += 1
	end
end
local function apply(plan, list)
	return Sync.apply(plan, storage, workspace, list or {tree}, history)
end

if process.args[2] then
	model:Destroy()
	tree:Destroy()
	require("./replacement")(process.args[2], Sync, workspace, storage, history, new, scales, blocked)
	return
end

blocked("Missing GLB", function() preview() end)
local function first() return preview(nil, a, oak) end
do
	local holder = new("Folder", "Gameplay", storage)
	local ref = new("ObjectValue", "Template", holder)
	ref.Value = mesh
	for _, class in {"Weld", "Motor6D", "WeldConstraint", "NoCollisionConstraint"} do
		local joint = new(class, "External", holder)
		joint.Part0 = mesh
		blocked("Joint connected", first)
		joint.Parent = workspace
		joint.Part0 = tree
		local pending = first()
		joint.Part1 = mesh
		blocked("Joint connected", function() apply(pending) end)
		assert(history.began == 0 and not tree:FindFirstChild("BRCVisual") and joint.Part1 == mesh)
		joint:Destroy()
	end
	holder:Destroy()
end
do
	local fault = {}
	function fault:TryBeginRecording()
		self.joint = new("Weld", "DuringAdd", storage)
		self.joint.Part1 = mesh
		return "fixture"
	end
	function fault:FinishRecording(_, operation)
		self.cancelled = operation == rb.Enum.FinishRecordingOperation.Cancel
	end
	blocked("Joint connected", function()
		Sync.apply(first(), storage, workspace, {tree}, fault)
	end)
	assert(fault.cancelled and fault.joint.Part1 == mesh)
	assert(not tree:FindFirstChild("BRCVisual") and not tree:GetAttribute("BRCAsset"))
	fault.joint:Destroy()
end
do
	local other = new("Part", "Other", workspace)
	other.Anchored = true
	local hosts = {tree, other}
	local fault = {}
	function fault:TryBeginRecording()
		other:SetAttribute("BRCAsset", ash)
		return "fixture"
	end
	function fault:FinishRecording(_, operation)
		assert(operation == rb.Enum.FinishRecordingOperation.Cancel)
		self.cancelled = true
	end
	blocked("Selection or scene changed", function()
		Sync.apply(preview(hosts, a, oak), storage, workspace, hosts, fault)
	end)
	assert(fault.cancelled and other:GetAttribute("BRCAsset") == ash and not tree:GetAttribute("BRCAsset"))
	assert(not other:FindFirstChild("BRCVisual") and not tree:FindFirstChild("BRCVisual"))
	other:Destroy()
end
model.Parent = nil
blocked("Missing template", first)
model.Parent = folder
local duplicate = imported(a)
blocked("Duplicate template", first)
duplicate:Destroy()
local foreign = new("Folder", "BRCVisual", tree)
blocked("Ambiguous", first)
foreign:Destroy()
for _, class in {"Script", "LocalScript", "ModuleScript", "WeldConstraint", "Part", "ObjectValue"} do
	local extra = new(class, "Unexpected", mesh)
	blocked("Unsafe visual", first)
	extra:Destroy()
end
tree.Anchored = false
blocked("anchored placement", first)
tree.Anchored = true
tree:SetAttribute("BRCScale", -1)
blocked("anchored placement", first)
tree:SetAttribute("BRCScale", 1.5)
pivots[model:GetDebugId()] = CFrame.new(0, 3, 0)
blocked("pivot mismatch", first)
pivots[model:GetDebugId()] = nil
scales[model:GetDebugId()] = 3
blocked("Model scale", first)
scales[model:GetDebugId()] = nil
mesh.Size *= 2
blocked("pivot mismatch", first)
mesh.Size /= 2
blocked("Duplicate selection", function() preview({tree, tree}, a, oak) end)
local stale = first()
tree.CFrame += Vector3.one
blocked("scene changed", function() apply(stale) end)
assert(tree:GetAttribute("BRCAsset") == nil and not tree:FindFirstChild("BRCVisual"))
history.locked = true
blocked("undo unavailable", function() apply(first()) end)
history.locked = false
history.fail = true
blocked("commit fault", function() apply(first()) end)
assert(tree:GetAttribute("BRCAsset") == nil and not tree:FindFirstChild("BRCVisual") and history.cancelled == 1)
history.fail = false
local gameplay = new("WeldConstraint", "Gameplay", tree)
gameplay.Part0, gameplay.Part1 = tree, new("Part", "Handle", tree)
local plan = first()
assert(plan.changes == 1 and plan.rows[1].action == "ADD" and tree:GetAttribute("BRCAsset") == nil)
assert(apply(plan) == 1)
assert(jointCalls == 0, "ADD queried stored or detached parts")
blocked("Preview again", function() apply(plan) end)
assert(tree:GetAttribute("BRCAsset") == oak and tree.BRCVisual:GetScale() == 1.5)
assert(tree.BRCVisual:GetPivot() == tree:GetPivot())
assert(mesh.CanCollide and mesh:GetAttribute("BRCSyncNode") == nil)
local visualMesh = tree.BRCVisual.Geometry.Trunk
assert(visualMesh.Anchored and not visualMesh.CanQuery and not visualMesh.CanCollide and not visualMesh.CanTouch)
assert((visualMesh.Size - Vector3.new(3, 9, 6)).Magnitude < 0.001)
assert(apply(preview()) == 0 and history.committed == 1)
assert(jointCalls == 2, "KEEP must query the live part on preview and apply")
do
	local joint = new("NoCollisionConstraint", "Disabled", storage)
	joint.Enabled = false
	joint.Part1 = visualMesh
	blocked("Joint connected", function() preview() end)
	joint:Destroy()
end
blocked("Cannot rebind", function() preview(nil, a, ash) end)
local function unsafe(class)
	local child = new(class, "Game", tree.BRCVisual)
	blocked(if class == "Folder" then "Unmanaged child" else "Unsafe visual", function() preview() end)
	child:Destroy()
end
unsafe("Folder")
unsafe("Script")
visualMesh:AddTag("Gameplay")
blocked("Move tags", function() preview() end)
visualMesh:RemoveTag("Gameplay")
visualMesh:SetAttribute("Loot", 100)
blocked("Unexpected metadata", function() preview() end)
visualMesh:SetAttribute("Loot", nil)
visualMesh.CanQuery = true
blocked("Gameplay physics", function() preview() end)
visualMesh.CanQuery = false
joints[visualMesh:GetDebugId()] = {tree}
blocked("Joint connected", function() preview() end)
joints[visualMesh:GetDebugId()] = nil
local twin = tree.BRCVisual:Clone()
twin.Parent = tree
blocked("Ambiguous", function() preview() end)
twin:Destroy()

-- A verified GLB with fractional extrema exposed lossy Vector3 attributes
-- in Lune. Cover existing visuals as well as a fresh add and a mixed revision.
local function fractionalBounds(studs)
	local function panel(id, sha, factor)
		local entry = {id, sha, 1, -1.0000182390213013, -1.3000006675720215, -0.02501273900270462,
			1.0000180006027222, 1.6048550605773926e-05, 0.025012433528900146}
		for i = 4, 9 do entry[i] *= factor end
		return entry
	end
	local function delivery(sha, factor)
		return Sync.index({version, panel(oak, a, factor), panel(ash, sha, factor)})
	end
	local initial = delivery(a, studs)
	local file = initial.ids[oak]
	local size, frame = mesh.Size, mesh.CFrame
	mesh.Size = file.hi - file.lo
	mesh.CFrame = CFrame.new((file.lo + file.hi) * 0.5)
	local hosts = {}
	for _, id in {oak, ash} do
		local host = new("Part", "Panel", workspace)
		host.Anchored = true
		host:SetAttribute("BRCAsset", id)
		host:SetAttribute("BRCScale", 1.5)
		table.insert(hosts, host)
	end
	local function check(data)
		return Sync.preview(data, storage, workspace, hosts, "")
	end
	local function repeatBatch(data)
		local records = history.began
		assert(apply(check(data), hosts) == 0 and history.began == records)
	end
	assert(apply(check(initial), hosts) == 2)
	local keep, replace = hosts[1].BRCVisual, hosts[2].BRCVisual
	repeatBatch(initial)
	-- Even a scale change well inside the mesh tolerance must fail the
	-- same-digest metadata check, including changes smaller than one grid step.
	blocked("different import scale", function() check(delivery(a, studs * 1.000001)) end)
	blocked("pivot mismatch", function() check(delivery(a, studs * 2)) end)
	local min = keep:GetAttribute("BRCSyncMin")
	keep:SetAttribute("BRCSyncMin", "broken")
	blocked("Invalid stored bound", function() check(initial) end)
	keep:SetAttribute("BRCSyncMin", min)
	keep:SetAttribute("BRCSyncDigest", "bogus")
	blocked("Invalid managed visual", function() check(initial) end)
	keep:SetAttribute("BRCSyncDigest", a)
	keep:SetAttribute("BRCSyncParts", 2)
	blocked("Mesh count mismatch", function() check(initial) end)
	keep:SetAttribute("BRCSyncParts", 1)
	-- Recreate the prior plugin's attribute schema on one placement.
	keep:SetAttribute("BRCSyncMin", file.lo)
	keep:SetAttribute("BRCSyncMax", file.hi)
	repeatBatch(initial)
	local stored = keep:GetAttribute("BRCSyncMin")
	keep:SetAttribute("BRCSyncMin", stored + Vector3.new(1 / 65536, 0, 0))
	blocked("different import scale", function() check(initial) end)
	keep:SetAttribute("BRCSyncMin", stored)
	local changedModel, changedMesh = imported(b)
	changedMesh.Size, changedMesh.CFrame = mesh.Size, mesh.CFrame
	local revision = delivery(b, studs)
	local original = replace:GetAttribute("BRCSyncMin")
	local raw = buffer.create(4)
	buffer.writef32(raw, 0, file.lo.X)
	buffer.writeu32(raw, 0, buffer.readu32(raw, 0) + 1)
	replace:SetAttribute("BRCSyncMin", ("%.9g,%.9g,%.9g"):format(buffer.readf32(raw,0),file.lo.Y,file.lo.Z))
	blocked("different import scale", function()
		Sync.preview(revision, storage, workspace, {hosts[2]}, "")
	end)
	replace:SetAttribute("BRCSyncMin", original)
	local mixed = check(revision)
	assert(mixed.rows[1].action == "KEEP" and mixed.rows[2].action == "REPLACE")
	assert(apply(mixed, hosts) == 1 and hosts[1].BRCVisual == keep and hosts[2].BRCVisual ~= replace)
	repeatBatch(revision)
	for _, host in hosts do host:Destroy() end
	changedModel:Destroy()
	mesh.Size, mesh.CFrame = size, frame
end
fractionalBounds(1)
fractionalBounds(2)

local started = os.clock()
local forest, saved = {}, {}
for i = 1, 400 do
	local target = new("Model", "Tree", workspace)
	local collider = new("Part", "Collider", target)
	collider.Anchored = true
	collider.CanCollide = i % 2 == 0
	collider.CFrame = CFrame.new(i, 2, -i) * CFrame.Angles(0, i / 31, 0)
	target.PrimaryPart = collider
	scales[target:GetDebugId()] = 0.5 + (i % 5) * 0.25
	target:SetAttribute("BRCAsset", if i % 2 == 0 then oak else ash)
	target:SetAttribute("Health", i)
	target:AddTag("Harvestable")
	local scriptNode = new("Script", "Harvest", target)
	local trigger = new("Folder", "Game", target)
	forest[i] = target
	saved[i] = {pivot = target:GetPivot(), scale = target:GetScale(), collider = collider, script = scriptNode, game = trigger}
end
-- Count service traversals separately from bounded subtree inspections.
local scans = 0
local counted = {
	GetChildren = function() return storage:GetChildren() end,
	GetDescendants = function()
		scans += 1
		return storage:GetDescendants()
	end,
}
local function batch(hash, changes)
	scans, jointCalls = 0, 0
	local pending = Sync.preview(index(hash), counted, workspace, forest, "")
	assert(scans == 1)
	assert(Sync.apply(pending, counted, workspace, forest, history) == changes)
	assert(scans == (if changes == 0 then 2 else 3))
end
batch(a, 400)
assert(jointCalls == 0)
for i, target in forest do saved[i].old = target.BRCVisual end
local nextModel = imported(b)
-- Recording startup can move a later replacement under a KEEP host or an unselected visual.
do
	local mixed = Sync.index({version, row(oak, a), row(ash, b)})
	local hosts = {forest[1], forest[2], forest[3]}
	for _, parent in {hosts[2], forest[4].BRCVisual} do
		local pending = Sync.preview(mixed, storage, workspace, hosts, "")
		assert(pending.changes == 2 and pending.rows[2].action == "KEEP")
		local fault = {}
		function fault:TryBeginRecording()
			hosts[3].Parent = parent
			return "fixture"
		end
		function fault:FinishRecording(_, operation)
			self.cancelled = operation == rb.Enum.FinishRecordingOperation.Cancel
		end
		blocked("Nested placements or managed selection", function()
			Sync.apply(pending, storage, workspace, hosts, fault)
		end)
		assert(fault.cancelled and hosts[3].Parent == parent)
		for i, host in hosts do assert(host.BRCVisual == saved[i].old) end
		hosts[3].Parent = workspace
	end
end
model.Parent = nil
local link = new("ObjectValue", "Ref", workspace)
link.Value = forest[3].BRCVisual.Geometry.Trunk
blocked("Gameplay reference", function() preview(forest, b) end)
link:Destroy()
local revision = preview(forest, b)
assert(revision.changes == 400 and revision.rows[1].action == "REPLACE")
-- Inject a pivot drift immediately after revalidation. The 201st swap must
-- abort and restore every original visual without undoing an external move.
local begin = history.TryBeginRecording
local collider = forest[201].Collider
local originalFrame = collider.CFrame
function history:TryBeginRecording()
	collider.CFrame += Vector3.one
	return "fixture"
end
blocked("Placement changed", function() apply(revision, forest) end)
assert(history.cancelled == 2)
for i, target in forest do assert(target.BRCVisual == saved[i].old) end
collider.CFrame = originalFrame
local inserted
function history:TryBeginRecording()
	inserted = new("Script", "FreshGameplay", saved[201].old)
	return "fixture"
end
blocked("Unsafe visual", function() apply(preview(forest, b), forest) end)
assert(history.cancelled == 3 and inserted.Parent == forest[201].BRCVisual)
for i, target in forest do assert(target.BRCVisual == saved[i].old) end
inserted:Destroy()
function history:TryBeginRecording()
	inserted = new("ObjectValue", "FreshReference", storage)
	inserted.Value = saved[201].old
	return "fixture"
end
blocked("Gameplay reference", function() apply(preview(forest, b), forest) end)
assert(history.cancelled == 4 and inserted.Value == forest[201].BRCVisual)
for i, target in forest do assert(target.BRCVisual == saved[i].old) end
inserted:Destroy()
function history:TryBeginRecording()
	inserted = new("WeldConstraint", "FreshJoint", storage)
	inserted.Part0 = saved[201].old.Geometry.Trunk
	return "fixture"
end
blocked("Joint connected", function() apply(preview(forest, b), forest) end)
assert(history.cancelled == 5 and inserted.Part0 == forest[201].BRCVisual.Geometry.Trunk)
for i, target in forest do assert(target.BRCVisual == saved[i].old) end
inserted:Destroy()
history.TryBeginRecording = begin
history.fail = true
-- Studio Cancel can detach originals that were reattached while the
-- recording was open. Recovery must leave them in place after Cancel.
local finish = history.FinishRecording
function history:FinishRecording(token, op)
	finish(self, token, op)
	if op == rb.Enum.FinishRecordingOperation.Cancel then
		for _, record in saved do record.old.Parent = nil end
	end
end
blocked("commit fault", function() apply(preview(forest, b), forest) end)
for i, target in forest do assert(target.BRCVisual == saved[i].old) end
history.FinishRecording = finish
history.fail = false
batch(b, 400)
assert(jointCalls == 1200, "REPLACE must also recheck each live mesh before removal")
batch(b, 0)
assert(jointCalls == 800)
for i, target in forest do
	local original = saved[i]
	assert(target.PrimaryPart == original.collider and target.Collider.CanCollide == (i % 2 == 0))
	assert(target.Harvest == original.script and target.Game == original.game)
	assert(target:GetAttribute("Health") == i and target:HasTag("Harvestable"))
	assert(target:GetPivot() == original.pivot and target:GetScale() == original.scale)
	assert(target.BRCVisual:GetScale() == original.scale and target.BRCVisual:GetPivot() == original.pivot)
	assert(target.BRCVisual:GetAttribute("BRCSyncDigest") == b and not original.old.Parent)
end
print(("Offline fixtures passed: %d refusals, 400 trees, rollback and repeat, %.3fs"):format(failures, os.clock() - started))

-- Exercise the packaged entry point using simulated Studio services and signals.
local function signal()
	local value = {}
	function value:Connect(fn)
		self.fn = fn
		return {Disconnect = function() self.fn = nil end}
	end
	function value:fire()
		if self.fn then self.fn() end
	end
	return value
end
local clicks, changed = {}, {}
rb.implementProperty("GuiButton", "Activated", function(self)
	local key = Sync.key(self)
	clicks[key] = clicks[key] or signal()
	return clicks[key]
end)
rb.implementProperty("Instance", "Changed", function(self)
	local key = Sync.key(self)
	changed[key] = changed[key] or signal()
	return changed[key]
end)
rb.implementProperty("Instance", "AttributeChanged", signal)
rb.implementMethod("Instance", "GetPropertyChangedSignal", signal)
local widget = new("DockWidgetPluginGui", "Widget")
widget.Enabled = false
local toggle = {Click = signal(), SetActive = function() end}
local plugin = {
	Unloading = signal(),
	CreateToolbar = function() return {CreateButton = function() return toggle end} end,
	CreateDockWidgetPluginGuiAsync = function() return widget end,
}
local editing, selected = true, forest
local manifest = serde.encode("json", {version, row(oak, b), row(ash, b)})
local services = {
	Selection = {Get = function() return selected end, SelectionChanged = signal()},
	ServerStorage = storage, ChangeHistoryService = history,
	RunService = {IsEdit = function() return editing end},
	StudioService = {PromptImportFileAsync = function()
		return {Size = #manifest, GetBinaryContents = function() return manifest end}
	end},
	HttpService = {JSONDecode = function(_, str) return serde.decode("json", str) end},
}
luau.load(ui, {environment = {
	plugin = plugin, workspace = workspace, script = {Sync = "core"},
	require = function(name) assert(name == "core") return Sync end,
	game = {GetService = function(_, name) return assert(services[name]) end},
	Instance = Instance, Color3 = rb.Color3, UDim2 = rb.UDim2, Vector2 = rb.Vector2, Enum = rb.Enum,
	DockWidgetPluginGuiInfo = {new = function() return {} end},
}})()
local buttons, output
buttons = {}
for _, node in widget:GetDescendants() do
	if node:IsA("TextButton") then buttons[node.Text:sub(1, 1)] = node end
	if node:IsA("TextBox") and not node.TextEditable then output = node end
end
local function click(name, expected)
	buttons[name].Activated:fire()
	assert(output.Text:find(expected, 1, true), output.Text:sub(1, 200))
end
click("1", "Loaded GLB IDs")
click("2", "0 changes · 400 unchanged")
click("N", "Page 2 of 16")
click("P", "Page 1 of 16")
selected = {tree}
click("2", "REPLACE")
assert(buttons["3"].Active)
nextModel.Changed:fire()
assert(not buttons["3"].Active and tree.BRCVisual:GetAttribute("BRCSyncDigest") == a)
click("2", "REPLACE")
editing = false
click("3", "Stop the playtest")
assert(tree.BRCVisual:GetAttribute("BRCSyncDigest") == a)
editing = true
click("2", "REPLACE")
local external = new("Motor6D", "LateEdit", storage)
external.Part0 = nextModel.Geometry.Trunk
click("3", "Joint connected")
assert(not buttons["3"].Active and tree.BRCVisual:GetAttribute("BRCSyncDigest") == a)
external:Destroy()
click("2", "REPLACE")
click("3", "Placements updated locally · 1")
click("2", "0 changes")
assert(not buttons["3"].Active and tree.BRCVisual:GetAttribute("BRCSyncDigest") == b)
assert(gameplay.Parent == tree and gameplay.Part0 == tree and gameplay.Part1 == tree.Handle)
tree:SetAttribute("BRCPlacement", "north")
manifest = serde.encode("json", {
	schema = "brc.replacement.v1", sync = {version, row(oak, b)},
	sources = {[oak] = {content = a, sha256 = b, triangles = 100, output_triangles = 50}},
	hosts = {{id = oak, key = "north", content = a, from = a, pivot = {tree:GetPivot():GetComponents()},
		scale = tree:GetAttribute("BRCScale")}},
})
click("1", "Select the 1 audited hosts")
click("2", "0 replacements · 1 unchanged")
assert(output.Text:find("north") and not buttons["3"].Active)
plugin.Unloading:fire()
print("Offline plugin fixture passed: file, paging, invalidation, Edit guard, apply, repeat")
