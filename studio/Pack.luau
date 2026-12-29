-- Inert until the local caller mounts one complete static pack.
local Assets = game:GetService("AssetService")
local Http = game:GetService("HttpService")
local Encoding = game:GetService("EncodingService")
local Run = game:GetService("RunService")

-- Exact packet bytes distinguish even same-size edits during an asynchronous mount.
local active = {}

local function packet(shared)
    local root = assert(script:FindFirstChildWhichIsA("StringValue"), "Missing pack")
    local first = root.Value
    local count = #root:GetChildren()
    if count == 0 then return first end
    local chunks = {first}
    for i = 1, count do
        chunks[i + 1] = root[tostring(i)].Value
    end

    -- Keep table.concat's conversions and errors for non-string values.
    local size = 0
    for i = 1, count + 1 do
        if type(chunks[i]) ~= "string" then return table.concat(chunks) end
        size += #chunks[i]
    end

    -- Reuse a sole live key only after checking every byte. Match by offset
    -- so the same packet can be split across different StringValues.
    local bytes = shared and next(active)
    if bytes and #bytes == size and not next(active, bytes) then
        local start = 1
        for _, chunk in chunks do
            if string.sub(bytes, start, start + #chunk - 1) ~= chunk then break end
            start += #chunk
        end
        if start == size + 1 then return bytes end
    end

    -- Allocate the exact join size once for cold and private mounts.
    local data = buffer.create(size)
    local offset = 0
    for _, chunk in chunks do
        buffer.writestring(data, offset, chunk)
        offset += #chunk
    end
    return buffer.tostring(data)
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

local function replace(state, previous, instance)
    previous:Destroy()
    if state.closed then
        instance:Destroy()
    else
        instance.Parent = state.model
    end
end

local function display(state, piece, far, position)
    local instance = (far and piece.template.far or piece.template.near):Clone()
    instance.Name = piece.name
    instance.CFrame = piece.pivot
    instance.DoubleSided = piece.doubleSided
    if piece.surface.transparency then instance.Transparency = piece.surface.transparency end
    piece.surface.appearance:Clone().Parent = instance
    local previous = piece.current
    if previous then
        -- Removal and parenting can both fire synchronous updates. Only this
        -- caller owns the swap until both signals have finished.
        piece.pendingPosition = position
        -- A single switch already determines its count. Larger packs only
        -- track the active swap after a listener has requested a projection.
        if #state.switches == 1 or state.projectedPiece then
            state.projectedPiece = piece
            state.projectedFar = far
        end
        local ok, err = pcall(replace, state, previous, instance)
        piece.pendingPosition = nil
        if not ok then
            state.projectedPiece = nil
            piece.far = nil
            state.lastPosition = nil
            instance:Destroy()
            error(err, 0)
        end
    else
        instance.Parent = state.model
    end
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
    -- Only a completed update certifies that the switches are all far or all near.
    -- Build bounds once, off the mount path, and keep small packs on the simple loop.
    local eligible = state.lastPosition and #state.switches >= 8
    if eligible and state.stats.farParts == #state.switches then
        if state.bounds == nil then state.bounds = pivotBounds(state.switches) end
        if state.bounds and position.Magnitude < math.huge then
            local gap = (position - state.bounds.hi):Max(state.bounds.lo - position)
            -- The outer limit leaves hysteresis slack. Tiny gaps can square to zero in float32.
            if math.max(gap.X, gap.Y, gap.Z) > math.max(state.distance, 1e-18) then
                state.lastPosition = position
                return
            end
        end
    elseif eligible and state.stats.farParts == 0 then
        if state.bounds == nil then state.bounds = pivotBounds(state.switches) end
        local bounds = state.bounds
        if bounds and position.Magnitude < math.huge then
            -- The larger signed offset on each axis gives the farthest corner.
            -- Use the scan's Vector3 magnitude so float32 overflow also falls through.
            local corner = (bounds.hi - position):Max(position - bounds.lo)
            if corner.Magnitude < state.distance then
                state.lastPosition = position
                return
            end
        end
    end
    -- Reuse a projection only inside a live swap for this camera. Even a
    -- failed Clone leaves the previous piece with no pending position.
    if not state.lastPosition and state.projectedPiece then
        local pending = state.projectedPiece
        if pending.pendingPosition == position then
            pending.far = state.projectedFar
            state.scan += 1
            return state.projected or (if pending.far then 1 else 0)
        end
        state.projectedPiece = nil
    end
    local radius = state.distance
    local mixed = state.stats.farParts > 0 and state.stats.farParts < #state.switches
    local reuse, mark, anchor
    if eligible and mixed and #state.switches >= 64 then
        -- Only build a mask on short steps through mixed detail. Keep squared
        -- distances around the cutoffs in the normal float32 range.
        if state.anchor and (position - state.anchor).Magnitude <= radius * 0.2 then
            reuse, anchor = state.stable, state.anchor
        elseif radius >= 1e-18 and radius <= 1e18
            and (position - state.lastPosition).Magnitude <= radius * 0.1 then
            mark, anchor = state.stable or table.create(#state.switches), position
        end
    end
    -- A failed swap can leave only some pieces updated. Retry even at the old position.
    state.lastPosition = nil
    state.anchor = nil
    local scan = (state.scan or 0) + 1
    state.scan = scan
    local pendingCount, transition = 0, nil
    local countOnly = false
    local distant = 0
    for i, piece in state.switches do
        local active = piece.pendingPosition
        if active then
            if active == position then countOnly = true end
            pendingCount += 1
            mark = nil -- A nested scan cannot certify a pending swap.
        elseif reuse and reuse[i] then
            if piece.far then distant += 1 end
            continue
        end
        -- Retain the current detail across a ten percent hysteresis band.
        local limit = radius * (piece.far and 0.9 or 1)
        local pivot = piece.position
        if not pivot then
            pivot = piece.pivot.Position
            -- A late camera can also benefit from caching static positions
            -- when mixed detail keeps us off the bounds path.
            if mixed and not state.bounds then
                piece.position = pivot
            end
        end
        local gap = (pivot - position).Magnitude
        local far = gap > limit
        -- Within 0.2 radii of the anchor these stay below 1 or above 0.9,
        -- with 0.05 left over for rounding. Recheck the entire band exactly.
        if mark then mark[i] = gap < radius * 0.75 or gap > radius * 1.15 end
        if piece.far ~= far then
            if active then
                -- Nested scans still report their own detail for a pending swap.
                transition = piece
                piece.far = far
            elseif not countOnly then
                display(state, piece, far, position)
                -- Even a projected callback advances the scan. Visit every
                -- remaining piece in order if another update intervened.
                if state.scan ~= scan then reuse, mark = nil, nil end
            end
            -- A synchronous callback may have cached a position before this swap finished.
            state.lastPosition = nil
        end
        if far then distant += 1 end
    end
    -- A projected count cannot certify the visible parts or the camera cache.
    if countOnly then
        -- With one pending swap and no intervening scans the owner will
        -- apply exactly this suffix. Another camera cancels reuse on entry.
        if transition and pendingCount == 1 and state.scan == scan and #state.switches > 1 then
            state.projectedPiece = transition
            state.projectedFar = transition.far
            state.projected = distant
        end
        return distant
    end
    state.projectedPiece = nil
    if state.scan == scan then
        state.lastPosition = position
        if mark or reuse then state.anchor, state.stable = anchor, mark or reuse end
    else
        -- A nested update could have changed earlier pieces. Neither position is current.
        distant = 0
        for _, piece in state.switches do
            if piece.far then distant += 1 end
        end
    end
    state.stats.farParts = distant
end

local function decodeSource(bytes)
    local source = Http:JSONDecode(bytes)
    assert(source.kind == "pack" and source.version == 1, "Unsupported pack")
    return source
end

local function prepare(state, source)
    local images, templates, surfaces = {}, {}, {}
    -- Color maps are pooled across assets. Transfer a fractional singleton's
    -- alpha once per image and apply it to each placement at either LOD.
    local colors, transparency = {}, {}
    for _, asset in source.assets do
        if asset.maps.ColorMap then colors[asset.maps.ColorMap] = true end
    end
    for i, map in source.maps do
        local size = Vector2.new(map.size, map.size)
        local image = own(state, Assets:CreateEditableImage({Size = size}), "EditableImage")
        local rgba = decode(map.rgba)
        if colors[i] and map.size == 1 then
            local alpha = buffer.readu8(rgba, 3)
            if alpha > 0 and alpha < 255 then
                transparency[i] = 1 - alpha / 255
                buffer.writeu8(rgba, 3, 255)
            end
        end
        image:WritePixelsBuffer(Vector2.zero, size, rgba)
        images[i] = Content.fromObject(image)
    end
    for i, src in source.assets do
        local maps = {}
        for name, id in src.maps do maps[name] = images[id] end
        local surface = own(state, Assets:CreateSurfaceAppearanceAsync(maps), "SurfaceAppearance")
        surface.AlphaMode = Enum.AlphaMode.Transparency
        surfaces[i] = {appearance = surface, transparency = transparency[src.maps.ColorMap]}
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
    -- Drop the decoded mesh and image payloads after constructing the templates.
    return {assets = source.assets, groups = source.groups, distance = source.lod_distance,
        templates = templates, surfaces = surfaces, meshCount = meshCount, imageCount = #images}
end

local function dispose(resources)
    for i = #resources, 1, -1 do resources[i]:Destroy() end
    table.clear(resources)
end

local function acquire(state, bytes)
    local entry = active[bytes]
    if not entry then
        local prepared = prepare(state, decodeSource(bytes))
        -- Either async constructor may have yielded to another successful mount.
        entry = active[bytes]
        if not entry then return prepared end
    end
    entry.refs += 1
    state.shared = entry
    dispose(state.resources)
    return entry
end

local function release(state)
    local entry = state.shared
    if not entry then
        dispose(state.resources)
        return
    end
    state.shared = nil
    entry.refs -= 1
    if entry.refs == 0 then
        active[entry.bytes] = nil
        dispose(entry.resources)
    end
end

local function build(state, options)
    local bytes = if options.shareStatic == true then packet(true) else nil
    local source = if bytes then acquire(state, bytes) else prepare(state, decodeSource(packet()))
    local templates, surfaces = source.templates, source.surfaces
    local count, parts, proxies = 0, 0, 0
    state.distance = source.distance
    local origin = options.pivot or CFrame.identity
    local distant = 0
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
                local far = false
                if piece.template.far then
                    if #state.switches == 0 then
                        -- Sample once after the yielding template constructors have finished.
                        local camera = workspace.CurrentCamera
                        if camera then state.lastPosition = camera.CFrame.Position end
                    end
                    table.insert(state.switches, piece)
                    if state.lastPosition then
                        piece.position = pivot.Position
                        far = (piece.position - state.lastPosition).Magnitude > state.distance
                        if far then distant += 1 end
                    end
                end
                display(state, piece, far)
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
        editableMeshes = source.meshCount, editableImages = source.imageCount, farParts = 0}
    if #state.switches > 0 then
        state.stats.farParts = distant
        local function refresh()
            local camera = workspace.CurrentCamera
            if camera then update(state, camera.CFrame.Position) end
        end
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
    -- Placement and parenting can fail or re-enter this module. Only publish
    -- a successful, still-live mount. A late duplicate stays privately owned.
    if bytes and not state.closed and not state.shared and not active[bytes] then
        source.bytes, source.refs, source.resources = bytes, 1, state.resources
        state.resources = nil
        state.shared = source
        active[bytes] = source
    end
end

return function(command, options)
    assert(command == "new", "Use new to create a scene pack")
    local live = {model = Instance.new("Model"), resources = {}, switches = {}}
    live.model.Name = "CompiledPack"
    local function clear(external)
        local state = live
        if not state then return end
        -- Detach before cleanup can re-enter or throw. Queued ticks still see closed.
        live = nil
        state.closed = true
        if state.ticker then state.ticker:Disconnect() end
        state.cleanup:Disconnect()
        if not external then state.model:Destroy() end
        release(state)
        table.clear(state.switches)
    end
    live.cleanup = live.model.Destroying:Connect(function() clear(true) end)
    local ok, err = pcall(build, live, options or {})
    if not ok then clear(false) error(err) end
    return function(action, value)
        if action == "clear" then clear(false) return end
        -- A display callback can clear the handle during this update.
        local state = assert(live, "Pack already cleared")
        if action == "stats" then return table.clone(state.stats) end
        if action == "model" then return state.model end
        if action == "update" then
            assert(typeof(value) == "Vector3", "Provide a camera position")
            return update(state, value) or state.stats.farParts
        end
        error("Unknown pack command")
    end
end
