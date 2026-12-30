local Audit = require("../Audit")
local Findings = require("../Findings")
local Shadows = require("../Shadows")
local serde = require("@lune/serde")
local process = require("@lune/process")
local fs = require("@lune/fs")

local function blocked(reason, fn)
	local ok, err = pcall(fn)
	assert(not ok and tostring(err):find(reason, 1, true), ("Expected '%s', got %s"):format(reason, err))
end
local function encode(data)
	return (serde.encode("json", data):gsub(":%{%}", ":[]"))
end
local function node(parent, class, name)
	local self = {ClassName = class, Name = name, Parent = parent, children = {}, Transparency = 0}
	function self:IsA(kind)
		return kind == class or kind == "TriangleMeshPart" and class == "MeshPart"
			or kind == "BasePart" and (class == "Part" or class == "MeshPart")
	end
	function self:IsDescendantOf(root)
		return self.Parent and (self.Parent == root or self.Parent:IsDescendantOf(root))
	end
	function self:GetAttribute(attr)
		assert(attr == "BRCAsset")
		return self.id
	end
	function self:FindFirstChildOfClass(key)
		assert(key == "PackageLink")
		return self.link
	end
	function self:GetFullName() return self.Name end
	function self:GetChildren() return self.children end
	if parent then table.insert(parent.children, self) end
	return self
end

local function binding(object)
	return {SourceType = {Name = "Object"}, Object = object}
end
local function source(name, hash)
	return {id = name .. "_123456789abc", sha256 = string.rep("a", 64),
		content_sha256 = string.rep(hash, 64), triangles = 100, texture_bytes = 4096, path = name .. ".glb"}
end
local a, b, c = source("Oak", "b"), source("Ash", "b"), source("Fir", "c")
c.texture_bytes = nil
local project = {exit = 0, result = {schema = "brc.project-audit.v1", assets = {a, b, c}}}
local index = Findings.index(project)
for _, values in {{exit = 1}, {}, 1, {exit = 0, result = {schema = "wrong"}}} do
	blocked("successful", function() Findings.index(values) end)
end
for _, field in {"id", "path", "triangles", "texture_bytes", "sha256", "content_sha256"} do
	local value = a[field]
	a[field] = if field == "triangles" then math.huge else -1
	blocked("Invalid", function() Findings.index(project) end)
	a[field] = value
end
b.triangles = 99
blocked("Conflicting", function() Findings.index(project) end)
b.triangles = 100
project.result.assets[4] = a
blocked("Duplicate", function() Findings.index(project) end)
project.result.assets[4] = nil

local world = node(nil, "Workspace", "Workspace")
local area = node(world, "Model", "Market")
local image = node(nil, "EditableImage", "Paint")
image.Size = {X = 512, Y = 512}
local model = node(nil, "EditableMesh", "Model")
local reads = 0
function model:GetFaces()
	reads += 1
	return {1, 2, 3}
end
local function placed(id)
	local host = node(area, "Model", "Item#/[]")
	host.id = id
	local part = node(host, "MeshPart", "Seat")
	part.MeshContent, part.TextureContent = binding(model), binding(image)
	part.CanCollide, part.CollisionFidelity = true, {Name = "PreciseConvexDecomposition"}
	return host, part
end
local first, seat = placed(a.id)
local second = placed(a.id)
local third = placed(b.id)
local fourth = placed(c.id)
local function scan(picked, caps)
	return Findings.scan(Audit, Shadows, world, picked, index, caps or {triangles = 300, bytes = 1048576}, function() end)
end
local function find(result, category, text)
	for _, row in result.entries do
		if row.category == category and row.title:find(text, 1, true) then return row end
	end
