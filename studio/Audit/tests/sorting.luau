-- Run against the built plugin. Time the final checkpoint separately from traversal.
local rb = require("@lune/roblox")
local luau = require("@lune/luau")
local fs = require("@lune/fs")
local file = assert(require("@lune/process").args[1], "Pass BRCAudit.rbxmx")
local plugin = rb.deserializeModel(fs.readFile(file))[1]
local Audit = luau.load(plugin.Audit.Source)()
local Findings = luau.load(plugin.Findings.Source)()
local Shadows = luau.load(plugin.Shadows.Source)()

local empty = {}
local function children(self) return self.children or empty end
local function attribute(self) return self.id end
local function isA(self, class) return self.ClassName == class end
local function scene(count, mixed)
	local root = {Name = "Town", ClassName = "Folder", children = table.create(count),
		IsA = isA, GetAttribute = attribute, GetChildren = children}
	for i = 1, count do
		local n = if mixed then i % 4099 else i
		local item = {Name = "Shop", ClassName = "Model", Parent = root, id = ("Shop_%012x"):format(n),
			IsA = isA, GetAttribute = attribute, GetChildren = children}
		root.children[i] = item
	end
	return root
end
local function scan(root, index, tick)
	return Findings.scan(Audit, Shadows, root, nil, index, {triangles = 100, bytes = 4096}, tick)
end
local function measure(root, index)
	local start = os.clock()
	local last, ticks, ranking, worst = start, 0, 0, 0
	local result = scan(root, index, function(_, phase)
		local now = os.clock()
		if phase == "findings" then
			ranking += 1
			if ranking > 1 then worst = math.max(worst, now - last) end
		end
		ticks += 1
		last = now
	end)
	local stop = os.clock()
	print(("%d nodes / %d findings / %.2f ms / %d checkpoints / %d ranking / %.2f ms max ranking gap / %.2f ms tail")
		:format(result.raw.visited, #result.entries, (stop - start) * 1000, ticks, ranking,
			worst * 1000, (stop - last) * 1000))
	return result, ranking
end

local function tied()
	local result, ticks = measure(scene(99999, false))
	assert(#result.entries == 99999 and #result.handoff.placements == 99999)
	for i, entry in result.entries do assert(entry.order == i) end
	assert(ticks >= 100, "Final sort has no bounded checkpoints")
end
tied()

-- Uneven runs, mixed priorities and weights, and one large duplicate group.
local assets = {}
for i = 1, 2001 do
	assets[i] = {id = ("Shop_%012x"):format(i), path = i .. ".glb", sha256 = string.rep("a", 64),
		content_sha256 = string.rep("a", 64), triangles = 50, texture_bytes = 16}
end
local index = Findings.index({exit = 0, result = {schema = "brc.project-audit.v1", assets = assets}})
local root = scene(9701, true)
local result, ticks = measure(root, index)
local expected = table.clone(result.entries)
table.sort(expected, function(a, b)
	if a.rank ~= b.rank then return a.rank < b.rank end
	if a.weight ~= b.weight then return a.weight > b.weight end
	return a.order < b.order
end)
assert(#expected == 4100)
local seen, aliases = {}, false
for i, entry in result.entries do
	assert(entry == expected[i] and not seen[entry.order])
	seen[entry.order] = true
	if entry.title:find("identical local sources") then
		aliases = true
		local prev = ""
		for _, node in entry.nodes do
			assert(node.id >= prev)
			prev = node.id
		end
	end
end
assert(aliases and ticks > 10)

-- Pause inside the final merge, as task.wait would, then cancel on resume.
local thread = coroutine.create(function()
	local calls = 0
	scan(root, index, function(_, phase)
		if phase == "findings" then
			calls += 1
			if calls == ticks - 2 then
				coroutine.yield("paused")
				error("cancelled", 0)
			end
		end
	end)
	error("Published a partial result")
end)
local ok, state = coroutine.resume(thread)
assert(ok and state == "paused", tostring(state))
ok, state = coroutine.resume(thread)
assert(not ok and tostring(state):find("cancelled", 1, true), tostring(state))
print("Ordering, live yield and cancellation passed")

-- The plugin sorts all identities before measuring or truncating them. Compare
-- the exact raw top 100 with the standalone native sort, including string IDs.
local bindings = scene(2049, false)
for i, item in bindings.children do
	item.id, item.ClassName = nil, "MeshPart"
	item.MeshId, item.TextureID = tostring(i % 991 + 1), tostring(i % 513 + 1)
end
local native = Audit.report(nil, bindings, 100, false)
local checkpoints = 0
local observed = scan(bindings, nil, function(_, phase)
	if phase == "bindings" then checkpoints += 1 end
end)
assert(checkpoints > 10)
for _, kind in {"mesh", "texture"} do
	local actual, reference = observed.raw[kind], native[kind]
	assert(#actual.groups == 100 and actual.omitted == reference.omitted)
	for i, group in actual.groups do
		local wanted = reference.groups[i]
		assert(group.id == wanted.id and group.placements == wanted.placements and group.paths[1] == wanted.paths[1])
	end
end
print("Plugin and standalone inventory order agree")
