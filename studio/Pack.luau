-- Inert until the local caller mounts one complete static pack.
local Assets = game:GetService("AssetService")
local Http = game:GetService("HttpService")
local Encoding = game:GetService("EncodingService")
local Run = game:GetService("RunService")

local function packet()
    local root = assert(script:FindFirstChildWhichIsA("StringValue"), "Missing pack")
    local chunks = {root.Value}
    for i = 1, #root:GetChildren() do
        chunks[i + 1] = root[tostring(i)].Value
    end
    local source = Http:JSONDecode(table.concat(chunks))
    assert(source.kind == "pack" and source.version == 1, "Unsupported pack")
    return source
end

local function decode(str)
    return Encoding:Base64Decode(buffer.fromstring(str))
end

local function own(state, object, label)
    assert(object, label .. " allocation failed")
    table.insert(state.resources, object)
    return object
end

local function template(state, src, data, indices)
    local mesh = own(state, Assets:CreateEditableMesh(), "EditableMesh")
    local vertices = {}
    local function vector(offset, scale)
        return Vector3.new(buffer.readi16(data, offset), buffer.readi16(data, offset + 2),
            buffer.readi16(data, offset + 4)) / scale
    end
    local function vertex(i)
        if vertices[i] then return vertices[i] end
        local n = vector(i * 12 + 6, 32767)
        local v = {
            id = mesh:AddVertex(vector(i * 12, 16383)),
            uv = mesh:AddUV(Vector2.new(table.unpack(src.uv[i + 1]))),
            normal = mesh:AddNormal(n.Magnitude > 0 and n.Unit or Vector3.yAxis),
        }
        vertices[i] = v
        return v
    end
    for i = 1, #indices, 3 do
        local a, b, c = vertex(indices[i]), vertex(indices[i + 1]), vertex(indices[i + 2])
        local face = mesh:AddTriangle(a.id, b.id, c.id)
        mesh:SetFaceUVs(face, {a.uv, b.uv, c.uv})
        mesh:SetFaceNormals(face, {a.normal, b.normal, c.normal})
    end
    local part = own(state, Assets:CreateMeshPartAsync(Content.fromObject(mesh),
        {CollisionFidelity = Enum.CollisionFidelity.Box}), "MeshPart")
    part.Anchored, part.CanCollide, part.CanTouch, part.CanQuery = true, false, false, false
    part.Color = Color3.new(1, 1, 1)
    return part
end

local function display(model, piece, far)
    local instance = (far and piece.template.far or piece.template.near):Clone()
    instance.Name = piece.name
    instance.CFrame = piece.pivot
    instance.DoubleSided = piece.doubleSided
    piece.surface:Clone().Parent = instance
    if piece.current then piece.current:Destroy() end
    instance.Parent = model
    piece.current = instance
    piece.far = far
end

local function pivotBounds(switches)
    local lo, hi
    for _, piece in switches do
        local p = piece.pivot.Position
        if not (p.Magnitude < math.huge) then return false end
        lo = if lo then lo:Min(p) else p
        hi = if hi then hi:Max(p) else p
    end
    return {lo = lo, hi = hi}
end

local function update(state, position)
    if position == state.lastPosition then return end
    -- Only a completed update certifies that every switch is already far.
    -- Build bounds once, off the mount path, and keep small packs on the simple loop.
    if state.lastPosition and #state.switches >= 8 and state.stats.farParts == #state.switches then
        if state.bounds == nil then state.bounds = pivotBounds(state.switches) end
        if state.bounds and position.Magnitude < math.huge then
            local gap = (position - state.bounds.hi):Max(state.bounds.lo - position)
            -- The outer limit leaves hysteresis slack. Tiny gaps can square to zero in float32.
            if math.max(gap.X, gap.Y, gap.Z) > math.max(state.distance, 1e-18) then
                state.lastPosition = position
                return
            end
        end
    end
    -- A failed swap can leave only some pieces updated. Retry even at the old position.
    state.lastPosition = nil
    local scan = (state.scan or 0) + 1
    state.scan = scan
    local distant = 0
    for _, piece in state.switches do
        -- Retain the current detail across a ten percent hysteresis band.
        local limit = state.distance * (piece.far and 0.9 or 1)
        local far = (piece.pivot.Position - position).Magnitude > limit
        if piece.far ~= far then
            display(state.model, piece, far)
            -- A synchronous callback may have cached a position before this swap finished.
            state.lastPosition = nil
        end
        if far then distant += 1 end
    end
    if state.scan == scan then
        state.lastPosition = position
    else
        -- A nested update could have changed earlier pieces. Neither position is current.
        distant = 0
        for _, piece in state.switches do
            if piece.far then distant += 1 end
        end
    end
    state.stats.farParts = distant
