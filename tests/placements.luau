-- Lune 0.10.4. Use the actual prepared indexes and sync core. Simulate only
-- engine behavior and box-shaped stand-ins for existing single-mesh templates.
local rb = require("@lune/roblox")
local fs = require("@lune/fs")
local serde = require("@lune/serde")
local args = require("@lune/process").args
local Vector3, CFrame = rb.Vector3, rb.CFrame
local Sync = require("@lune/luau").load(fs.readFile(args[1]), {
	environment = {Vector3 = Vector3, Enum = rb.Enum},
})()
function Sync.key(node) return node:GetDebugId() end
local changed = args[2]
local function index(path)
	return Sync.index(serde.decode("json", fs.readFile(path .. "/Ready/sync.json")))
end
local v1, v2 = index("v1"), index("v2")
local function new(kind, name, parent)
	local node = rb.Instance.new(kind)
	node.Name, node.Parent = name, parent
	return node
end

local pivots, scales = {}, {}
rb.implementMethod("BasePart", "GetJoints", function() return {} end)
rb.implementMethod("BasePart", "GetPivot", function(self) return self.CFrame * self.PivotOffset end)
rb.implementMethod("Model", "GetPivot", function(self) return pivots[Sync.key(self)] or CFrame.identity end)
rb.implementMethod("Model", "GetScale", function(self) return scales[Sync.key(self)] or 1 end)
rb.implementMethod("Model", "ScaleTo", function(self, scale)
	assert(self:GetPivot() == CFrame.identity and self:GetScale() == 1)
	scales[Sync.key(self)] = scale
	self.Mesh.Size *= scale
	self.Mesh.CFrame = CFrame.new(self.Mesh.CFrame.Position * scale)
end)
rb.implementMethod("Model", "PivotTo", function(self, cf)
	assert(self:GetPivot() == CFrame.identity)
	pivots[Sync.key(self)] = cf
	self.Mesh.CFrame = cf * self.Mesh.CFrame
end)
local history = {records = 0, commits = 0}
function history:TryBeginRecording()
	self.records += 1
	return "batch"
end
function history:FinishRecording(token, op)
	assert(token == "batch" and op == rb.Enum.FinishRecordingOperation.Commit)
	self.commits += 1
end
local storage = new("Folder", "ServerStorage")
local workspace = new("Folder", "Workspace")
local templates = new("Folder", "BRCSyncTemplates", storage)
local function supply(file)
	assert(file.count == 1)
	local mesh = new("MeshPart", "Mesh", new("Model", file.name, templates))
	mesh.Size = file.hi - file.lo
	mesh.CFrame = CFrame.new((file.lo + file.hi) * 0.5)
end
for _, file in v1.files do supply(file) end
assert(#templates:GetChildren() == 1)
local hosts, saved = {}, {}
for id, file in v1.ids do
	assert((file.sha ~= v2.ids[id].sha) == (id == changed))
	for i = 1, 4 do
		local host = new("Part", "Panel", workspace)
		host.Anchored = true
		host.CanCollide = i % 2 == 0
		host.CFrame = CFrame.new(#hosts, i, -i) * CFrame.Angles(0, 0.25 * i, 0)
		host.PivotOffset = CFrame.new(0.5, 0, -0.5)
		host:SetAttribute("BRCAsset", id)
		host:SetAttribute("BRCScale", i * 0.5)
		host:AddTag("Gameplay")
		table.insert(hosts, host)
		table.insert(saved, {id = id, pivot = host:GetPivot(), scale = i * 0.5,
			collide = host.CanCollide, control = new("Folder", "Control", host)})
	end
end
assert(#hosts == 12)
local function preview(data)
	return Sync.preview(data, storage, workspace, hosts, "")
end
local function batch(data, count)
	local plan = preview(data)
	assert(plan.changes == count and #plan.rows == #hosts)
	for i, row in plan.rows do
		local orig = saved[i]
		local expected = if not orig.visual then "ADD" elseif orig.sha ~= data.ids[orig.id].sha then "REPLACE" else "KEEP"
		assert(row.action == expected and row.old == orig.visual)
	end
	assert(Sync.apply(plan, storage, workspace, hosts, history) == count)
	for i, host in hosts do
		local orig = saved[i]
		local visual = host.BRCVisual
		local sha = data.ids[orig.id].sha
		assert((orig.visual == visual) == (orig.sha == sha))
		if orig.visual and orig.sha ~= sha then assert(not orig.visual.Parent) end
		assert(host.Control == orig.control and host:HasTag("Gameplay") and host.CanCollide == orig.collide)
		assert(host:GetPivot() == orig.pivot and host:GetAttribute("BRCAsset") == orig.id)
		assert(visual:GetPivot() == orig.pivot and visual:GetScale() == orig.scale)
		assert(visual:GetAttribute("BRCSyncId") == orig.id and visual:GetAttribute("BRCSyncDigest") == sha)
		assert(visual.Mesh.Anchored and not visual.Mesh.CanCollide and not visual.Mesh.CanQuery and not visual.Mesh.CanTouch)
		orig.visual, orig.sha = visual, sha
	end
end
batch(v1, 12)
print("Added 12 visuals across 3 asset IDs")
local failures = 0
local function check(label, data, count)
	local success, problem = pcall(batch, data, count)
	if success then
		print(label, "passed")
		return true
	end
	print(label, "FAILED", tostring(problem))
	failures += 1
	for i, host in hosts do
		assert(host.BRCVisual == saved[i].visual, "changed visual on failed preview")
		local file = data.ids[saved[i].id]
		if file.sha == saved[i].sha then
			print("same digest", file.sha, "parts", file.count, host.BRCVisual:GetAttribute("BRCSyncParts"))
			print("min index vs attribute", file.lo, host.BRCVisual:GetAttribute("BRCSyncMin"))
			print("max index vs attribute", file.hi, host.BRCVisual:GetAttribute("BRCSyncMax"))
			break
		end
	end
	return false
end
check("v1 repeat", v1, 0)
local ok, err = pcall(preview, v2)
assert(not ok and tostring(err):find("Missing template", 1, true), tostring(err))
for i, host in hosts do assert(host.BRCVisual == saved[i].visual) end
print("Missing template blocked without mutation")
supply(v2.ids[changed])
assert(#templates:GetChildren() == 2)
if not check("v2 mixed, 4 REPLACE + 8 KEEP", v2, 4) then
	-- Isolate the changed ID on the original hosts, without touching either index.
	local allHosts, allSaved = hosts, saved
	hosts, saved = {}, {}
	for i, orig in allSaved do
		if orig.id == changed then
			table.insert(hosts, allHosts[i])
			table.insert(saved, orig)
		end
	end
	batch(v2, 4)
	print("v2 changed-only selection replaced 4 visuals")
	check("v2 changed-only repeat", v2, 0)
	hosts, saved = allHosts, allSaved
end
check("v2 full repeat", v2, 0)
assert(history.records == 2 and history.commits == 2)
print("Two history commits")
assert(failures == 0, tostring(failures) .. " placement checks failed")
