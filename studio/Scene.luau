-- Requiring either package has no side effects.
local Assets = game:GetService("AssetService")
local Encoding = game:GetService("EncodingService")
local Http = game:GetService("HttpService")
local Run = game:GetService("RunService")

local function decode(data)
    return Encoding:Base64Decode(buffer.fromstring(data))
end

-- Instances share the immutable packet while at least one handle is alive.
local decoded=setmetatable({}, {__mode="v"})
local particleIndex={} -- Private key distinct from every JSON field.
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

-- A cold allocation can yield. Join its result (including failures) instead
-- of allocating again. Only successes stay cached for subsequent mounts.
local function sharedValue(entry,create,...)
    if entry.value then return entry.value end
    local ok,value
    if entry.waiters then
        table.insert(entry.waiters,coroutine.running())
        ok,value=coroutine.yield()
    else
        entry.waiters={}
        ok,value=pcall(create,...)
        if ok then entry.value=value end
        for _,thread in entry.waiters do task.defer(thread,ok,value) end
        entry.waiters=nil
    end
    if not ok then error(value,0) end
    return value
end

local function destroyAll(resources)
    for _,resource in resources do resource:Destroy() end
end

-- Decoded keys are immutable. Reuse successful scans without keeping packets alive.
local constantKeys=setmetatable({}, {__mode="k"})
local function needsPlayback(source,samples)
    if source.skin or source.cloth or source.mesh_collider or #source.poses~=1 then
        return true
    end
    -- Leave malformed keys on the normal seek path so errors still surface.
    local keys=source.keys
    if type(keys)~="table" then return true end
    if constantKeys[keys]==samples then return false end
    for i=1,samples do
        if keys[i]~=1 then return true end
    end
    constantKeys[keys]=samples
    return false
end

