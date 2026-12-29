-- Run from a delivery_sync.py result folder with the same arguments as
-- placements.luau, followed by its path. Keep the original regression test intact.
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local args = require("@lune/process").args
local Vector3 = require("@lune/roblox").Vector3
local setup = fs.readFile(args[3]) .. [[

return Sync, storage, workspace, hosts, saved, templates, history, v1, v2, batch, preview
]]
local Sync, storage, workspace, hosts, saved, templates, history, v1, v2, batch, preview =
	luau.load(setup, {environment = {require = require}})()
local changed = args[2]
local subset, keep = {}, nil
for i, host in hosts do
	if saved[i].id == changed then
		table.insert(subset, host)
	else
		keep = host
	end
end
assert(#subset == 4 and keep)
local function changedOnly(data, count)
	local plan = Sync.preview(data, storage, workspace, subset, "")
	assert(plan.changes == count and #plan.rows == 4)
	for _, row in plan.rows do
		assert(row.id == changed and row.action == (if count == 0 then "KEEP" else "REPLACE"))
	end
	local records = history.records
	assert(Sync.apply(plan, storage, workspace, subset, history) == count)
	assert(history.records == records + (if count == 0 then 0 else 1))
	for i, host in hosts do
		local orig = saved[i]
		local swapped = orig.id == changed and count > 0
		assert((host.BRCVisual ~= orig.visual) == swapped)
		if swapped then
			assert(not orig.visual.Parent)
			orig.visual = host.BRCVisual
			orig.sha = data.ids[changed].sha
		end
		assert(host.BRCVisual:GetAttribute("BRCSyncDigest") == orig.sha)
		assert(host:GetPivot() == orig.pivot and host.Control == orig.control)
	end
end
changedOnly(v2, 0)
local rail = templates:FindFirstChild(v2.ids[changed].name)
rail.Parent = nil
batch(v1, 4)
rail.Parent = templates
changedOnly(v2, 4)
changedOnly(v2, 0)
batch(v2, 0)
print("Explicit changed-only replacement and repeat passed")

local refusals = 0
local function refuse(label, reason, action)
	local records = history.records
	local ok, err = pcall(action)
	assert(not ok and tostring(err):find(reason, 1, true), label .. " unexpected result: " .. tostring(err))
	assert(history.records == records and history.commits == records)
	for i, host in hosts do
		assert(host.BRCVisual == saved[i].visual and host.Control == saved[i].control)
	end
	refusals += 1
	print("Rejected", label, reason)
end
local function encode(vec)
	return ("%.9g,%.9g,%.9g"):format(vec.X, vec.Y, vec.Z)
end
local function alter(visual, key, value, label, reason, action)
	local original = visual:GetAttribute(key)
	visual:SetAttribute(key, value)
	assert(visual:GetAttribute(key) ~= original, label .. " mutation lost")
	refuse(label, reason, action or function() preview(v2) end)
	visual:SetAttribute(key, original)
end
local min, max = "BRCSyncMin", "BRCSyncMax"
local mismatch = "Same digest with different import scale or geometry"
local invalid = "Invalid stored bound"
local pivot = "Scale or scene pivot mismatch"
for _, host in {keep, subset[1]} do
	local visual = host.BRCVisual
	local id = host:GetAttribute("BRCAsset")
	local file = v2.ids[id]
	local lo, hi = visual:GetAttribute(min), visual:GetAttribute(max)
	assert(type(lo) == "string" and type(hi) == "string")
	-- Perturb every endpoint by one float32 step, well below the geometric tolerance.
	for key, vec in {[min] = file.lo, [max] = file.hi} do
		for i, axis in {"X", "Y", "Z"} do
			local cells = {vec.X, vec.Y, vec.Z}
			local raw = buffer.create(4)
			buffer.writef32(raw, 0, cells[i])
			buffer.writeu32(raw, 0, buffer.readu32(raw, 0) + 1)
			cells[i] = buffer.readf32(raw, 0)
			local shifted = Vector3.new(table.unpack(cells))
			assert(shifted ~= vec)
			alter(visual, key, encode(shifted), id .. " " .. key .. "." .. axis .. " one ULP", mismatch)
		end
	end
	alter(visual, min, nil, "missing minimum", "Inconsistent stored bounds")
	alter(visual, max, file.hi, "mixed storage types", "Inconsistent stored bounds")
	alter(visual, min, "0,0", "short minimum", invalid)
	alter(visual, max, "1,2,3,4", "extra component", invalid)
	alter(visual, min, string.rep("0", 65), "oversized value", invalid)
	alter(visual, max, "1e999,0,0", "nonfinite maximum", invalid)
	alter(visual, min, encode(file.hi + Vector3.one), "inverted bounds", "Invalid managed visual")
	alter(visual, max, encode(file.hi + Vector3.one), "inflated maximum", pivot)
	alter(visual, "BRCSyncParts", 2, "wrong part count", "Mesh count mismatch")
	visual:SetAttribute(min, file.lo)
	visual:SetAttribute(max, file.hi)
	local roundedLo, roundedHi = visual:GetAttribute(min), visual:GetAttribute(max)
	batch(v2, 0)
	local step = math.max(1 / 65536, math.max(math.abs(roundedLo.X),math.abs(roundedHi.Z)) * 2^-22)
	alter(visual, min, roundedLo - Vector3.new(step, 0, 0), "legacy min drift", mismatch)
	alter(visual, max, roundedHi + Vector3.new(0, 0, step), "legacy max drift", mismatch)
	visual:SetAttribute(min, lo)
	visual:SetAttribute(max, hi)
	if roundedLo ~= file.lo then
		alter(visual, min, encode(roundedLo), "rounded minimum claiming legacy precision", mismatch)
	elseif roundedHi ~= file.hi then
		alter(visual, max, encode(roundedHi), "rounded maximum claiming legacy precision", mismatch)
	end
	batch(v2, 0)
end

-- Keep the template and placements unchanged while editing only in-memory input copies.
local function rows()
	return require("@lune/serde").decode("json", fs.readFile("v2/Ready/sync.json"))
end
local bad = rows()
for i = 2, #bad do
	if bad[i][1] == keep:GetAttribute("BRCAsset") then bad[i][4] -= 0.0001 end
end
refuse("conflicting duplicate geometry", "Conflicting rows", function() Sync.index(bad) end)
for _, scale in {1.000001, 2} do
	local scaled = rows()
	for i = 2, #scaled do
		for col = 4, 9 do scaled[i][col] *= scale end
	end
	refuse("scale factor " .. scale, if scale == 2 then pivot else mismatch,
		function() preview(Sync.index(scaled)) end)
end
local mesh = keep.BRCVisual.Mesh
local size = mesh.Size
mesh.Size *= 1.5
refuse("physical mesh resize", pivot, function() preview(v2) end)
mesh.Size = size

-- Revalidate an actual pending mixed replacement. A bad KEEP row or a
-- structurally invalid outgoing visual must block all four swaps before recording.
rail.Parent = nil
local function pending(host, value, label, reason)
	local plan = preview(v1)
	assert(plan.changes == 4)
	alter(host.BRCVisual, max, value, label, reason, function()
		Sync.apply(plan, storage, workspace, hosts, history)
	end)
end
local panel = v1.ids[changed]
pending(keep, encode(panel.hi + Vector3.new(0.0001, 0, 0)), "KEEP after preview", mismatch)
pending(subset[1], "bad,0,0", "REPLACE malformed after preview", invalid)
pending(subset[1], encode(v2.ids[changed].hi + Vector3.one), "REPLACE inflated after preview", pivot)
batch(v1, 4)
rail.Parent = templates
batch(v2, 4)
batch(v2, 0)
assert(history.records == 6 and history.commits == 6)
assert(refusals >= 41 and refusals <= 43)
print("Passed", refusals, "refusals, both legacy repeats, mixed recovery and final no-op")

-- Characterize the outgoing-only case separately. Its digest is absent from
-- the destination index. Geometry checks still apply to the old visual.
rail.Parent = nil
local outgoing = subset[1].BRCVisual
local original = outgoing:GetAttribute(max)
local modified = encode(v2.ids[changed].hi + Vector3.new(0.0001, 0, 0))
assert(modified ~= original)
outgoing:SetAttribute(max, modified)
local ok, result = pcall(preview, v1)
outgoing:SetAttribute(max, original)
if ok then
	assert(result.changes == 4)
	print("Outgoing-only 0.0001 stud drift within mesh tolerance accepted in preview")
else
	print("Outgoing-only 0.0001 stud drift blocked in preview", tostring(result))
end
assert(history.commits == 6 and history.records == 6)
rail.Parent = templates
batch(v2, 0)
