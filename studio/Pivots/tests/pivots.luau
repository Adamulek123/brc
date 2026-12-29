-- Lune 0.10.4. Instances, transforms and captured properties are local.
local rb, fs = require("@lune/roblox"), require("@lune/fs")
local luau, serde = require("@lune/luau"), require("@lune/serde")
local Instance, CFrame, Vector3 = rb.Instance, rb.CFrame, rb.Vector3
local dir = "studio/Pivots/"
local function source(name) return fs.readFile(dir .. name .. ".luau") end
local function load(name)
	return luau.load(source(name), {environment = {CFrame = CFrame, Vector3 = Vector3, Enum = rb.Enum, Instance = Instance}})()
end
local Hierarchy, Pivots = load("Hierarchy"), load("Pivots")
luau.compile(source("Plugin.server"))
luau.compile(source("tests/integration"))
luau.compile(source("tests/replica"))
local package = require("@lune/process").args[1]
if package then
	local plugin = rb.deserializeModel(fs.readFile(package))[1]
	assert(plugin.Source:gsub("\r", "") == source("Plugin.server"):gsub("\r", ""))
	for _, name in {"Hierarchy", "Pivots"} do
		assert(plugin[name].Source:gsub("\r", "") == source(name):gsub("\r", ""))
	end
end
local bytes = fs.readFile(dir .. "tests/Door_3814cd2cf32d.glb")
assert(serde.hash("sha256", bytes) == "26130e31081de39794dab287efda4d6956b34cb0a27e15dd599def1f16b4aac5")
local capture = serde.decode("json", fs.readFile(dir .. "tests/capture.json"))
local filename = capture[1][2]
local json = {JSONDecode = function(_, s) return serde.decode("json", s) end}
local tree = Hierarchy.read(bytes, json)
local scales = {}
rb.implementMethod("Model", "GetScale", function(self) return scales[self:GetDebugId()] or 1 end)
rb.implementMethod("Model", "GetPivot", function(self) return self.WorldPivot end)

local function fixture()
	local items = {}
	for i, r in capture do
		local item = Instance.new(if r[6] then "MeshPart" else "Model")
		items[i] = item
		item.Parent, item.Name = items[r[1]], r[2]
		local cf = CFrame.new(r[3], r[4], r[5])
		if r[6] then
			item.Size = Vector3.new(r[6], r[7], r[8])
			item.CFrame, item.MeshSize, item.MeshId = cf, item.Size, tostring(r[9])
		else
			item.WorldPivot = cf
		end
	end
	return items
end

local function preview(items) return Pivots.preview(tree, items[1], filename) end
local function apply(plan, history)
	return Pivots.apply(plan, function() return plan.root end, history)
end
local function history()
	local h = {events = {}}
	function h:TryBeginRecording()
		if self.start then self.start() end
		return "record"
	end
	function h:FinishRecording(id, op)
		assert(id == "record")
		table.insert(self.events, op.Name)
		if self.fail and op.Name == "Commit" then error("commit failed") end
	end
	return h
end