-- Only adjacent samples interpolate. For a rolling window of unique IDs,
-- check the entire overlap and ensure no new ID matches a dropped slot.
local function particleShift(previous,current,seen)
    local offset = 0
    if #previous>0 and #current>0 then
        local first = table.find(previous,current[1])
        if not first then return nil end
        offset = first-1
    end
    local overlap = math.min(#previous-offset,#current)
    for j=1,overlap do
        if previous[j+offset]~=current[j] then return nil end
    end
    for j=overlap+1,#current do
        local id = current[j]
        if seen[id] then return nil end
        seen[id] = true
    end
    for j=1,offset do seen[previous[j]] = nil end
    for j=offset+overlap+1,#previous do seen[previous[j]] = nil end
    return -offset
end

local function indexParticles(frames)
    local indices = table.create(#frames)
    local previous,current,seen = {},{},{}
    local retryAt,delay
    local misses,peak = 0,0
    for i,frame in frames do
        -- Keep the final hash for both the preceding interval and self-seeks.
        if not previous or i==#frames then
            local row = {}
            for _,p in frame do row[p[1]] = p end
            indices[i] = row
            -- Once the gap buffers spill, probe at doubling intervals. Only
            -- try rebuilding once, when two IDs look stationary or slide by one.
            if i==retryAt then
                delay *= 2
                retryAt += delay
                if i>=#frames-1 or #frame<3 or #frame>65535 then continue end
                local source = frames[i-1]
                local id = source[2] and rawget(source[2],1)
                local match = type(id)=="string" and row[id]
                local slot = if match==frame[1] then 1 else 2
                if not match or match~=frame[slot] or not source[3]
                    or row[rawget(source[3],1)]~=frame[slot+1] then continue end
                retryAt = nil
                -- Keep this hash. Only a dense, unique row can seed shifts.
                seen,current,peak,misses = {},{},#frame,0
                previous = {}
                for j,p in frame do
                    local key = rawget(p,1)
                    if j~=#previous+1 or type(key)~="string" or seen[key] then
                        previous = nil
                        break
                    end
                    previous[j],seen[key] = key,true
                end
            end
            continue
        end
        if #previous==0 and next(frame)==nil then
            indices[i] = 0
            continue
        end
        -- Reuse the two ID arrays without clearing a peak-sized buffer on every frame.
        if #current>#frame then current = {} end
        for j,p in frame do current[j] = p[1] end
        if #frame>peak then peak = #frame end
        local shift
        -- Compiler IDs are strings. Dense numeric keys already have cheap array lookups.
        if #current==#frame and (#frame==0 or type(current[1])=="string") then
            shift = particleShift(previous,current,seen)
        end
        if shift then
            indices[i] = shift
            misses = 0
        elseif misses<2 and #frame<=65535 and type(current[1])=="string" then
            -- A gap can disturb both adjacent intervals. Rebuild the set so
            -- the next uniform window can resume shifting. Bound clearing cost.
            misses += 1
            if peak>2*#frame then
                seen,peak = {},#frame
            else
                table.clear(seen)
            end
            local unique = true
            for j=1,#frame do
                local id = current[j]
                if seen[id] then unique = false end
                seen[id] = j
            end
            -- One target slot per source, zero for absent IDs. Last ID wins.
            local slots = buffer.create(2*#previous)
            local write = buffer.writeu16
            for j,id in previous do
                write(slots,2*j-2,seen[id] or 0)
            end
            indices[i] = slots
            -- A repeated source ID cannot be represented by a shift.
            if not unique then current = nil end
        else
            -- Stop speculating on unordered data. Reuse the IDs already read.
            local row = {}
            for j,p in frame do row[current[j]] = p end
            indices[i] = row
            if misses==2 and not delay then retryAt,delay = i+1,1 end
            previous = nil
            continue
        end
        previous,current = current,previous
    end
    return indices
end

local closed
local function player(opts)
    local active,mounting,handle
    local function abandoned()
        return mounting and coroutine.status(mounting)=="dead"
    end

    local function stop()
        if active and active.connection then
            active.connection:Disconnect()
            active.connection = nil
        end
    end

    local function clear(external)
        local state=active
        if not state then return end
        stop()
        -- Destroying listeners can synchronously clear this same handle.
        active = nil
        handle = closed
        if state.lightConnection then state.lightConnection:Disconnect() end
        if state.cleanup then state.cleanup:Disconnect() end
        if not external then state.model:Destroy() end
        if state.shared then
            local shared=state.shared
            local lod=shared.levels[state.level]
            lod.count-=1
            -- A failed or abandoned first mount must not leave a partial
            -- LOD in the cache just because another level is still live.
            if lod.count==0 and not lod.ready then
                shared.levels[state.level]=nil
                destroyAll(lod.resources)
            end
            shared.count-=1
            if shared.count==0 then
                if state.scene[state.slot]==shared then state.scene[state.slot]=nil end
                for _,level in shared.levels do destroyAll(level.resources) end
                destroyAll(shared.resources)
            end
        end
        destroyAll(state.resources)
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
        -- The module's decode function is a key no JSON packet can supply.
        -- Each immutable fit has one color map. Only live refresh callbacks
        -- keep its decoded inputs alive. Writable pixels stay per image.
        local shared=fit[decode]
        if not shared then
            shared=setmetatable({}, {__mode="v"})
            fit[decode]=shared
        end
        if type(base)~="buffer" then base=shared.base or decode(base) end
        local kernels=shared.kernels or decode(fit.kernels)
        local lobes=shared.lobes or decode(fit.lobes)
        shared.base,shared.kernels,shared.lobes=base,kernels,lobes

        local function reconstruct(pixels,phase)
            buffer.copy(pixels,0,base)
            for i=0,buffer.len(lobes)-9,9 do
                -- The low byte is the center phase. Wrap within the high byte's kernel row.
                local key=buffer.readu16(lobes,i+4)
                local offset=key-phase
                if bit32.band(key,255)<phase then offset+=256 end
                local k=buffer.readu8(kernels,offset)
                if k>0 then
                    local index=buffer.readu32(lobes,i)
                    local scale=k/255
                    local r=buffer.readu8(pixels,index)+math.round(scale*buffer.readu8(lobes,i+6))
                    buffer.writeu8(pixels,index,math.min(255,r))
                    local g=buffer.readu8(pixels,index+1)+math.round(scale*buffer.readu8(lobes,i+7))
                    buffer.writeu8(pixels,index+1,math.min(255,g))
                    local b=buffer.readu8(pixels,index+2)+math.round(scale*buffer.readu8(lobes,i+8))
                    buffer.writeu8(pixels,index+2,math.min(255,b))
                end
            end
        end
        local pixels=buffer.create(buffer.len(base))
        local canAllocate=buffer.len(lobes)>0 and buffer.len(base)<=1024*1024
        local last,previous,spare
        local function refresh()
            local camera=workspace.CurrentCamera
            if not camera then return end
            local d=active.pivot:PointToObjectSpace(camera.CFrame.Position)-origin
            local phase=math.round(math.atan2(d:Dot(y),d:Dot(x))*128/math.pi)%256
            if phase==last then return end

            -- Only a reversal needs a second atlas. Rebuild on the first
            -- reversal, then swap buffers without copying the current atlas.
            local hit=phase==previous and spare~=nil
            if canAllocate and phase==previous then
                -- Try the optional allocation once, even under memory pressure.
                canAllocate=false
                local ok,atlas=pcall(buffer.create,buffer.len(base))
                if ok then spare=atlas end
            end
            local old=last
            last,previous=nil,nil -- A failed reconstruction or write must retry.
            local target=spare or pixels
            if not hit then
                local source=shared.pixels
                if source and source~=target and shared.phase==phase then
                    buffer.copy(target,0,source)
                else
                    -- Invalidate before overwriting, even if reconstruction fails.
                    if source==target then shared.pixels=nil end
                    reconstruct(target,phase)
                end
            end
            image:WritePixelsBuffer(Vector2.zero,size,target)
            shared.phase,shared.pixels=phase,target
            if spare then pixels,spare=spare,pixels end
            last,previous=phase,old
        end
        refresh()
        active.lightConnection=Run.Heartbeat:Connect(refresh)
    end

    local function createSurface(scene)
        local maps, transparency = {}, nil
        for name, map in scene.maps do
            local size = Vector2.new(map.size, map.size)
            local image = own(Assets:CreateEditableImage({Size=size}),name)
            local rgba=map.rgba
            if scene.lighting and name=="ColorMap" then
                illuminate(scene.lighting,image,size,rgba)
            else
                if type(rgba)~="buffer" then rgba=decode(rgba) end
                -- Uniform fractional ColorMap alpha can be cut out or made
                -- opaque in Edit. Move it to the part exactly once, leaving
                -- the packet and any cached RGBA buffer unchanged.
                if name=="ColorMap" and map.size==1 then
                    local alpha=buffer.readu8(rgba,3)
                    if alpha>0 and alpha<255 then
                        transparency=1-alpha/255
                        local opaque=buffer.create(4)
                        buffer.copy(opaque,0,rgba,0,3)
                        buffer.writeu8(opaque,3,255)
                        rgba=opaque
                    end
                end
                image:WritePixelsBuffer(Vector2.zero,size,rgba)
                -- After a successful private upload, keep large maps decoded
                -- in place. Equal strings can share storage, so leave them
                -- encoded instead of retaining a separate buffer per map.
                if not scene.rig and map.size>=128 and type(map.rgba)=="string" then
                    local unique=true
                    for _,other in scene.maps do
                        if other~=map and other.rgba==map.rgba then unique=false break end
                    end
                    if unique then map.rgba=rgba end
                end
            end
            -- CreateSurfaceAppearanceAsync requires editable image content.
            maps[name] = Content.fromObject(image)
        end
        local surface = own(Assets:CreateSurfaceAppearanceAsync(maps))
        surface.AlphaMode = Enum.AlphaMode.Transparency
        if active.shared then
            -- Transfer the maps and surface only after creation succeeds.
            active.shared.resources=active.resources
            active.resources={}
        end
        return {appearance=surface,transparency=transparency}
    end

    local function canShare(scene,opts)
        -- Fitted turntables need private writable textures for each camera.
        if scene.lighting then return false end
        if scene.rig then return true end
        -- Require read-only use even when a sibling already populated the pool.
        if opts.shareStatic~=true or opts.live then return false end
        if scene[active.slot] then return true end
        if next(scene.bones or {}) or next(scene.obstacles or {}) or next(scene.colliders or {}) then return false end
        for _,frame in scene.particles do
            if next(frame) then return false end
        end
        for _,source in scene.parts do
            if needsPlayback(source,#scene.times) or next(source.poses,1) or #source.keys~=#scene.times then
                return false
            end
        end
        return true
    end

    local function appearance(scene,opts)
        if not canShare(scene,opts) then return createSurface(scene) end
        -- Reserve before waiting so even an immediate clear by the builder
        -- cannot destroy resources still needed by another mount.
        local shared=scene[active.slot] or {count=0,resources={},levels={}}
        scene[active.slot]=shared
        active.shared=shared
        shared.count+=1
        local lod=shared.levels[active.level] or {count=0,resources={},templates={}}
        shared.levels[active.level]=lod
        lod.count+=1
        return sharedValue(shared,createSurface,scene)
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
        -- Partial writes invalidate even the old pose. Only skip a seek
        -- after all pins or mesh vertices have been updated successfully.
        track.firstKey,track.first = nil,nil
        if track.pins then
            -- The evaluated pin positions include skeletal deformation. Only
            -- anchors follow the clip. Free vertices remain in the solver.
            for _,pin in track.pins do
                local x=vector(left,pin.offset,16383)
                if ka~=kb then x=x:Lerp(vector(right,pin.offset,16383),weight) end
                pin.point.target=x
            end
        else
            local interpolate = ka ~= kb and (weight ~= 0 or active.sim)
            if track.surface then track.surface.dirty,track.surface.moved=true,true end
            for _, piece in track.pieces do
                for _, v in piece.vertices do
                    local p = vector(left,v.offset,16383)
                    local n = vector(left,v.offset+6,32767)
                    if interpolate then
                        p = p:Lerp(vector(right,v.offset,16383),weight)
                        n = n:Lerp(vector(right,v.offset+6,32767),weight)
                    elseif ka ~= kb then
                        -- At an exact key only the left vectors contribute. Read
                        -- the last component so a truncated right pose still
                        -- fails at the same vertex, before either mesh write.
                        buffer.readi16(right,v.offset+10)
                    end
                    if track.surface then v.x=p end
                    piece.mesh:SetPosition(v.id,p)
                    -- Opposite normals can cancel. Match AddNormal instead of
                    -- retaining a normal from a partially uploaded pose.
                    piece.mesh:SetNormal(v.normal,if n.Magnitude > 0 then n.Unit else Vector3.yAxis)
                end
            end
        end
        track.firstKey,track.lastKey,track.weight = ka,kb,weight
        track.first,track.last = left,right
    end

    local function createTrack(source, level, surface, static)
        local indices = assert(source.levels[level],"Missing LOD")
        local skin = not active.sampled and source.skin
        local bind = skin and decode(skin.bind)
        local bytes = not skin and decode(source.poses[1])
        -- A sparse pose array can have length 1 and still supply another key.
        local singlePose = static and next(source.poses,1)==nil
        -- Native playback moves bones, but cloth and mesh colliders still
        -- need vertex IDs when the solver starts.
        local constructionOnly = (not active.shared and singlePose) or (skin and not source.cloth and not source.mesh_collider)
        local initialPose = if constructionOnly then nil else bytes
        local track = {source=source,pieces={},native=skin~=nil and skin~=false,firstKey=1,lastKey=1,first=initialPose,last=initialPose}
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
            if constructionOnly then vertices=nil end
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
            if surface.transparency then part.Transparency=surface.transparency end
            surface.appearance:Clone().Parent = part
            table.insert(track.pieces,{mesh=mesh,vertices=vertices,rig=rig,part=part})
        end
        return track
    end

    local function build(source, level, surface)
        local static=#source.poses==1 and not source.skin and not source.cloth and not source.mesh_collider
        if not active.shared or not static then return createTrack(source,level,surface,static) end

        -- Each static source and LOD owns one set of mesh templates.
        local lod=active.shared.levels[level]
        lod.templates[source]=lod.templates[source] or {}
        local track
        local function createTemplates()
            -- Keep this source's meshes and clones private until every chunk
            -- succeeds. A retry can start before failed waiters have unwound.
            local before=#active.resources
            track=createTrack(source,level,surface,static)
            local templates={}
            for _,piece in track.pieces do
                table.insert(templates,own(piece.part:Clone(),"Static mesh template"))
                piece.vertices=nil
            end
            while #active.resources>before do
                table.insert(lod.resources,table.remove(active.resources))
            end
            return templates
        end
        local templates=sharedValue(lod.templates[source],createTemplates)
        if track then return track end
        local pieces={}
        for _,template in templates do
            local part=template:Clone()
            part.CFrame=active.pivot
            part.Parent=active.model
            table.insert(pieces,{part=part})
        end
        return {source=source,pieces=pieces,firstKey=1,lastKey=1}
    end

    local function particles(a,b,t)
        local pool,frames = active.pool,active.scene.particles
        local previous = active.visibleParticles or #pool
        if previous==0 and #frames[a]==0 then return end
        -- If an update fails midway, the next seek must check the whole pool.
        active.visibleParticles = nil
        local count = 0
        local row = active.byId[b]
        local kind = type(row)
        local shift = if kind=="number" then row else nil
        local slots = if kind=="buffer" then row else nil
        local target = frames[b]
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
            local q = (if shift then target[count+shift]
                elseif slots then target[buffer.readu16(slots,2*count-2)]
                else row[p[1]]) or p
            part.Size = Vector3.one * math.max(0.001,2*(p[5]+(q[5]-p[5])*t))
            part.Position = active.pivot*Vector3.new(p[2],p[3],p[4]):Lerp(Vector3.new(q[2],q[3],q[4]),t)
            part.Transparency = 0
        end
        for i=count+1,previous do pool[i].Transparency = 1 end
        active.visibleParticles = count
    end

    local function seek(seconds,teleport)
        local scene = active.scene
        local times = scene.times
        local n = #times
        local frame = math.clamp(times[1]+seconds*scene.fps,times[1],times[n])
        -- Playback usually stays in the current interval or moves one sample.
        local a = active.a or 1
        local hi
        if a < n and times[a+1] <= frame then
            a += 1
            if a < n and times[a+1] <= frame then hi = n+1 end
        elseif a > 1 and not (times[a] <= frame) then
            a -= 1
            if not (times[a] <= frame) then hi,a = a,1 end
        end
        -- For larger jumps, find the last timestamp <= frame below exclusive hi.
        while hi and a+1 < hi do
            local mid = math.floor((a+hi)/2)
            if times[mid] <= frame then a = mid else hi = mid end
        end
        local b = math.min(a+1,n)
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

    local function mount(key,level,options,caller)
        local scene = load(key)
        assert(scene.parts[1].levels[level],"Invalid level")
        clear()
        local opts=options or {}
        assert(not opts.wind or (typeof(opts.wind)=="Vector3" and opts.wind.Magnitude<=100),"Invalid wind")
        -- Identify this mount before asset creation can yield. A pending
        -- upload must not keep the cleared simulation alive.
        local uploadToken=opts.live and {}
        active = {scene=scene,level=level,resources={},model=Instance.new("Model"),tracks={},pool={},
            uploadToken=uploadToken,
            freezeStatic=opts.freezeStatic,slot=opts.freezeStatic and "frozen" or "shared",
            sampled=opts.sampled,pivot=opts.pivot or CFrame.identity}
        local surface = appearance(scene,opts)
        if coroutine.status(caller)=="dead" then return end
        mountLamps(active,opts)
        for _,src in scene.parts do
            table.insert(active.tracks,build(src,level,surface))
            if coroutine.status(caller)=="dead" then return end
        end
        if opts.live then
            active.sim=clothState(scene,active.tracks,level,opts)
            assert(#active.sim.points>0,"Live cloth requires 1..4096 vertices")
        end
        local indices = scene[particleIndex]
        if not indices then
            indices = indexParticles(scene.particles)
            -- Publish only after every frame succeeds, so a failed mount can retry.
            scene[particleIndex] = indices
        end
        active.byId = indices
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
                if not active or active.uploadToken~=uploadToken then return end
                for _=1,6 do
                    task.wait()
                    if not active or active.uploadToken~=uploadToken then return end
                end
                if active.connection then return end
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
        -- clothState can attach moving rigid colliders to single-pose parts.
        -- Keep the remaining updates in their original order.
        active.canSettle=not active.sim and active.lamps and #active.lamps==0
        local tracks=active.tracks
        local count=0
        for i,track in tracks do
            if track.native then active.canSettle=false end
            if track.collider or needsPlayback(track.source,#scene.times) then
                count+=1
                if count~=i then tracks[count]=track end
            end
        end
        for i=#tracks,count+1,-1 do tracks[i]=nil end
        seek(0)
        if active.shared then active.shared.levels[level].ready=true end
        return key
    end

    handle = function(command,arg,options)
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
            -- Paused playback still loops at the endpoint. Seek until time
            -- round-trips exactly and no particle writes remain. Lamps, bones
            -- and live cloth must keep updating even at a fixed clip time.
            if arg==0 and active.canSettle then
                active.settled=false
                active.connection=Run.Heartbeat:Connect(function()
                    if active.settled then return end
                    local before=active.time
                    seek(before%duration)
                    active.settled=active.time==before and (active.visibleParticles or #active.pool)==0
                end)
                return duration
            end
            local function advance(dt)
                if duration>0 then
                    local nextTime=active.time+dt*(arg or 1)
                    seek(nextTime%duration,nextTime>=duration or nextTime<0)
                end
            end
            if active.sim then
                active.connection = Run.Heartbeat:Connect(function(dt) stepCloth(active.sim,dt,advance) end)
            else
                active.connection = Run.Heartbeat:Connect(advance)
            end
            return duration
        end
        -- Only private workers join sharedValue. Cancelling a public caller
        -- cannot kill the builder or leave a dead thread in its waiter list.
        local caller=coroutine.running()
        local ok,result
        local waiting=false
        mounting=caller
        task.spawn(function()
            ok,result=pcall(mount,command,arg or 1,options,caller)
            if not ok or coroutine.status(caller)=="dead" then clear() end
            mounting=nil
            if waiting and coroutine.status(caller)=="suspended" then task.spawn(caller) end
        end)
        -- A warm mount can complete synchronously inside task.spawn.
        if ok==nil then
            waiting=true
            coroutine.yield()
        end
        if not ok then error(result) end
        return result
    end

    if opts then
        handle(script:FindFirstChildWhichIsA("StringValue").Name,opts.level or 1,opts)
        -- A private instance cannot remount. Release the builder now and
        -- the rest of the player once clear finishes, even on external destroy.
        mount=nil
        return function(action,value)
            assert(action=="model" or action=="lights" or action=="suns" or action=="seek" or action=="play" or action=="stop" or
                action=="joint" or action=="step" or action=="stats" or action=="wind" or action=="clear" or action=="obstacles",
                "Unknown instance command")
            return handle(action,value)
        end
    end
    return handle,abandoned
end

-- Repeated errors on cleared handles share validation, but even a package
-- kept indefinitely need not retain an idle player after collection.
local idle=setmetatable({}, {__mode="v"})
closed = function(action,value)
    if action=="clear" then return end
    if action=="stop" then return nil end
    local dispatch=idle[1]
    if not dispatch then
        dispatch=player()
        idle[1]=dispatch
    end
    return dispatch(action,value)
end

local inspect,abandoned=player()
return function(command,arg)
    if command=="new" then return player(arg or {}) end
    assert(not runtimeOnly,"Use new to create a scene instance")
    -- A retry must not overwrite the cancelled inspector's private resources
    -- while its worker is still completing an allocation for other callers.
    if abandoned() then inspect,abandoned=player() end
    return inspect(command,arg)
end
