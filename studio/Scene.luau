-- Unpublished Studio Edit-mode player. Requiring the module alone has no side effects.
local Assets = game:GetService("AssetService")
local Encoding = game:GetService("EncodingService")
local Http = game:GetService("HttpService")
local Run = game:GetService("RunService")
local active

local function decode(data)
    return Encoding:Base64Decode(buffer.fromstring(data))
end

local function load(key)
    local src = assert(script:FindFirstChild(key), "Unknown scene")
    local chunks = {src.Value}
    for i = 1, #src:GetChildren() do
        chunks[i+1] = src[tostring(i)].Value
    end
    local scene = Http:JSONDecode(table.concat(chunks))
    assert(scene.version == 1, "Unsupported scene")
    return scene
end

local function stop()
    if active and active.connection then
        active.connection:Disconnect()
        active.connection = nil
    end
end

local function clear()
    stop()
    if active then
        active.model:Destroy()
        for _, resource in active.resources do resource:Destroy() end
        active = nil
    end
end

local function own(resource)
    assert(resource, "Editable asset allocation failed")
    table.insert(active.resources, resource)
    return resource
end

local function appearance(scene)
    local maps = {}
    for name, map in scene.maps do
        local size = Vector2.new(map.size, map.size)
        local image = own(Assets:CreateEditableImage({Size=size}))
        image:WritePixelsBuffer(Vector2.zero, size, decode(map.rgba))
        maps[name] = Content.fromObject(image)
    end
    local surface = own(Assets:CreateSurfaceAppearanceAsync(maps))
    surface.AlphaMode = Enum.AlphaMode.Transparency
    return surface
end

local function vector(bytes, offset, scale)
    return Vector3.new(buffer.readi16(bytes,offset), buffer.readi16(bytes,offset+2),
        buffer.readi16(bytes,offset+4))/scale
end

local function pose(track, key)
    if track.firstKey == key then return track.first end
    if track.lastKey == key then return track.last end
    return decode(track.source.poses[key])
end

local function update(track, a, b, weight)
    local keys = track.source.keys
    local ka, kb = keys[a], keys[b]
    if track.firstKey == ka and track.lastKey == kb and (ka == kb or track.weight == weight) then return end
    local left = pose(track,ka)
    local right = ka == kb and left or pose(track,kb)
    track.firstKey,track.lastKey,track.weight = ka,kb,weight
    track.first,track.last = left,right
    for _, piece in track.pieces do
        for _, v in piece.vertices do
            local p = vector(left,v.offset,16383)
            local n = vector(left,v.offset+6,32767)
            if ka ~= kb then
                p = p:Lerp(vector(right,v.offset,16383),weight)
                n = n:Lerp(vector(right,v.offset+6,32767),weight)
            end
            piece.mesh:SetPosition(v.id,p)
            if n.Magnitude > 0 then piece.mesh:SetNormal(v.normal,n.Unit) end
        end
    end
end