local items, undo = fixture(), history()
local root, left, leaf, grip, right = items[1], items[3], items[5], items[7], items[8]
local origin = root:GetPivot()
local link = Instance.new("ObjectValue")
link.Parent, link.Value = root, grip
left:SetAttribute("Locked", true)
left:AddTag("Door")
local joint = Instance.new("WeldConstraint")
joint.Parent, joint.Part0, joint.Part1 = left, leaf, grip
leaf.PivotOffset = CFrame.new(0.1, 0, 0)
local plan = preview(items)
assert(#plan.changes == 7 and #plan.parts == 5 and #plan.groups == 3)
assert(plan.groups[1].distinct == 1 and plan.groups[2].distinct == 2 and left:GetPivot() == origin)
assert(apply(plan, undo) == 7 and table.concat(undo.events) == "Commit")
assert(root:GetPivot() == origin and left:GetPivot() == origin * CFrame.new(1, 0, 0))
assert(right:GetPivot() == origin * CFrame.new(-1, 0, 0))
assert(link.Value == grip and joint.Part0 == leaf and joint.Part1 == grip)
assert(left:GetAttribute("Locked") and left:HasTag("Door"))
for _, row in plan.parts do
	assert(row.part.CFrame == row.cf and row.part.PivotOffset == row.offset and row.part.MeshId == row.id)
end
assert(apply(preview(items), {}) == 0)
print("Captured hierarchy, seven corrected pivots, split grips, preservation and idempotence passed")

-- A moved, rotated placement with different names and off-center local
-- geometry. Reordering siblings must not change which hinge is repaired.
local moved = fixture()
-- Exact quarter turn to avoid Lune's 1/65536 property rounding.
local placement = CFrame.new(12, 4, -7, 0, 0, 1, 0, 1, 0, -1, 0, 0)
local otherTree = Hierarchy.read(bytes, json)
otherTree.name, moved[2].Name = "Fixture", "Fixture"
otherTree.children[1].name, moved[3].Name = "Arm", "Arm"
otherTree.children[3].mesh.center = Vector3.new(0.25, 0, 0)
moved[14].CFrame *= CFrame.new(-0.25, 0, 0)
moved[3].Parent = nil
moved[3].Parent = moved[2]
for _, item in moved do
	if item:IsA("Model") then
		item.WorldPivot = placement
	else
		item.CFrame = placement * origin:ToObjectSpace(item.CFrame)
	end
end
local shifted = Pivots.preview(otherTree, moved[1], filename)
assert(apply(shifted, history()) == 7)
assert(moved[3]:GetPivot() == placement * CFrame.new(1, 0, 0))
assert(moved[13]:GetPivot() == placement * CFrame.new(0, 2.125, 0))

local failures = 0
local function blocked(reason, fn)
	local ok, issue = pcall(fn)
	assert(not ok and tostring(issue):find(reason, 1, true), ("Expected '%s', got %s"):format(reason, tostring(issue)))
	failures += 1
end
local function invalid(reason, mutate)
	local nodes = fixture()
	mutate(nodes)
	blocked(reason, function() preview(nodes) end)
	assert(nodes[8]:GetPivot() == origin)
end
invalid("Ambiguous", function(n) n[3]:Clone().Parent = n[2] end)
invalid("Missing Model", function(n) n[6].Parent = n[9] end)
invalid("Missing Model", function(n) n[9].Name = "Leaf_Node" end)
invalid("Missing MeshPart", function(n) n[7]:Destroy() end)
invalid("Hidden geometry", function(n)
	local folder = Instance.new("Folder")
	folder.Parent = n[3]
	n[5]:Clone().Parent = folder
end)
invalid("scaled model", function(n) scales[n[3]:GetDebugId()] = 2 end)
invalid("PrimaryPart", function(n) n[3].PrimaryPart = n[5] end)
invalid("Custom pivot", function(n) n[3].WorldPivot *= CFrame.new(0, 0.02, 0) end)
invalid("outer import", function(n) n[1].Name = "AnotherRevision" end)
invalid("mismatch", function(n) n[5].CFrame, n[10].CFrame = n[10].CFrame, n[5].CFrame end)
invalid("mismatch", function(n) n[7].CFrame *= CFrame.new(0, 0, 0.25) end)
invalid("mismatch", function(n) n[5].CFrame *= CFrame.Angles(0, math.pi, 0) end)
invalid("mismatch", function(n) n[12].CFrame *= CFrame.new(0.02, 0, 0) end)
invalid("mismatch", function(n) n[12].Size *= 2 end)
invalid("mismatch", function(n) n[12].MeshSize *= 2 end)

local function editedFile(edit)
	local length = string.unpack("<I4", bytes, 13)
	local doc = json:JSONDecode(bytes:sub(21, 20 + length))
	local bin = bytes:sub(29 + length)
	bin = edit(doc, bin) or bin
	local header = serde.encode("json", doc)
	header ..= string.rep(" ", -#header % 4)
	local chunks = "JSON" .. header .. string.pack("<I4", #bin) .. "BIN\0" .. bin
	return bytes:sub(1, 8) .. string.pack("<I4I4", #chunks + 16, #header) .. chunks
end

-- Repack the door as the exporter's constant-material POSITION/NORMAL layout.
local plain = editedFile(function(d, bin)
	d.images, d.textures = nil, nil
	d.materials[1].pbrMetallicRoughness = {baseColorFactor = {0.5, 0.5, 0.5, 1}}
	table.remove(d.bufferViews, 1) -- atlas
	local data, accessors = "", {}
	for _, view in d.bufferViews do
		local first = view.byteOffset + 1
		local block = bin:sub(first, first + view.byteLength - 1)
		if view.byteStride then
			assert(view.byteStride == 32)
			local rows = {}
			for i = 1, #block, 32 do table.insert(rows, block:sub(i, i + 23)) end
			block, view.byteStride = table.concat(rows), 24
		end
		view.byteOffset, view.byteLength = #data, #block
		data ..= block
	end
	for _, mesh in d.meshes do
		local prim = mesh.primitives[1]
		local base = #accessors
		for _, id in {prim.attributes.POSITION, prim.attributes.NORMAL, prim.indices} do
			local accessor = d.accessors[id + 1]
			accessor.bufferView -= 1
			table.insert(accessors, accessor)
		end
		prim.attributes, prim.indices = {POSITION = base, NORMAL = base + 1}, base + 2
	end
	d.accessors, d.buffers[1].byteLength = accessors, #data
	return data
end)
local plainPlan = Pivots.preview(Hierarchy.read(plain, json), fixture()[1], filename)
assert(#plainPlan.parts == 5 and apply(plainPlan, history()) == 7)

local function badFile(reason, edit)
	local mutated = editedFile(edit)
	blocked(reason, function() Hierarchy.read(mutated, json) end)
end
badFile("position layout", function(d)
	d.bufferViews[2].byteStride = 24
	d.bufferViews[2].byteLength = 24 * d.accessors[1].count
end)
badFile("embedded", function(d) d.images = false end)
badFile("translation nodes", function(d) d.nodes[1].scale = {-1, 1, 1} end)
badFile("translation nodes", function(d) d.nodes[4].rotation = {0, 1, 0, 0} end)
badFile("translation nodes", function(d) d.nodes[4].matrix = {1} end)
badFile("repeated node", function(d) d.nodes[1].children[1] = 0 end)
badFile("sibling", function(d) d.nodes[3].name = "Left" end)
badFile("Empty marker", function(d) d.nodes[8].mesh = nil end)
badFile("one primitive", function(d) d.meshes[1].primitives[2] = d.meshes[1].primitives[1] end)
badFile("bounds mismatch", function(d) d.accessors[1].max[1] = 100 end)
badFile("geometry range", function(d) d.bufferViews[2].byteOffset = 5000 end)
badFile("embedded", function(d) d.images[1].uri = "external.png" end)
badFile("Ambiguous importer axes", function(d)
	d.nodes[6].translation[3], d.nodes[7].translation[3] = 0, 0
end)
badFile("Ambiguous importer axes", function(d)
	-- The first two centers are nearly parallel. All five lie in XY even
	-- though both hinge origins have a nonzero Z to be repaired.
	d.nodes[2].translation, d.nodes[3].translation = {-1, 0, 1}, {1, 0, 1}
	d.nodes[4].translation, d.nodes[5].translation = {11, 10, -1}, {9, -10, -1}
	d.nodes[6].translation, d.nodes[7].translation = {10, 10.015625, 0}, {1, 0, 0}
end)
blocked("header", function() Hierarchy.read(bytes:sub(1, -2), json) end)

local stale = fixture()
local old = preview(stale)
local clone = stale[7]:Clone()
stale[7]:Destroy()
clone.Parent = stale[6]
blocked("changed", function() apply(old, {}) end)
blocked("Preview again", function() apply(old, {}) end)
blocked("changed", function() Pivots.apply(preview(stale), function() return root end, {}) end)
blocked("undo unavailable", function() apply(preview(stale), {TryBeginRecording = function() return nil end}) end)
local changed = history()
changed.start = function() stale[10].MeshId = "substitute" end
blocked("changed", function() apply(preview(stale), changed) end)
assert(table.concat(changed.events) == "Cancel" and stale[3]:GetPivot() == origin)
local failed = history()
failed.fail = true
blocked("commit failed", function() apply(preview(stale), failed) end)
assert(table.concat(failed.events) == "CommitCancel")
assert(#preview(stale).changes == 7)
print(failures, "negative cases passed")

-- Drive the packaged entry point without opening Studio's file picker.
local function signal()
	return {Connect = function(self, fn) self.fire = fn end}
end
local controls, warnings, output = {}, {}, {}
local plugin = {}
function plugin:CreateToolbar() return self end
function plugin:CreateButton(id)
	controls[id] = {Click = signal()}
	return controls[id]
end
local workspace = Instance.new("Folder")
local selected = fixture()[1]
selected.Parent = workspace
local services = {
	Selection = {Get = function() return {selected} end, SelectionChanged = signal()},
	RunService = {IsEdit = function() return true end},
	ChangeHistoryService = history(),
	StudioService = {PromptImportFileAsync = function()
		return {Name = filename .. ".glb", Size = #bytes, GetBinaryContents = function() return bytes end}
	end},
	HttpService = json,
	EncodingService = {ComputeStringHash = function(_, data, algorithm)
		return (serde.hash(algorithm, data):gsub("..", function(pair) return string.char(tonumber(pair, 16)) end))
	end},
}
luau.load(source("Plugin.server"), {environment = {
	plugin = plugin, workspace = workspace, game = {GetService = function(_, key) return services[key] end},
	script = {Hierarchy = Hierarchy, Pivots = Pivots}, require = function(module) return module end,
	Enum = {HashAlgorithm = {Sha256 = "sha256"}},
	print = function(message) table.insert(output, message) end,
	warn = function(message) table.insert(warnings, message) end,
}})()
local show, commit = controls.BRCPreviewPivots, controls.BRCApplyPivots
assert(not commit.Enabled)
show.Click.fire()
assert(commit.Enabled and output[1]:find(serde.hash("sha256", bytes), 1, true))
assert(#warnings == 1 and warnings[1]:find("2 distinct mesh references", 1, true))
services.Selection.SelectionChanged.fire()
assert(not commit.Enabled)
show.Click.fire()
commit.Click.fire()
assert(not commit.Enabled and #Pivots.preview(tree, selected, filename).changes == 0)
show.Click.fire()
assert(not commit.Enabled and #services.ChangeHistoryService.events == 1)
print("Toolbar preview, digest, split warning, selection invalidation and apply passed")