end

local function build(state, options)
    local source = packet()
    local images, templates, surfaces = {}, {}, {}
    local count, parts, proxies = 0, 0, 0
    state.distance = source.lod_distance
    for i, map in source.maps do
        local size = Vector2.new(map.size, map.size)
        local image = own(state, Assets:CreateEditableImage({Size = size}), "EditableImage")
        image:WritePixelsBuffer(Vector2.zero, size, decode(map.rgba))
        images[i] = Content.fromObject(image)
    end
    for i, src in source.assets do
        local maps = {}
        for name, id in src.maps do maps[name] = images[id] end
        local surface = own(state, Assets:CreateSurfaceAppearanceAsync(maps), "SurfaceAppearance")
        surface.AlphaMode = Enum.AlphaMode.Transparency
        surfaces[i] = surface
    end
    local meshCount = 0
    for i, mesh in source.meshes do
        local data = decode(mesh.pose)
        local pair = {near = template(state, mesh, data, mesh.indices)}
        meshCount += 1
        if mesh.far then
            pair.far = template(state, mesh, data, mesh.far)
            meshCount += 1
        end
        templates[i] = pair
    end
    local origin = options.pivot or CFrame.identity
    for _, group in source.groups do
        local asset = source.assets[group.asset]
        for _, xyz in group.placements do
            count += 1
            local pivot = origin * CFrame.new(xyz[1], xyz[2], xyz[3]) *
                CFrame.Angles(0, math.rad(xyz[4]), 0)
            for i, part in asset.parts do
                local piece = {
                    template = templates[part.mesh], surface = surfaces[group.asset],
                    pivot = pivot, doubleSided = part.double_sided,
                    name = "Prop" .. count .. "_" .. i,
                }
                display(state.model, piece, false)
                if piece.template.far then table.insert(state.switches, piece) end
                parts += 1
            end
            if asset.bounds then
                local lo, hi = Vector3.new(table.unpack(asset.bounds[1])), Vector3.new(table.unpack(asset.bounds[2]))
                local box = Instance.new("Part")
                box.Name, box.Transparency, box.Anchored = "Collider" .. count, 1, true
                box.CanCollide, box.CanQuery, box.CanTouch = true, true, false
                local size = hi - lo
                box.Size = Vector3.new(math.max(size.X, 0.05), math.max(size.Y, 0.05), math.max(size.Z, 0.05))
                box.CFrame = pivot * CFrame.new((lo + hi) / 2)
                box.Parent = state.model
                proxies += 1
            end
        end
    end
    state.stats = {placements = count, meshParts = parts, proxies = proxies,
        editableMeshes = meshCount, editableImages = #images, farParts = 0}
    if #state.switches > 0 then
        local function refresh()
            local camera = workspace.CurrentCamera
            if camera then update(state, camera.CFrame.Position) end
        end
        refresh()
        if options.autoLOD ~= false then
            local elapsed = 0
            state.ticker = Run.Heartbeat:Connect(function(dt)
                elapsed += dt
                if elapsed >= 0.2 and not state.closed then
                    elapsed = 0
                    refresh()
                end
            end)
        end
    end
    state.model.Parent = options.parent or workspace
end

return function(command, options)
    assert(command == "new", "Use new to create a scene pack")
    local state = {model = Instance.new("Model"), resources = {}, switches = {}}
    state.model.Name = "CompiledPack"
    local function clear(external)
        if state.closed then return end
        state.closed = true
        if state.ticker then state.ticker:Disconnect() end
        state.cleanup:Disconnect()
        if not external then state.model:Destroy() end
        for i = #state.resources, 1, -1 do state.resources[i]:Destroy() end
        table.clear(state.resources)
        table.clear(state.switches)
    end
    state.cleanup = state.model.Destroying:Connect(function() clear(true) end)
    local ok, err = pcall(build, state, options or {})
    if not ok then clear(false) error(err) end
    return function(action, value)
        if action == "clear" then clear(false) return end
        assert(not state.closed, "Pack already cleared")
        if action == "stats" then return table.clone(state.stats) end
        if action == "model" then return state.model end
        if action == "update" then
            assert(typeof(value) == "Vector3", "Provide a camera position")
            update(state, value)
            return state.stats.farParts
        end
        error("Unknown pack command")
    end
end