local function build(source, level, surface)
    local indices = assert(source.levels[level],"Missing LOD")
    local bytes = decode(source.poses[1])
    local track = {source=source,pieces={},firstKey=1,lastKey=1,first=bytes,last=bytes}
    -- Bound EditableMesh allocations even when simplification preserves many seams.
    for start = 1,#indices,48000 do
        local mesh = own(Assets:CreateEditableMesh())
        local vertices = {}
        local function corner(index)
            if vertices[index] then return vertices[index] end
            local o = index*12
            local normal = vector(bytes,o+6,32767)
            local v = {offset=o,id=mesh:AddVertex(vector(bytes,o,16383)),
                uv=mesh:AddUV(Vector2.new(unpack(source.uv[index+1]))),
                normal=mesh:AddNormal(normal.Magnitude>0 and normal.Unit or Vector3.yAxis)}
            vertices[index] = v
            return v
        end
        for i=start,math.min(start+47999,#indices),3 do
            local a,b,c = corner(indices[i]),corner(indices[i+1]),corner(indices[i+2])
            local face = mesh:AddTriangle(a.id,b.id,c.id)
            mesh:SetFaceUVs(face,{a.uv,b.uv,c.uv})
            mesh:SetFaceNormals(face,{a.normal,b.normal,c.normal})
        end
        local part = Assets:CreateMeshPartAsync(Content.fromObject(mesh))
        part.Name = source.name
        part.Anchored,part.CanCollide,part.DoubleSided = true,false,source.double_sided
        part.Color = Color3.new(1,1,1)
        part.CFrame = CFrame.identity
        surface:Clone().Parent = part
        part.Parent = active.model
        table.insert(track.pieces,{mesh=mesh,vertices=vertices})
    end
    return track
end

local function particles(a,b,t)
    local pool,frames = active.pool,active.scene.particles
    local count = 0
    for _, p in frames[a] do
        count += 1
        local part = pool[count]
        if not part then
            part = Instance.new("Part")
            part.Name = "Particle"
            part.Anchored,part.CanCollide = true,false
            part.Shape = Enum.PartType.Ball
            part.Material = Enum.Material.SmoothPlastic
            part.Color = Color3.new(1,1,1)
            part.Parent = active.model
            pool[count] = part
        end
        local q = active.byId[b][p[1]] or p
        part.Size = Vector3.one * math.max(0.001,2*(p[5]+(q[5]-p[5])*t))
        part.Position = Vector3.new(p[2],p[3],p[4]):Lerp(Vector3.new(q[2],q[3],q[4]),t)
        part.Transparency = 0
    end
    for i=count+1,#pool do pool[i].Transparency = 1 end
end

local function seek(seconds)
    local scene = active.scene
    local times = scene.times
    local frame = math.clamp(times[1]+seconds*scene.fps,times[1],times[#times])
    local a = 1
    while a < #times and times[a+1] <= frame do a += 1 end
    local b = math.min(a+1,#times)
    local weight = a==b and 0 or (frame-times[a])/(times[b]-times[a])
    for _, track in active.tracks do update(track,a,b,weight) end
    particles(a,b,weight)
    active.time = (frame-times[1])/scene.fps
    active.a,active.b,active.weight = a,b,weight
    return frame
end

local function joint(name)
    local scene = active.scene
    local poses = assert(scene.bones[name],"Unknown bone").poses
    local function transform(v)
        local p = (Vector3.new(v[4],v[8],v[12])-Vector3.new(unpack(scene.center)))*scene.scale
        return CFrame.fromMatrix(p,Vector3.new(v[1],v[5],v[9]).Unit,Vector3.new(v[2],v[6],v[10]).Unit)
    end
    return transform(poses[active.a]):Lerp(transform(poses[active.b]),active.weight)
end

local function mount(key,level)
    local scene = load(key)
    assert(scene.parts[1].levels[level],"Invalid level")
    clear()
    active = {scene=scene,resources={},model=Instance.new("Model"),tracks={},pool={},byId={}}
    local surface = appearance(scene)
    for _, src in scene.parts do table.insert(active.tracks,build(src,level,surface)) end
    for i, frame in scene.particles do
        active.byId[i] = {}
        for _,p in frame do active.byId[i][p[1]] = p end
    end
    active.model.Name = "CompiledScene"
    active.model.Parent = workspace
    local camera = workspace.CurrentCamera
    camera.CameraType = Enum.CameraType.Scriptable
    camera.FieldOfViewMode = Enum.FieldOfViewMode.Vertical
    camera.FieldOfView = 36
    camera.CFrame = CFrame.new(0,0,8)
    camera.Focus = CFrame.identity
    seek(0)
    return key
end

return function(command,arg)
    if command=="clear" then clear() return end
    if command=="stop" then stop() return active and active.time end
    if command=="seek" then stop() return seek(arg) end
    if command=="joint" then return joint(arg) end
    if command=="play" then
        stop()
        local times = active.scene.times
        local duration = (times[#times]-times[1])/active.scene.fps
        assert(duration>0,"Select multiple sample times")
        active.connection = Run.Heartbeat:Connect(function(dt)
            seek((active.time+dt*(arg or 1))%duration)
        end)
        return duration
    end
    local ok,result = pcall(mount,command,arg or 1)
    if not ok then clear() error(result) end
    return result
end
