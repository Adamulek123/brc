-- Requiring either package has no side effects.
local Assets = game:GetService("AssetService")
local Encoding = game:GetService("EncodingService")
local Http = game:GetService("HttpService")
local Run = game:GetService("RunService")

local function decode(data)
    return Encoding:Base64Decode(buffer.fromstring(data))
end

local function staticPart(source)
    return #source.poses==1 and not source.skin and not source.cloth and not source.mesh_collider
end

local function staticScene(scene)
    if next(scene.bones or {}) or next(scene.obstacles or {}) or next(scene.colliders or {}) then return false end
    for _,frame in scene.particles do
        if #frame>0 then return false end
    end
    for _,source in scene.parts do
        if not staticPart(source) or #source.keys~=#scene.times then return false end
        for _,key in source.keys do
            if key~=1 then return false end
        end
    end
    return true
end

-- Instances share the immutable packet while at least one handle is alive.
local decoded=setmetatable({}, {__mode="v"})
local function load(key)
    if decoded[key] then return decoded[key] end
    local src = assert(script:FindFirstChild(key), "Unknown scene")
    local chunks = {src.Value}
    for i = 1, #src:GetChildren() do
        chunks[i+1] = src[tostring(i)].Value
    end
    local scene = Http:JSONDecode(table.concat(chunks))
    assert(scene.version == 1, "Unsupported scene")
    decoded[key]=scene
    return scene
end

