-- Command Bar: replace the final return as described in docs/studio-audit.md.
-- No imports, asset fetches, scene writes or persistent state.
local Audit = {}

local function read(instance, key)
    return instance[key]
end

local function count(value)
    return type(value) == "number" and value >= 0 and value % 1 == 0
end

-- Keep IDs as decimal strings. Don't collapse versioned or private URLs into
-- an unversioned asset and never include unrecognized URIs in the report.
local function assetId(uri)
    local s = string.lower(string.match(uri, "^%s*(.-)%s*$"))
    local id = string.match(s, "^rbxassetid://(%d+)$") or string.match(s, "^(%d+)$")
    if not id then
        local host, path = string.match(s, "^https?://([^/]+)(/.*)$")
        if host == "www.roblox.com" or host == "roblox.com" or host == "assetdelivery.roblox.com" then
            id = string.match(path, "^/asset/?%?id=(%d+)$") or string.match(path, "^/v1/asset/?%?id=(%d+)$")
        end
    end
    return id and string.match(id, "^0*([1-9]%d*)$")
end

local function source(instance, modern, fallback)
    local ok, content = pcall(read, instance, modern)
    if ok and content ~= nil then
        local kind = content.SourceType.Name
        if kind == "None" then return nil end
        if kind == "Object" then return content.Object or false end
        if kind == "Uri" then return assetId(content.Uri) or false end
        return false
    end
    if fallback then
        local found, uri = pcall(read, instance, fallback)
        if found and type(uri) == "string" then
            if uri == "" then return nil end
            return assetId(uri) or false, fallback
        end
    end
    return false
end

local function segment(name)
    local pattern = if utf8.len(name) then "[%%/%[%]#%c]" else "[%%/%[%]#%c\128-\255]"
    return (string.gsub(name, pattern, function(char)
        return string.format("%%%02X", string.byte(char))
    end))
end

local function bucket()
    return { count = 0, paths = {} }
end

local function note(summary, path)
    summary.count += 1
    if #summary.paths < 2 then table.insert(summary.paths, path) end
end

local function inventory()
    return {
        ids = 0, objects = 0, placements = 0, references = 0,
        repeated = 0, omitted = 0, groups = {}, unresolved = bucket(),
    }
end

local function measureObject(group, object)
    if object:IsA("EditableMesh") then
        group.faces = #object:GetFaces()
    elseif object:IsA("EditableImage") then
        local size = object.Size
        group.width, group.height = size.X, size.Y
    end
end