end
local result = scan({area, first, seat})
assert(reads == 1 and result.raw.root == "Market" and result.raw.visited == 9)
assert(encode(result.raw) == encode(Audit.report(nil, area, 100, false)))
assert(result.raw.review.preciseCollision.count == 4 and result.raw.collidableCandidates == 4)
assert(result.totals.triangles == 12 and result.totals.bytes == 1048576)
assert(result.totals.sourceTriangles == 400 and result.totals.sourceBytes == 4096 and result.totals.unknownSources == 1)
assert(result.summary:find("OVER  400") and not result.summary:find("OVER  1048576"))
assert(find(result, "Sources", "2 identical").nodes[3] ~= fourth)
assert(#find(result, "Sources", "2 identical").nodes == 3)
assert(find(result, "Physics", "collidable").nodes[1] == seat)
assert(find(result, "Reuse", "texture object:1") and find(result, "Reuse", "mesh object:1"))
assert(#result.handoff.placements == 4 and result.handoff.placements[2].path == "Market/Item%23%2F%5B%5D[2]")
local market = find(scan(nil), "Areas", "Market")
assert(market.nodes[1] == area and market.detail:find("12 known triangles · 1048576 est. bytes"))
local multiple = scan({first, second, first, seat})
assert(multiple.raw.parts == 2 and multiple.raw.mesh.repeated == 1 and #multiple.handoff.placements == 2)
local exact = scan({first}, {triangles = 100, bytes = 1048576})
assert(not exact.summary:find("OVER") and exact.totals.matched == 1)
local over = scan({first}, {triangles = 2, bytes = 1048575})
assert(over.entries[1].rank == 1 and over.summary:find("OVER  3") and over.summary:find("OVER  1048576"))
blocked("Select", function() scan({}) end)
blocked("Select", function() scan({image}) end)
local nested = node(first, "Part", "Nested")
nested.id = b.id
assert(#scan({first}).handoff.placements == 1)
nested.id = nil
local unmatched = node(world, "Model", "Missing")
unmatched.id = "Oak_123456789ab0"
assert(find(scan({unmatched}), "Sources", unmatched.id).detail:find("No source match"))
unmatched.id = 42
assert(#scan({unmatched}).handoff.placements == 0)
local chunks = Findings.chunks(string.rep("x", 11999) .. string.rep("🌿", 6400))
for _, chunk in chunks do assert(utf8.len(chunk) and #chunk <= 12000) end
assert(#chunks == 4 and table.concat(chunks) == string.rep("x", 11999) .. string.rep("🌿", 6400))
blocked("2 MiB", function() Findings.chunks(string.rep("a", 2097153)) end)

-- Optional end-to-end CLI input and an export for the native parser.
if process.args[1] and process.args[1] ~= "-" then
	local data = serde.decode("json", fs.readFile(process.args[1]))
	local real, count = Findings.index(data)
	for i, host in {first, second, third, fourth} do host.id = data.result.assets[1 + (i - 1) % count].id end
	index = real
	result = scan({area})
	assert(result.totals.matched == 4)
	print("CLI project matched", count, "sources")
end
if process.args[2] then
	assert(not fs.isFile(process.args[2]))
	fs.writeFile(process.args[2], encode(result.handoff))
end

-- Transaction faults, including reentrant edits after recording starts.
local function prop()
	local part = node(area, "Part", "Trim")
	part.value, part.Anchored, part.Locked = true, true, false
	part.CanCollide, part.CanTouch, part.CanQuery = false, false, false
	return setmetatable(part, {
		__index = function(t, key) if key == "CastShadow" then return t.value end end,
		__newindex = function(t, key, value)
			if key == "CastShadow" then
				if t.fail == value then error("write denied") end
				t.value = value
				if value and t.onRestore then t.onRestore() end
			else rawset(t, key, value) end
		end,
	})
end
local one, two = prop(), prop()
local picked = {one, two}
local selection = {Get = function() return picked end}
local begin, fail, commit, cancel
local history = {
	TryBeginRecording = function() if begin then return begin() end return "ticket" end,
	FinishRecording = function(_, ticket, action)
		assert(ticket == "ticket")
		if action == "commit" then
			if fail then error("commit failed") end
			commit = true
		else
			assert(action == "cancel")
			cancel = true
			if fail == "cancel" then error("cancel failed") end
		end
	end,
}
local injected = require("@lune/luau").load(fs.readFile("studio/Audit/Shadows.luau"), {environment = {
	Enum = {FinishRecordingOperation = {Commit = "commit", Cancel = "cancel"}},
}})()
local function preview() return injected.preview({one, two}, world, selection) end
local function apply(plan)
	return injected.apply(plan, world, selection, history, function() end)
end
local function reject(reason, modify)
	local plan = preview()
	assert(one.CastShadow and two.CastShadow)
	if modify then modify() end
	blocked(reason, function() apply(plan) end)
	assert(one.CastShadow and two.CastShadow and not commit)
end
reject("expired", function() picked = {one, prop()} end)
picked = {one, two}
reject("expired", function() two.Parent = world end)
two.Parent = area
reject("expired", function() area.Name = "Changed" end)
area.Name = "Market"
reject("linked", function() area.link = true end)
area.link = nil
for _, field in {"Locked", "CanCollide", "CanTouch", "CanQuery"} do
	reject("expired", function() one[field] = true end)
	one[field] = false
end
begin = function() return nil end
reject("Undo unavailable")
begin = function() two.Locked = true return "ticket" end
reject("expired")
assert(cancel)
two.Locked, begin, cancel = false, nil, nil
two.fail = false
reject("write denied")
assert(cancel)
two.fail, fail = nil, true
reject("commit failed")
fail = "cancel"
reject("Rollback failed")
one.fail, fail = true, true
blocked("Rollback failed", function() apply(preview()) end)
assert(not one.CastShadow and two.CastShadow)
one.fail, one.value = nil, true

-- Restoring the first part can trigger an edit to an already restored part.
for _, reason in {"write denied", "commit failed"} do
	local first, second = prop(), prop()
	picked = {first, second}
	cancel, fail = nil, reason == "commit failed"
	if not fail then
		local third = prop()
		third.fail = false
		table.insert(picked, third)
	end
	first.onRestore = function()
		assert(cancel and second.CastShadow)
		second.CastShadow = false
	end
	local ok, message = pcall(apply, injected.preview(picked, world, selection))
	assert(not ok and cancel and not commit and first.CastShadow and not second.CastShadow)
	assert(message:find("Rollback failed. Discard the local copy.", 1, true) == 1, message)
	assert(message:find(reason, 1, true) and message:find("Shadow was not restored", 1, true))
end
picked = {one, two}
fail = nil
local plan = preview()
assert(apply(plan) == 2 and commit and not one.CastShadow and not two.CastShadow)
blocked("expired", function() apply(plan) end)
assert(not Shadows.eligible(one))

local large = node(world, "Folder", "Town")
for i = 1, 20000 do
	local part = node(large, "MeshPart", "Building")
	part.MeshId, part.TextureID = tostring(i % 700 + 1), tostring(i % 200 + 1)
	part.CollisionFidelity, part.CanCollide = {Name = "Default"}, true
end
local special = node(large, "MeshPart", "Unique")
special.MeshContent, special.TextureContent = binding(model), binding(image)
local ticks, start, last, worst = 0, os.clock(), os.clock(), 0
local function tick()
	local now = os.clock()
	worst = math.max(worst, now - last)
	last = now
	ticks += 1
end
local town = Findings.scan(Audit, Shadows, world, {large}, nil, {triangles = 1, bytes = 1}, tick)
tick()
assert(town.raw.mesh.omitted == 601 and town.raw.texture.omitted == 101)
assert(town.totals.triangles == 3 and town.totals.bytes == 1048576)
assert(town.totals.unknownMeshes == 20000 and town.totals.unknownImages == 200 and ticks > 600)
print(("Core passed · %d nodes / %d findings / %.1f ms / %d checkpoints / max gap %.1f ms"):format(
	town.raw.visited, #town.entries, (os.clock() - start) * 1000, ticks, worst * 1000))
blocked("cancelled", function()
	Findings.scan(Audit, Shadows, world, {large}, nil, {}, function() error("cancelled") end)
end)
local wide = node(world, "Folder", "Wide")
wide.children = table.create(100000, special)
blocked("100,000 nodes", function() scan({wide}) end)
