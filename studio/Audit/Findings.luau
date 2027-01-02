-- Keep selectable instances, project estimates and raw Studio evidence separate.
local Findings = {}

-- Lune can wrap one Instance with several userdata. Studio uses native identity.
function Findings.key(node)
	return node
end

local function validId(id)
	if type(id) ~= "string" then return false end
	local stem, suffix = id:match("^([%w_%-]+)_([0-9a-f]+)$")
	return stem and #stem <= 48 and #suffix == 12
end

local function digest(value)
	return type(value) == "string" and #value == 64 and value:match("^[0-9a-f]+$")
end

local function integer(value)
	return type(value) == "number" and value >= 0 and value <= 9007199254740991 and value % 1 == 0
end

function Findings.index(data)
	assert(type(data) == "table" and data.exit == 0 and type(data.result) == "table"
		and data.result.schema == "brc.project-audit.v1", "Open a successful brc audit --json report")
	local assets = data.result.assets
	assert(type(assets) == "table" and #assets > 0 and #assets <= 5000, "Expected 1–5,000 sources")
	local index, content, paths = {}, {}, {}
	for i, asset in assets do
		assert(integer(i) and i > 0 and i <= #assets and type(asset) == "table"
			and validId(asset.id) and digest(asset.sha256) and digest(asset.content_sha256)
			and type(asset.path) == "string" and #asset.path > 0 and #asset.path <= 4096
			and integer(asset.triangles) and (asset.texture_bytes == nil or integer(asset.texture_bytes)),
			"Invalid source row")
		assert(not index[asset.id] and not paths[asset.path], "Duplicate project ID or path")
		local prior = content[asset.content_sha256]
		assert(not prior or (prior.sha256 == asset.sha256 and prior.triangles == asset.triangles
			and prior.texture_bytes == asset.texture_bytes), "Conflicting costs for identical source content")
		index[asset.id], content[asset.content_sha256], paths[asset.path] = asset, asset, true
	end
	for i = 1, #assets do assert(assets[i], "Missing source row") end
	return index, #assets
end

local function scope(world, picked)
	if not picked then return world end
	assert(#picked > 0 and #picked <= 1000, "Select 1–1,000 Workspace roots")
	local marked, roots = {}, {}
	for _, node in picked do
		assert(node:IsDescendantOf(world), "Select only Workspace descendants")
		marked[Findings.key(node)] = true
	end
	for _, node in picked do
		local parent = node.Parent
		while parent ~= world and not marked[Findings.key(parent)] do parent = parent.Parent end
		if parent == world and marked[Findings.key(node)] == true then
			table.insert(roots, node)
			marked[Findings.key(node)] = "included"
		end
	end
	if #roots == 1 then return roots[1] end
	-- A virtual folder gives sibling suffixes and shared identities across roots.
	return {Name = "Selection", IsA = function() return false end, GetChildren = function() return roots end}, true
end

local function addCost(total, amount)
	assert(integer(total + amount), "Cost exceeds exact integer range")
	return total + amount
end

local function budget(value, cap, unit)
	return ("%s%s / %s %s"):format(if value > cap then "OVER  " else "", value, cap, unit)
end

-- Native sort comparators cannot yield. Sort bounded runs, then merge references
-- with checkpoints even while copying the last, unpaired run. All three callers
-- have a total order (including the original ordinal for otherwise tied findings).
local BLOCK = 256
local function sorted(items, less, checkpoint)
	local size, width = #items, BLOCK
	if size <= width then
		table.sort(items, less)
		return items
	end
	local run, ordered = {}, true
	for first = 1, size, width do
		local last = math.min(first + width - 1, size)
		for i = first + 1, last do
			if less(items[i], items[i - 1]) then
				table.clear(run)
				table.move(items, first, last, 1, run)
				table.sort(run, less)
				table.move(run, 1, #run, first, items)
				break
			end
		end
		if first > 1 and less(items[first], items[first - 1]) then ordered = false end
		checkpoint()
	end
	if ordered then return items end

	local output = table.create(size)
	while width < size do
		for first = 1, size, width * 2 do
			local middle = first + width
			local last = math.min(middle + width - 1, size)
			local left, right = first, middle
			for i = first, last do
				if right <= last and (left >= middle or less(items[right], items[left])) then
					output[i] = items[right]
					right += 1
				else
					output[i] = items[left]
					left += 1
				end
				if i % BLOCK == 0 or i == size then checkpoint() end
			end
		end
		items, output = output, items
		width *= 2
	end
	return items
end

function Findings.scan(audit, shadows, world, picked, index, caps, tick)
	local root, virtual = scope(world, picked)
	local entries, placements, bindings, ancestors, hosts = {}, {}, {}, {}, {}
	local areas, areaOf, sources, collisions, unknown, casters = {}, {}, {}, {}, {}, {}
	local raw, mesh, texture
	local totals = {triangles = 0, bytes = 0, unknownMeshes = 0, unknownImages = 0,
		sourceTriangles = 0, sourceBytes = 0, unknownSources = 0, matched = 0}
	local observer = {tick = tick}
	function observer.sort(items, less, phase)
		tick(raw.visited, phase)
		return sorted(items, less, function() tick(raw.visited, phase) end)
	end
	local function add(category, rank, weight, title, detail, nodes)
		if #entries % 128 == 0 then tick(raw.visited) end
		table.insert(entries, {category = category, rank = rank, weight = weight, title = title,
			detail = detail, nodes = nodes, order = #entries + 1})
	end
	local function collect(map, key, node)
		local group = map[key]
		if not group then
			group = {}
			map[key] = group
		end
		table.insert(group, node)
		return group
	end

	function observer.visit(report, node, path, parent, mode, triangles)
		raw, mesh, texture = report, report.mesh, report.texture
		if report.visited % 64 == 0 then tick(report.visited) end
		if virtual and node == root then return end
		if parent and not (virtual and parent == root) then
			assert(node.Parent == parent, "Scene changed. Scan again.")
		end
		local area = if parent then areaOf[parent] else nil
		if parent == root and (node:IsA("Model") or node:IsA("Folder")) then
			area = {node = node, path = path, parts = 0, complex = 0, triangles = 0, bytes = 0}
			table.insert(areas, area)
		end
		areaOf[node] = area
		if area and node:IsA("BasePart") then area.parts += 1 end
		if mode and mode ~= "Box" and mode ~= "Hull" then
			local name = if mode == "Default" or mode == "PreciseConvexDecomposition" then mode else "Unknown"
			if node.CanCollide then
				if area and name ~= "Unknown" then area.complex += 1 end
				name ..= " · collidable"
			end
			collect(collisions, name, node)
		end
		if triangles then
			if area then area.triangles += triangles end
			collect(bindings, "operations", node)
		elseif node:IsA("PartOperation") then
			totals.unknownMeshes += 1
			collect(unknown, "operations", node)
		end
		if shadows.eligible(node) then table.insert(casters, node) end
		local id = node:GetAttribute("BRCAsset")
		local nested = parent and ancestors[parent]
		ancestors[node] = nested or id ~= nil
		if id == nil then return end
		if nested or not validId(id) or not (node:IsA("Model") or node:IsA("BasePart")) then
			collect(unknown, "invalid or nested BRCAsset", node)
			return
		end
		table.insert(placements, {id = id, path = path})
		-- Replacement is limited to 1,000 selected roots. Larger inventories
		-- need only the ordinary handoff rows.
		if picked and #hosts < #picked then table.insert(hosts, node) end
		collect(sources, id, node)
	end

	function observer.binding(items, group, node)
		if group then
			collect(bindings, group, node)
		else
			collect(unknown, if items == mesh then "mesh slots" else "texture slots", node)
		end
	end

	local groups = 0
	function observer.group(items, group)
		groups += 1
		if groups % 64 == 0 or group.faces then tick(raw.visited) end
		local kind = if items == mesh then "mesh" else "texture"
		local nodes = bindings[group]
		local label = ("%s %s  ×%d"):format(kind, group.id, group.placements)
		if group.placements > 1 then
			add("Reuse", 5, group.placements, label, "Shared binding only. Keep reuse when intentional. Check placement density.", nodes)
		end
		if group.faces or group.width then
			-- Count a shared image once per area, even across many slots.
			for i, node in nodes do
				if i % 1024 == 0 then tick(raw.visited) end
				local area = areaOf[node]
				if area then
					if group.faces then
						area.triangles += group.faces
					elseif area.lastImage ~= group then
						area.bytes += group.width * group.height * 4
						area.lastImage = group
					end
				end
			end
			local cost = if group.faces then group.faces * group.placements else group.width * group.height * 4
			local unit = if group.faces then "placed faces" else "estimated RGBA8 bytes"
			local cap = if group.faces then caps.triangles else caps.bytes
			if group.faces then
				totals.triangles = addCost(totals.triangles, cost)
			else
				totals.bytes = addCost(totals.bytes, cost)
			end
			add("Cost", if cost > cap then 1 else 3, cost / cap, label .. "  ·  " .. cost .. " " .. unit,
				if group.faces then "Try a lower-detail mesh. Compare silhouettes."
				else "Try a smaller map. Check close-ups and labels.", nodes)
		else
			if items == mesh then totals.unknownMeshes += group.placements else totals.unknownImages += 1 end
			if group.placements == 1 then
				collect(unknown, kind .. " bindings", nodes[1])
			end
		end
	end

	local report = audit.report(nil, root, 100, false, observer)
	totals.triangles = addCost(totals.triangles, report.operations.knownTriangles)
	totals.unknownMeshes += mesh.unresolved.count
	totals.unknownImages += texture.unresolved.count
	if bindings.operations then
		add("Cost", if report.operations.knownTriangles > caps.triangles then 1 else 3, report.operations.knownTriangles / caps.triangles,
			report.operations.knownTriangles .. " known CSG triangles",
			"Inspect the largest operation first · " .. report.operations.largest.path, bindings.operations)
	end
	for name, nodes in collisions do
		local active = name:find("collidable", 1, true)
		add("Physics", if active then 2 else 4, #nodes, name .. "  ×" .. #nodes,
			"Inspect collision hulls and physics memory. Test simpler proxies, contacts, touch and raycasts in a copy.", nodes)
	end
	for i, area in areas do
		if i % 512 == 0 then tick(report.visited) end
		if area.parts > 0 then
			local ratio = math.max(area.triangles / caps.triangles, area.bytes / caps.bytes)
			local advice = if area.triangles > caps.triangles then "Review dense meshes."
				elseif area.bytes > caps.bytes then "Review map sizes."
				elseif area.complex > 0 then "Inspect collision hulls."
				else "Check repeated placements and unmeasured assets."
			add("Areas", if ratio > 1 then 1 else 3, if ratio > 1 then ratio else area.parts,
				area.path .. "  ·  " .. area.parts .. " parts",
				("%d known triangles · %d est. bytes · %d collidable candidates. %s Use Selection to rescan.")
					:format(area.triangles, area.bytes, area.complex, advice), {area.node})
		end
	end

	local duplicates, seen = {}, {}
	for id, nodes in sources do
		local asset = index and index[id]
		if asset then
			local tri = asset.triangles * #nodes
			totals.matched += #nodes
			totals.sourceTriangles = addCost(totals.sourceTriangles, tri)
			local hash = asset.content_sha256
			if not seen[hash] then
				seen[hash] = true
				if asset.texture_bytes then
					totals.sourceBytes = addCost(totals.sourceBytes, asset.texture_bytes)
				else
					totals.unknownSources += 1
				end
			end
			collect(duplicates, hash, id)
			local bytes = asset.texture_bytes
			local ratio = math.max(tri / caps.triangles, (bytes or 0) / caps.bytes)
			add("Sources", if ratio > 1 then 1 else 3, ratio,
				("%s  ×%d  ·  %s source triangles"):format(id, #nodes, tri),
				("%s · %s RGBA8 bytes per source (estimate). Review source detail and rebuild. Verify the placed revision.")
					:format(asset.path, bytes or "unknown"), nodes)
		else
			add("Sources", 4, #nodes, id .. "  ×" .. #nodes,
				if index then "No source match. Verify BRCAsset and project root." else "Open project JSON to match this binding.", nodes)
		end
	end
	for hash, ids in duplicates do
		if #ids > 1 then
			local nodes = {}
			ids = observer.sort(ids, function(a, b) return a < b end, "aliases")
			for _, id in ids do
				for _, node in sources[id] do
					table.insert(nodes, node)
					if #nodes % 1024 == 0 then tick(report.visited) end
				end
			end
			add("Sources", 2, #nodes, #ids .. " identical local sources  ·  " .. hash:sub(1, 12),
				"Matching source content hashes. Review aliases before consolidating. Studio bytes unverified. "
					.. table.concat(ids, ", ", 1, math.min(8, #ids)) .. (if #ids > 8 then " …" else ""), nodes)
		end
	end
	for name, nodes in unknown do
		add("Unknown", 4, #nodes, name .. "  ×" .. #nodes, "Check properties and source bindings. Missing evidence is excluded.", nodes)
	end
	for i = 1, #casters, 20 do
		local nodes = table.move(casters, i, math.min(i + 19, #casters), 1, {})
		add("Shadows", 4, #nodes, ("Decorative shadow candidates  ·  %d–%d"):format(i, i + #nodes - 1),
			"Select to preview disabling CastShadow. Compare lighting and render time.", nodes)
	end
	entries = observer.sort(entries, function(a, b)
		if a.rank ~= b.rank then return a.rank < b.rank end
		if a.weight ~= b.weight then return a.weight > b.weight end
		return a.order < b.order
	end, "findings")
	local summary = ("%s · %d parts\n%s · %d unknown\n%s · %d unknown"):format(
		if #report.root <= 40 then report.root else "Scan", report.parts,
		budget(totals.triangles, caps.triangles, "known mesh/CSG tris"), totals.unknownMeshes,
		budget(totals.bytes, caps.bytes, "est. map bytes"), totals.unknownImages)
	if index then
		summary ..= ("\nSource matches %d/%d · separate estimates\n%s · %s · %d unknown"):format(
			totals.matched, #placements, budget(totals.sourceTriangles, caps.triangles, "tris"),
			budget(totals.sourceBytes, caps.bytes, "B"), totals.unknownSources)
	end
	return {entries = entries, summary = summary, totals = totals, raw = report, hosts = hosts,
		handoff = {schema = "brc.studio-handoff.v1", reports = {report}, placements = placements}}
end

-- Capture only explicitly selected, already managed hosts. Keep the CLI handoff
-- unchanged. Its path hints are never used to locate a target for a write.
function Findings.replacement(result, index, picked, world)
	assert(#picked > 0 and #picked <= 1000 and #picked == #result.handoff.placements,
		"Select only bound placement roots")
	local hosts, seen = {}, {}
	for i, node in picked do
		local row = result.handoff.placements[i]
		assert(node == result.hosts[i] and node:IsDescendantOf(world) and node:GetAttribute("BRCAsset") == row.id,
			"Select each placement directly and scan again")
		local source = assert(index[row.id], "Missing project source for " .. row.id)
		local key = node:GetAttribute("BRCPlacement")
		assert(type(key) == "string" and #key <= 64 and key:match("^[%w_%-]+$") and not seen[key],
			"Expected a unique BRCPlacement string on each host")
		seen[key] = true
		local old = node:FindFirstChild("BRCVisual")
		assert(old and old:GetAttribute("BRCSyncNode") == 1 and old:GetAttribute("BRCSyncId") == row.id
			and digest(old:GetAttribute("BRCSyncDigest")), "Expected an existing Sync visual on " .. key)
		hosts[i] = {key = key, id = row.id, content = source.content_sha256,
			from = old:GetAttribute("BRCSyncDigest"), pivot = {node:GetPivot():GetComponents()},
			scale = if node:IsA("Model") then node:GetScale() else node:GetAttribute("BRCScale") or 1}
	end
	return {schema = "brc.replacement-audit.v1", handoff = result.handoff, hosts = hosts}
end

-- Keep each text box well below Studio's string limit. Never split a UTF-8 code point.
function Findings.chunks(json)
	assert(#json <= 2 * 1024 * 1024, "Export over 2 MiB. Scan a smaller area.")
	local chunks, first = {}, 1
	while first <= #json do
		local after = utf8.offset(json, 0, math.min(#json + 1, first + 12000))
		table.insert(chunks, json:sub(first, after - 1))
		first = after
	end
	return chunks
end

return Findings