local function record(items, index, instance, owner, path, field, fallback, observer, collisionCandidate)
    local ok, key, legacy = pcall(source, instance, field, fallback)
    if not ok then key = false end
    field = legacy or field
    if key == nil then return end
    if key == false then
        note(items.unresolved, path .. "#" .. field)
        if observer then observer.binding(items, nil, instance) end
        return
    end

    local group = index[key]
    if not group then
        group = { placements = 0, references = 0, paths = {}, seen = {} }
        if type(key) == "string" then
            items.ids += 1
            group.id = key
        else
            items.objects += 1
            group.id = "object:" .. items.objects
            group.object = key
        end
        index[key] = group
        table.insert(items.groups, group)
        if observer then
            assert(#items.groups <= 20000, "Over 20,000 distinct assets of one kind. Scan a smaller area.")
        end
    end
    items.references += 1
    group.references += 1
    if not group.seen[owner] then
        group.seen[owner] = true
        items.placements += 1
        group.placements += 1
        if collisionCandidate then group.collisionCandidates = (group.collisionCandidates or 0) + 1 end
        if group.placements == 2 then items.repeated += 1 end
        if #group.paths < 2 then table.insert(group.paths, path .. "#" .. field) end
        if observer then observer.binding(items, group, instance) end
    end
end

local function finish(items, limit, observer)
    local function earlier(a, b)
        if a.placements ~= b.placements then return a.placements > b.placements end
        if a.references ~= b.references then return a.references > b.references end
        return a.id < b.id
    end
    if observer then
        items.groups = observer.sort(items.groups, earlier, "bindings")
    else
        table.sort(items.groups, earlier)
    end
    items.omitted = math.max(0, #items.groups - limit)
    local measured = 0
    for i, group in ipairs(items.groups) do
        group.seen = nil
        if group.object and (i <= limit or (observer and measured < 512)) then
            -- GetFaces allocates an array. Read each included identity at most once.
            measured += 1
            pcall(measureObject, group, group.object)
        end
        group.object = nil
        if observer then observer.group(items, group) end
        if i > limit then items.groups[i] = nil end
    end
end

local function inspectShape(report, instance, path)
    local review = report.review
    local candidate = false
    local ok, fidelity = pcall(read, instance, "CollisionFidelity")
    if not ok or not fidelity then
        note(review.unknownCollision, path)
    elseif fidelity.Name == "PreciseConvexDecomposition" or fidelity.Name == "Default" then
        local summary = if fidelity.Name == "Default" then review.defaultCollision else review.preciseCollision
        note(summary, path)
        candidate = true
        if instance.CanCollide then report.collidableCandidates += 1 end
    elseif fidelity.Name ~= "Box" and fidelity.Name ~= "Hull" then
        note(review.unknownCollision, path)
    end
    local measured
    if instance:IsA("PartOperation") then
        local operations = report.operations
        operations.placements += 1
        local readable, triangles = pcall(read, instance, "TriangleCount")
        if readable and count(triangles) then
            measured = triangles
            operations.measured += 1
            operations.knownTriangles += triangles
            if not operations.largest or triangles > operations.largest.triangles then
                operations.largest = { triangles = triangles, path = path }
            end
        end
    end
    return candidate, if ok and fidelity then fidelity.Name else "Unknown", measured
end

local function scan(root, limit, observer)
    assert(count(limit) and limit >= 1 and limit <= 100, "limit must be an integer from 1 to 100")
    local report = {
        schema = "brc.studio-audit.v1", root = segment(root.Name), visited = 0, parts = 0,
        mesh = inventory(), texture = inventory(),
        operations = { placements = 0, measured = 0, knownTriangles = 0 },
        review = {
            defaultCollision = bucket(), preciseCollision = bucket(), unknownCollision = bucket(),
            partialTransparency = bucket(), alphaMode = bucket(),
        },
        collidableCandidates = 0, fullyTransparent = 0,
    }
    local meshes, textures = {}, {}
    local stack = { { instance = root, path = report.root } }
    local pathBytes = 0
    while #stack > 0 do
        local node = table.remove(stack)
        local instance, path = node.instance, node.path
        report.visited += 1
        local part = instance:IsA("BasePart")
        local decal = instance:IsA("Decal")
        local surface = instance:IsA("SurfaceAppearance")
        if part then report.parts += 1 end
        if part or decal then
            local transparency = instance.Transparency
            if transparency == 1 then
                report.fullyTransparent += 1
            elseif transparency > 0 and transparency < 1 then
                note(report.review.partialTransparency, path)
            end
        end
        local candidate, mode, triangles
        if instance:IsA("TriangleMeshPart") then
            candidate, mode, triangles = inspectShape(report, instance, path)
        end
        if observer then
            observer.visit(report, instance, path, node.parent, mode, triangles)
        end
        local owner = instance
        -- Reuse the traversal identity as a table key. Some offline runtimes
        -- create a distinct userdata wrapper each time Parent is read.
        local parent = node.parent or instance.Parent
        if not part and parent and parent:IsA("BasePart") then
            owner = parent
        end
        local meshPart = instance:IsA("MeshPart")
        if meshPart or (instance:IsA("FileMesh")
            and (not instance:IsA("SpecialMesh") or instance.MeshType.Name == "FileMesh")) then
            record(report.mesh, meshes, instance, owner, path, "MeshContent", "MeshId", observer, candidate)
            record(report.texture, textures, instance, owner, path, "TextureContent",
                if meshPart then "TextureID" else "TextureId", observer)
        elseif surface or decal then
            if surface and instance.AlphaMode.Name == "Transparency" then
                note(report.review.alphaMode, path)
            end
            record(report.texture, textures, instance, owner, path, "ColorMapContent",
                if surface then "ColorMap" else "Texture", observer)
            for _, map in ipairs({ "NormalMap", "RoughnessMap", "MetalnessMap", "EmissiveMask" }) do
                record(report.texture, textures, instance, owner, path, map .. "Content", map, observer)
            end
        elseif instance:IsA("ParticleEmitter") or instance:IsA("Beam") or instance:IsA("Trail") then
            record(report.texture, textures, instance, owner, path, "TextureContent", "Texture", observer)
        end

        -- Preserve Explorer child enumeration order without recursive descent.
        local children = instance:GetChildren()
        local siblings = {}
        local base = #stack
        if observer then
            assert(report.visited + base + #children <= 100000, "Over 100,000 nodes. Scan a smaller area.")
        end
        for i, child in ipairs(children) do
            local name = child.Name
            siblings[name] = (siblings[name] or 0) + 1
            local suffix = if siblings[name] == 1 then "" else "[" .. siblings[name] .. "]"
            local childPath = path .. "/" .. segment(name) .. suffix
            stack[base + #children + 1 - i] = { instance = child, parent = instance, path = childPath }
            if observer then
                pathBytes += #childPath
                assert(pathBytes <= 16000000, "Paths too large. Scan a smaller area.")
                if i % 64 == 0 then observer.tick(report.visited) end
            end
        end
    end
    finish(report.mesh, limit, observer)
    finish(report.texture, limit, observer)
    return report
end

local function viewport(dataModel)
    local data = dataModel:GetService("SceneAnalysisService"):GetTriangleCompositionAsync()
    local function counters(row)
        local sizes = row.Sizes
        assert(count(sizes.Triangles) and count(sizes.Drawcalls))
        return { triangles = sizes.Triangles, drawCalls = sizes.Drawcalls }
    end
    local result = counters(data)
    result.status = "measured"
    result.passes = {}
    for _, child in ipairs(data.Children) do
        local row = counters(child)
        assert(type(child.Name) == "string")
        row.name = child.Name
        table.insert(result.passes, row)
    end
    table.sort(result.passes, function(a, b) return a.name < b.name end)
    return result
end

-- The plugin keeps instance references outside the serializable v1 report.
function Audit.report(dataModel, root, limit, sampleViewport, observer)
    local report = scan(root, limit or 5, observer)
    if sampleViewport then
        local ok, result = pcall(viewport, dataModel)
        report.viewport = if ok then result else { status = "unavailable" }
    else
        report.viewport = { status = "skipped" }
    end
    return report
end

function Audit.json(dataModel, root, limit, sampleViewport)
    local report = Audit.report(dataModel, root, limit, sampleViewport)
    return dataModel:GetService("HttpService"):JSONEncode(report)
end

return Audit