local function player()
    local active
    local function stop()
        if active and active.connection then
            active.connection:Disconnect()
            active.connection = nil
        end
    end

    local function clear(external)
        stop()
        if active then
            if active.lightConnection then active.lightConnection:Disconnect() end
            if active.cleanup then active.cleanup:Disconnect() end
            if not external then active.model:Destroy() end
            if active.shared then
                local shared=active.shared
                shared.count-=1
                if shared.count==0 then
                    if active.scene[active.slot]==shared then active.scene[active.slot]=nil end
                    for _,resource in shared.resources do resource:Destroy() end
                end
            end
            for _, resource in active.resources do resource:Destroy() end
            active = nil
        end
    end

    local function own(resource,kind)
        assert(resource, (kind or "Editable asset").." allocation failed")
        table.insert(active.resources, resource)
        return resource
    end

    -- Release temporary editable storage as soon as the immutable content
    -- exists. A failed conversion is still owned by clear().
    local function freeze(resource)
        local status,content=Assets:CreateDataModelContentAsync(Content.fromObject(resource))
        assert(status==Enum.CreateContentResult.Success,"Static content conversion failed: "..tostring(status))
        table.remove(active.resources,assert(table.find(active.resources,resource)))
        resource:Destroy()
        return content
    end

    -- Reconstruct the fitted lobes on a single editable color atlas.
    -- A stationary orbit costs one camera transform, no new pixel transfers.
    local function illuminate(fit,image,size,base)
        local origin=Vector3.new(table.unpack(fit.origin))
        local x,y=Vector3.new(table.unpack(fit.x)),Vector3.new(table.unpack(fit.y))
        local kernels,lobes=decode(fit.kernels),decode(fit.lobes)
        local pixels=buffer.create(buffer.len(base))
        local last
        local function refresh()
            local camera=workspace.CurrentCamera
            if not camera then return end
            local d=active.pivot:PointToObjectSpace(camera.CFrame.Position)-origin
            local phase=math.round(math.atan2(d:Dot(y),d:Dot(x))*128/math.pi)%256
            if phase==last then return end
            last=phase
            buffer.copy(pixels,0,base)
            for i=0,buffer.len(lobes)-9,9 do
                local offset=(buffer.readu8(lobes,i+4)-phase)%256
                local k=buffer.readu8(kernels,buffer.readu8(lobes,i+5)*256+offset)
                if k>0 then
                    local index=buffer.readu32(lobes,i)
                    for j=0,2 do
                        local gain=buffer.readu8(lobes,i+6+j)
                        local v=buffer.readu8(pixels,index+j)+math.round(k*gain/255)
                        buffer.writeu8(pixels,index+j,math.min(255,v))
                    end
                end
            end
            image:WritePixelsBuffer(Vector2.zero,size,pixels)
        end
        refresh()
        active.lightConnection=Run.Heartbeat:Connect(refresh)
    end

    local function acquire(shared)
        active.shared=shared
        shared.count+=1
        return shared.surface
    end

    local function appearance(scene,opts)
        -- Native lights already share static parts of mixed scenes. For other
        -- packets require explicit read-only use, even on a cache hit.
        local share=not scene.lighting and (scene.rig or (opts.shareStatic==true and not opts.live))
        if share and scene[active.slot] then return acquire(scene[active.slot]) end
        local maps = {}
        for name, map in scene.maps do
            local size = Vector2.new(map.size, map.size)
            local image = own(Assets:CreateEditableImage({Size=size}),name)
            local rgba=decode(map.rgba)
            if scene.lighting and name=="ColorMap" then
                illuminate(scene.lighting,image,size,rgba)
            else
                image:WritePixelsBuffer(Vector2.zero,size,rgba)
            end
            -- CreateSurfaceAppearanceAsync requires editable image content.
            maps[name] = Content.fromObject(image)
        end
        local surface = own(Assets:CreateSurfaceAppearanceAsync(maps))
        surface.AlphaMode = Enum.AlphaMode.Transparency
        if share and (scene.rig or staticScene(scene)) then
            -- Another mount may have published while surface creation yielded.
            -- In that case discard only our private maps and surface.
            if scene[active.slot] then
                local existing=acquire(scene[active.slot])
                for _,resource in active.resources do resource:Destroy() end
                active.resources={}
                return existing
            end
            active.shared={count=1,surface=surface,resources=active.resources,templates={}}
            active.resources={}
            scene[active.slot]=active.shared
        end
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
        if track.collider then
            local s=track.collider
            local pose=active.pivot*s.frame*s.keys[1].frame:Inverse()
            for _,piece in track.pieces do piece.part.CFrame=pose end
            return
        end
        if track.pins and #track.pins==0 then return end
        if track.native then
            for _, piece in track.pieces do animate(piece.rig,a,b,weight) end
            return
        end
        local keys = track.source.keys
        local ka, kb = keys[a], keys[b]
        if track.firstKey == ka and track.lastKey == kb and (ka == kb or track.weight == weight) then return end
        local left = pose(track,ka)
        local right = ka == kb and left or pose(track,kb)
        track.firstKey,track.lastKey,track.weight = ka,kb,weight
        track.first,track.last = left,right
        if track.pins then
            -- The evaluated pin positions include skeletal deformation. Only
            -- anchors follow the clip. Free vertices remain in the solver.
            for _,pin in track.pins do
                local x=vector(left,pin.offset,16383)
                if ka~=kb then x=x:Lerp(vector(right,pin.offset,16383),weight) end
                pin.point.target=x
            end
            return
        end
        if track.surface then track.surface.dirty,track.surface.moved=true,true end
        for _, piece in track.pieces do
            for _, v in piece.vertices do
                local p = vector(left,v.offset,16383)
                local n = vector(left,v.offset+6,32767)
                if ka ~= kb then
                    p = p:Lerp(vector(right,v.offset,16383),weight)
                    n = n:Lerp(vector(right,v.offset+6,32767),weight)
                end
                if track.surface then v.x=p end
                piece.mesh:SetPosition(v.id,p)
                if n.Magnitude > 0 then piece.mesh:SetNormal(v.normal,n.Unit) end
            end
        end
    end

    local function build(source, level, surface, pending)
        local indices = assert(source.levels[level],"Missing LOD")
        -- Clone static parts that reference the same mesh content. Keep
        -- their template alive until the last instance releases the scene.
        local static=staticPart(source)
        if active.shared and static then
            local cached=active.shared.templates[level]
            if cached then
                local pieces={}
                for _,template in cached[source] do
                    local part=template:Clone()
                    part.CFrame=active.pivot
                    part.Parent=active.model
                    table.insert(pieces,{part=part})
                end
                return {source=source,pieces=pieces,firstKey=1,lastKey=1}
            end
        end
        local skin = not active.sampled and source.skin
        local bind = skin and decode(skin.bind)
        local bytes = not skin and decode(source.poses[1])
        local track = {source=source,pieces={},native=skin~=nil and skin~=false,firstKey=1,lastKey=1,first=bytes,last=bytes}
        -- Bound EditableMesh allocations even when simplification preserves many seams.
        for start = 1,#indices,48000 do
            local mesh = own(Assets:CreateEditableMesh(),"EditableMesh "..source.name)
            local rig = skin and skeleton(active.scene,skin,mesh)
            local vertices = {}
            local function corner(index)
                if vertices[index] then return vertices[index] end
                local o = index*12
                local j=index*30
                local normal = bind and vector(bind,j+12,32767) or vector(bytes,o+6,32767)
                local pos = bind and Vector3.new(buffer.readf32(bind,j),buffer.readf32(bind,j+4),buffer.readf32(bind,j+8)) or vector(bytes,o,16383)
                local v = {offset=o,id=mesh:AddVertex(pos),
                    uv=mesh:AddUV(Vector2.new(unpack(source.uv[index+1]))),
                    normal=mesh:AddNormal(normal.Magnitude>0 and normal.Unit or Vector3.yAxis)}
                vertices[index] = v
                if rig then influence(rig,mesh,v.id,bind,j+18) end
                return v
            end
            for i=start,math.min(start+47999,#indices),3 do
                local a,b,c = corner(indices[i]),corner(indices[i+1]),corner(indices[i+2])
                local face = mesh:AddTriangle(a.id,b.id,c.id)
                mesh:SetFaceUVs(face,{a.uv,b.uv,c.uv})
                mesh:SetFaceNormals(face,{a.normal,b.normal,c.normal})
            end
            -- Display meshes never participate in physics, touch or queries.
            -- Cloth contacts use their own geometry in the simulation.
            local content
            if active.freezeStatic and static then
                content=freeze(mesh)
                mesh=nil
                vertices=nil
            else
                content=Content.fromObject(mesh)
            end
            local part = Assets:CreateMeshPartAsync(content,{CollisionFidelity=Enum.CollisionFidelity.Box})
            part.Parent = active.model
            part.Name = source.name
            part.Anchored,part.CanCollide,part.DoubleSided = true,false,source.double_sided
            part.Color = Color3.new(1,1,1)
            part.CFrame = active.pivot
            part.CanTouch,part.CanQuery=false,false
            if rig then
                assert(part.HasSkinnedMesh,"Native skinning unavailable. Retry with sampled=true")
                for _,j in rig.ordered do
                    j.bone.Parent=j.parent and j.parent.bone or part
                end
            end
            surface:Clone().Parent = part
            table.insert(track.pieces,{mesh=mesh,vertices=vertices,rig=rig,part=part})
        end
        if pending and static and not active.shared.templates[level] then
            -- Keep every source private until the entire mount succeeds.
            local templates={}
            for i,piece in track.pieces do
                local template=own(piece.part:Clone(),"Static mesh template")
                templates[i]=template
                pending.resources[template]="template"
                if piece.mesh then pending.resources[piece.mesh]="mesh" end
                piece.vertices=nil
            end
            pending.templates[source]=templates
        end
        return track
    end

    local function publish(level,pending)
        local shared=active.shared
        local won=not shared.templates[level]
        local private={}
        for _,resource in active.resources do
            local kind=pending.resources[resource]
            if won and kind then
                table.insert(shared.resources,resource)
            elseif kind=="template" then
                -- Another mount finished while ours yielded. Our visible
                -- parts still use their meshes, but need no duplicate templates.
                resource:Destroy()
            else
                table.insert(private,resource)
            end
        end
        active.resources=private
        if won then shared.templates[level]=pending.templates end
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
                part.CanTouch,part.CanQuery=false,false
                part.Shape = Enum.PartType.Ball
                part.Material = Enum.Material.SmoothPlastic
                part.Color = Color3.new(1,1,1)
                part.Parent = active.model
                pool[count] = part
            end
            local q = active.byId[b][p[1]] or p
            part.Size = Vector3.one * math.max(0.001,2*(p[5]+(q[5]-p[5])*t))
            part.Position = active.pivot*Vector3.new(p[2],p[3],p[4]):Lerp(Vector3.new(q[2],q[3],q[4]),t)
            part.Transparency = 0
        end
        for i=count+1,#pool do pool[i].Transparency = 1 end
    end

    local function seek(seconds,teleport)
        local scene = active.scene
        local times = scene.times
        local frame = math.clamp(times[1]+seconds*scene.fps,times[1],times[#times])
        local a = 1
        while a < #times and times[a+1] <= frame do a += 1 end
        local b = math.min(a+1,#times)
        local weight = a==b and 0 or (frame-times[a])/(times[b]-times[a])
        if active.sim then moveShapes(active.sim,a,b,weight,teleport) end
        seekLamps(active,a,b,weight)
        for _, track in active.tracks do update(track,a,b,weight) end
        if teleport and active.sim then
            for _,surface in active.sim.surfaces do
                for _,v in surface.vertices do v.old=v.x end
            end
        end
        particles(a,b,weight)
        active.time = (frame-times[1])/scene.fps
        active.a,active.b,active.weight = a,b,weight
        return frame
    end

    local function joint(name)
        local scene = active.scene
        local poses = assert(scene.bones[name],"Unknown bone").poses
        return active.pivot*frameOf(scene,poses[active.a]):Lerp(frameOf(scene,poses[active.b]),active.weight)
    end

    local function mount(key,level,options)
        local scene = load(key)
        assert(scene.parts[1].levels[level],"Invalid level")
        clear()
        local opts=options or {}
        assert(not opts.wind or (typeof(opts.wind)=="Vector3" and opts.wind.Magnitude<=100),"Invalid wind")
        active = {scene=scene,resources={},model=Instance.new("Model"),tracks={},pool={},byId={},
            freezeStatic=opts.freezeStatic,slot=opts.freezeStatic and "frozen" or "shared",
            sampled=opts.sampled,pivot=opts.pivot or CFrame.identity}
        local surface = appearance(scene,opts)
        mountLamps(active,opts)
        local pending
        if active.shared and not active.shared.templates[level] then
            pending={templates={},resources={}}
        end
        for _, src in scene.parts do table.insert(active.tracks,build(src,level,surface,pending)) end
        if opts.live then
            active.sim=clothState(scene,active.tracks,level,opts)
            assert(#active.sim.points>0 and #active.sim.points<=4096,"Live cloth requires 1..4096 vertices")
            active.sim.wind=opts.wind or Vector3.zero
        end
        for i, frame in scene.particles do
            active.byId[i] = {}
            for _,p in frame do active.byId[i][p[1]] = p end
        end
        active.model.Name = "CompiledScene"
        local mounted=active
        active.cleanup=active.model.Destroying:Connect(function()
            if active==mounted then clear(true) end
        end)
        active.model.Parent = opts.parent or workspace
        if active.sim then
            -- Studio can finish uploading a flat bind mesh after a synchronous
            -- burst of manual steps. Resubmit the current pose once after the
            -- render queue drains, without advancing physics or moving pins.
            task.defer(function()
                -- A single upload frame can take longer than a timed delay.
                for _=1,6 do task.wait() end
                if active~=mounted or active.connection then return end
                for _,p in active.sim.points do
                    for _,ref in p.refs do ref[1]:SetPosition(ref[2].id,p.x) end
                end
            end)
        end
        if not options then
            local camera = workspace.CurrentCamera
            camera.CameraType = Enum.CameraType.Scriptable
            camera.FieldOfViewMode = Enum.FieldOfViewMode.Vertical
            camera.FieldOfView = 36
            camera.CFrame = CFrame.new(0,0,8)
            camera.Focus = CFrame.identity
        end
        seek(0)
        if pending then publish(level,pending) end
        return key
    end

    return function(command,arg,options)
        if command=="clear" then clear() return end
        if command=="model" then return active.model end
        if command=="lights" then return active.lights end
        if command=="suns" then return active.suns end
        if command=="wind" then
            assert(typeof(arg)=="Vector3" and arg.Magnitude<=100,"Invalid wind")
            active.sim.wind=arg
            return
        end
        if command=="obstacles" then return setObstacles(active.sim,active.pivot,arg) end
        if command=="stats" then return clothStats(active.sim) end
        if command=="step" then
            assert(arg>=0 and arg<math.huge,"Invalid timestep")
            stepCloth(active.sim,arg,function(dt) seek(active.time+dt) end)
            return
        end
        if command=="stop" then stop() return active and active.time end
        if command=="seek" then stop() return seek(arg,true) end
        if command=="joint" then return joint(arg) end
        if command=="play" then
            stop()
            assert(arg==nil or (type(arg)=="number" and math.abs(arg)<math.huge),"Invalid speed")
            local times = active.scene.times
            local duration = (times[#times]-times[1])/active.scene.fps
            assert(duration>0 or active.sim,"Select multiple sample times or live cloth")
            local function advance(dt)
                if duration>0 then
                    local nextTime=active.time+dt*(arg or 1)
                    seek(nextTime%duration,nextTime>=duration or nextTime<0)
                end
            end
            active.connection = Run.Heartbeat:Connect(function(dt)
                if active.sim then stepCloth(active.sim,dt,advance) else advance(dt) end
            end)
            return duration
        end
        local ok,result = pcall(mount,command,arg or 1,options)
        if not ok then clear() error(result) end
        return result
    end
end

local inspect=player()
return function(command,arg)
    if command=="new" then
        local handle=player()
        local opts=arg or {}
        handle(script:FindFirstChildWhichIsA("StringValue").Name,opts.level or 1,opts)
        return function(action,value)
            assert(action=="model" or action=="lights" or action=="suns" or action=="seek" or action=="play" or action=="stop" or
                action=="joint" or action=="step" or action=="stats" or action=="wind" or action=="clear" or action=="obstacles",
                "Unknown instance command")
            return handle(action,value)
        end
    end
    assert(not runtimeOnly,"Use new to create a scene instance")
    return inspect(command,arg)
end
