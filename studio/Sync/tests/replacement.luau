-- Shared Lune host, transform and undo stand-ins from sync.luau.
local fs = require("@lune/fs")
local rb = require("@lune/roblox")
local serde = require("@lune/serde")
local luau = require("@lune/luau")
local Audit = require("../../Audit/Audit")
local Findings = require("../../Audit/Findings")
local Shadows = require("../../Audit/Shadows")
local CFrame, Vector3 = rb.CFrame, rb.Vector3

return function(dir, Sync, world, storage, history, new, scales, blocked)
	local function read(name)
		return serde.decode("json", fs.readFile(dir .. "/" .. name .. ".json"))
	end
	local folder = storage.BRCSyncTemplates
	local function template(data)
		local model = new("Model", "BRC_" .. data.sha256, folder)
		for _, box in data.boxes do
			local mesh = new("MeshPart", box.name, model)
			mesh.Size = Vector3.new(table.unpack(box.size))
			mesh.CFrame = CFrame.new(table.unpack(box.position))
		end
		return model
	end

	local old = read("before")
	local initial = template(old)
	local index = Sync.index(old.sync)
	local id = old.sync[2][1]
	local all, selected, saved = {}, {}, {}
	for i = 1, 7 do
		local host = new("Model", "Door#1", world)
		local body = new("Part", "Collider", host)
		body.Anchored, body.CanCollide, body.CanTouch, body.CanQuery = true, true, true, true
		body.CFrame = CFrame.new(i * 5, i, -3) * CFrame.Angles(0, i / 7, 0)
		body.PivotOffset = CFrame.new(-1, .25, 0)
		host.PrimaryPart = body
		scales[Sync.key(host)] = 0.5 + i * .25
		host:SetAttribute("BRCAsset", id)
		host:SetAttribute("BRCPlacement", "gate-" .. i)
		host:SetAttribute("Access", i)
		host:AddTag("Door")
		local scriptNode = new("ModuleScript", "Unlock", host)
		scriptNode.Source = "return function(n) return n == script.Parent:GetAttribute('Access') end"
		local unlock = luau.load(scriptNode.Source, {environment = {script = scriptNode}})()
		assert(unlock(i) and not unlock(i + 1))
		saved[i] = {pivot = host:GetPivot(), scale = host:GetScale(), collider = body, scriptNode = scriptNode,
			unlock = unlock, frame = body.CFrame, offset = body.PivotOffset}
		all[i] = host
		if i < 7 then selected[i] = host end
	end
	local function preview(idx, hosts)
		return Sync.preview(idx, storage, world, hosts, "")
	end
	assert(Sync.apply(preview(index, all), storage, world, all, history) == 7)
	for i, host in all do saved[i].old = host.BRCVisual end

	if not fs.isFile(dir .. "/Review/replacement.json") then
		Findings.key = Sync.key
		local project = Findings.index(read("project"))
		local result = Findings.scan(Audit, Shadows, world, selected, project,
			{triangles = 6000, bytes = 1310720}, function() end)
		local function capture() return Findings.replacement(result, project, selected, world) end
		all[2]:SetAttribute("BRCPlacement", "gate-1")
		blocked("unique BRCPlacement", capture)
		all[2]:SetAttribute("BRCPlacement", "gate-2")
		local snapshot = capture()
		assert(#snapshot.hosts == 6 and result.raw.parts == 36 and result.totals.matched == 6)
		-- Lune serializes empty arrays as objects. Match Studio's empty inventory arrays.
		fs.writeFile(dir .. "/snapshot.json", (serde.encode("json", snapshot):gsub(":%{%}", ":[]")))
		print("Captured six managed placements, 36 parts")
		return
	end

	initial:Destroy()
	template(read("after"))
	local review = read("Review/replacement")
	local updated = Sync.index(review)
	local function batch() return preview(updated, selected) end
	blocked("exactly the audited", function() preview(updated, {all[1]}) end)
	selected[1] = all[7]
	blocked("differs from audit", batch)
	selected[1] = all[1]
	all[7]:SetAttribute("BRCPlacement", "gate-2")
	blocked("Duplicate BRCPlacement", batch)
	all[7]:SetAttribute("BRCPlacement", "gate-7")
	local host = review.hosts[2]
	host.pivot[4] += .01
	blocked("Pivot differs", batch)
	host.pivot[4] -= .01
	host.scale += .1
	blocked("Scale differs", batch)
	host.scale -= .1
	local digest = host.from
	host.from = string.rep("a", 64)
	blocked("visual differs", batch)
	host.from = digest
	local ref = new("ObjectValue", "Hook", world)
	ref.Value = all[4].BRCVisual
	blocked("Gameplay reference", batch)
	ref:Destroy()
	local stale = batch()
	all[4]:SetAttribute("BRCPlacement", "other")
	blocked("differs from audit", function() Sync.apply(stale, storage, world, selected, history) end)
	all[4]:SetAttribute("BRCPlacement", "gate-4")
	assert(history.began == 1)
	local begin = history.TryBeginRecording
	function history:TryBeginRecording()
		all[5]:SetAttribute("BRCPlacement", "other")
		return "fixture"
	end
	blocked("Selection or scene changed", function() Sync.apply(batch(), storage, world, selected, history) end)
	assert(history.cancelled == 1)
	history.TryBeginRecording = begin
	all[5]:SetAttribute("BRCPlacement", "gate-5")
	selected[1], selected[6] = selected[6], selected[1]
	local plan = batch()
	assert(plan.changes == 6)
	for i, node in all do assert(node.BRCVisual == saved[i].old) end
	assert(Sync.apply(plan, storage, world, selected, history) == 6)
	assert(batch().changes == 0 and history.committed == 2)
	for i, node in all do
		local before = saved[i]
		assert(node.PrimaryPart == before.collider and node.Collider.CanCollide and node.Collider.CanQuery
			and node.Collider.CanTouch and node.Collider.CFrame == before.frame and node.Collider.PivotOffset == before.offset)
		assert(node:HasTag("Door") and node.Unlock == before.scriptNode and before.unlock(i) and not before.unlock(i + 1))
		assert(node:GetPivot() == before.pivot and node:GetScale() == before.scale)
		assert(node.BRCVisual:GetPivot() == before.pivot and node.BRCVisual:GetScale() == before.scale)
		assert((node.BRCVisual == before.old) == (i == 7))
	end
	print("Six replacements, six KEEP, one untouched control, behavior and rollback passed")
end
