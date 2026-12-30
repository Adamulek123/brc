-- Reader for one verified BRC static hierarchy export, not arbitrary glTF.
local Hierarchy = {maxBytes = 16 * 1024 * 1024}

local function index(list, id)
	assert(type(id) == "number" and id >= 0 and id % 1 == 0 and list[id + 1], "Invalid GLB index")
	return list[id + 1]
end

local function name(value)
	assert(type(value) == "string" and #value <= 80 and value:match("^[%w_%-]+$"), "Expected simple, named nodes and meshes")
	return value
end

local function vector(v)
	assert(#v == 3, "Expected a triple")
	for i = 1, 3 do
		assert(type(v[i]) == "number" and math.abs(v[i]) <= 10000, "Invalid coordinate")
	end
	return Vector3.new(v[1], v[2], v[3])
end

local function readMeshes(doc, data, start)
	local result, vertices, triangles = {}, 0, 0
	-- BRC omits the UV pair when a constant material needs no images.
	local stride = if doc.images then 32 else 24
	for i, mesh in doc.meshes do
		assert(#mesh.primitives == 1, "Expected one primitive per mesh")
		local prim = mesh.primitives[1]
		assert((prim.mode or 4) == 4 and not prim.targets and not prim.extensions, "Expected static triangles")
		local pos = index(doc.accessors, prim.attributes.POSITION)
		local view = index(doc.bufferViews, pos.bufferView)
		local idx = index(doc.accessors, prim.indices)
		local faces = index(doc.bufferViews, idx.bufferView)
		assert(pos.type == "VEC3" and pos.componentType == 5126 and pos.byteOffset == 0
			and not pos.sparse and not pos.normalized and view.byteStride == stride
			and pos.count >= 3 and pos.count % 1 == 0 and view.byteLength == stride * pos.count, "Unexpected position layout")
		local width = if idx.componentType == 5123 then 2 else 4
		assert(idx.type == "SCALAR" and (width == 2 or idx.componentType == 5125)
			and not idx.sparse and not idx.normalized and not faces.byteStride and (idx.byteOffset or 0) == 0
			and idx.count >= 3 and idx.count % 3 == 0 and faces.byteLength == width * idx.count, "Unexpected index layout")
		vertices += pos.count
		triangles += idx.count / 3
		assert(vertices <= 1000000 and triangles <= 1000000, "Too much geometry")
		for _, region in {view, faces} do
			assert(region.buffer == 0 and region.byteOffset >= 0 and region.byteOffset % 4 == 0
				and region.byteOffset + region.byteLength <= doc.buffers[1].byteLength, "Invalid geometry range")
		end
		-- Use referenced BIN vertices. A stale accessor box must not drive a repair.
		local lo, hi
		local readIndex = if width == 2 then buffer.readu16 else buffer.readu32
		local seen = {}
		for j = 0, idx.count - 1 do
			local v = readIndex(data, start + faces.byteOffset + width * j)
			assert(v < pos.count, "Invalid vertex index")
			if seen[v] then continue end
			seen[v] = true
			local p = start + view.byteOffset + v * stride
			local point = Vector3.new(buffer.readf32(data, p), buffer.readf32(data, p + 4), buffer.readf32(data, p + 8))
			assert(point.Magnitude <= 10000, "Invalid vertex")
			lo = if lo then lo:Min(point) else point
			hi = if hi then hi:Max(point) else point
		end
		assert(vector(pos.min) == lo and vector(pos.max) == hi, "GLB bounds mismatch")
		local size = hi - lo
		assert(math.min(size.X, size.Y, size.Z) >= 0.01, "Thin or empty mesh")
		result[i] = {name = name(mesh.name), center = (hi + lo) / 2, size = size}
	end
	return result
end

-- Choose the longest offset, then the one farthest from its line. Keep
-- cross and dot products in scalar doubles: normalizing nearly parallel
-- Vector3 residuals can manufacture a third axis in a flat scene.
local function spansThreeAxes(origins)
	local tolerance = 0.005
	local a = Vector3.zero
	for _, v in origins do
		if v.Magnitude > a.Magnitude then a = v end
	end
	if a.Magnitude <= tolerance then return false end
	local nx, ny, nz, areaSquared = 0, 0, 0, 0
	for _, v in origins do
		local x = a.Y * v.Z - a.Z * v.Y
		local y = a.Z * v.X - a.X * v.Z
		local z = a.X * v.Y - a.Y * v.X
		local squared = x * x + y * y + z * z
		if squared > areaSquared then nx, ny, nz, areaSquared = x, y, z, squared end
	end
	local area = math.sqrt(areaSquared)
	if area <= tolerance * a.Magnitude then return false end
	for _, v in origins do
		if math.abs(nx * v.X + ny * v.Y + nz * v.Z) > tolerance * area then return true end
	end
	return false
end

function Hierarchy.read(bytes, json)
	assert(#bytes <= Hierarchy.maxBytes and #bytes >= 28, "Expected a GLB up to 16 MiB")
	local data = buffer.fromstring(bytes)
	local function word(offset) return buffer.readu32(data, offset) end
	assert(bytes:sub(1, 4) == "glTF" and word(4) == 2 and word(8) == #bytes and bytes:sub(17, 20) == "JSON",
		"Invalid GLB header")
	local length = word(12)
	local start = 28 + length
	assert(length <= 8 * 1024 * 1024 and length % 4 == 0 and start <= #bytes
		and bytes:sub(start - 3, start) == "BIN\0" and word(start - 8) == #bytes - start, "Invalid GLB chunks")
	local doc = json:JSONDecode(bytes:sub(21, 20 + length))
	assert(doc.asset.generator == "BRC static hierarchy 1" and doc.asset.version == "2.0"
		and #doc.scenes == 1 and doc.scene == 0 and #doc.scenes[1].nodes == 1
		and not doc.extensionsUsed and not doc.extensionsRequired and not doc.animations and not doc.skins
		and #doc.buffers == 1 and not doc.buffers[1].uri and doc.buffers[1].byteLength == #bytes - start
		and #doc.nodes <= 4096 and #doc.meshes <= 256, "Expected a single-root BRC static hierarchy")
	assert(doc.images == nil or (type(doc.images) == "table" and #doc.images > 0), "Expected embedded textures")
	for _, image in doc.images or {} do
		assert(not image.uri and image.bufferView ~= nil, "Expected embedded textures")
	end
	local meshes = readMeshes(doc, data, start)
	local seen, used, origins = {}, {}, {}
	local function visit(id, parent, depth)
		local node = index(doc.nodes, id)
		assert(depth <= 64 and not seen[id], "Invalid hierarchy depth or repeated node")
		seen[id] = true
		assert(not node.matrix and not node.rotation and not node.scale and not node.extensions and not node.skin
			and not node.weights and not node.camera, "Only translation nodes are supported")
		local origin = parent + vector(node.translation or {0, 0, 0})
		assert(origin.Magnitude <= 10000, "Node out of range")
		local row = {name = name(node.name), origin = origin, children = {}}
		if node.mesh ~= nil then
			row.mesh = index(meshes, node.mesh)
			used[node.mesh] = true
			table.insert(origins, origin + row.mesh.center)
			assert(#origins <= 256, "Too many mesh instances")
		end
		local names = {}
		for _, child in node.children or {} do
			local branch = visit(child, origin, depth + 1)
			assert(not names[branch.name], "Ambiguous sibling name " .. branch.name)
			names[branch.name] = true
			table.insert(row.children, branch)
		end
		assert(row.mesh or #row.children > 0, "Empty marker lacks imported geometry: " .. row.name)
		return row
	end
	local root = visit(doc.scenes[1].nodes[1], Vector3.zero, 1)
	for i in doc.nodes do assert(seen[i - 1], "Unreachable node") end
	for i in meshes do assert(used[i - 1], "Unused mesh") end
	assert(spansThreeAxes(origins), "Ambiguous importer axes")
	return root
end

return Hierarchy
