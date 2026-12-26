-- Native skinning. EditableMesh bind frames are mesh-space. Bone.Transform is
-- relative to the parent and to the local rest frame of the matching Bone.
local function frameOf(scene,v)
    local p = (Vector3.new(v[4],v[8],v[12])-Vector3.new(unpack(scene.center)))*scene.scale
    return CFrame.fromMatrix(p,Vector3.new(v[1],v[5],v[9]).Unit,Vector3.new(v[2],v[6],v[10]).Unit)
end

-- Each decoded packet owns distinct joint tables. Only live native rigs
-- should keep their converted poses alive, even if sampled handles remain.
local nativeFrames=setmetatable({}, {__mode="kv"})
local function poseFrames(scene,data)
    local frames=nativeFrames[data]
    if frames then return frames end
    frames={}
    for k,pose in data.poses do frames[k]=frameOf(scene,pose) end
    nativeFrames[data]=table.freeze(frames)
    return frames
end

local function skeleton(scene,skin,mesh)
    local byName,ordered,byIndex = {},{},{}
    for i,name in skin.names do byName[name]=i end
    local visiting={}
    local function add(i)
        if byIndex[i] then return byIndex[i] end
        assert(not visiting[i],"Cyclic bone hierarchy")
        visiting[i]=true
        local name = skin.names[i]
        local data = scene.bones[name]
        local parentIndex = byName[data.parent]
        local parent = parentIndex and add(parentIndex)
        local rest = frameOf(scene,skin.rest[i])
        local label = "BRC_"..i
        local id = mesh:AddBone({Name=label,ParentId=parent and parent.id,CFrame=rest,Virtual=false})
        local bone = Instance.new("Bone")
        bone.Name = label
        bone:SetAttribute("SourceJoint",name)
        bone.CFrame = parent and parent.rest:ToObjectSpace(rest) or rest
        local record = {rest=rest,id=id,bone=bone,parent=parent,frames=poseFrames(scene,data)}
        byIndex[i]=record
        table.insert(ordered,record)
        return record
    end
    for i=1,#skin.names do add(i) end
    return {ordered=ordered,byIndex=byIndex}
end

local function influence(rig,mesh,id,bind,offset)
    local ids,weights={},{}
    local sum=0
    for i=0,3 do
        local index=buffer.readu8(bind,offset+3*i)
        if index==0 then break end
        local w=buffer.readu16(bind,offset+3*i+1)
        if w>0 then
            table.insert(ids,rig.byIndex[index].id)
            table.insert(weights,w)
            sum+=w
        end
    end
    for i,w in weights do weights[i]=w/sum end
    mesh:SetVertexBones(id,ids)
    mesh:SetVertexBoneWeights(id,weights)
end

local function animate(rig,a,b,t)
    for _,joint in rig.ordered do
        joint.world = joint.frames[a]:Lerp(joint.frames[b],t)
        local relative = joint.parent and joint.parent.world:ToObjectSpace(joint.world) or joint.world
        joint.bone.Transform = joint.bone.CFrame:ToObjectSpace(relative)
    end
end

-- Verlet integration with fixed timesteps, distance constraints and sphere contacts.
-- Points sharing an original vertex stay welded across UV, normal and part splits.
local function clothState(scene,tracks,level,opts)
    local sim={points={},faces={},links={},carry=0,steps=0,colliders=collisionShapes(scene),wind=Vector3.zero,
        edges={},edgeGrid={},buckets={},long={},surfaces={},meshContacts=0,edgeContacts=0,
        grid={},contacts=0,selfContacts=0,faceContacts=0,extra={}}
    if opts.collisions==false then sim.colliders={} end
    for _,s in sim.colliders do
        if s.rigid and #s.keys>1 then
            for _,track in tracks do
                if track.source.name==s.name then track.collider=s end
            end
        end
    end
    local groups={}
    local allPinned=true
    local length,count,fixedLinks=0,0,0
    local objects,edges={},{}
    local function edge(a,b,opposite)
        if a==b then return end
        if a.index>b.index then a,b=b,a end
        local key=a.index*1000000+b.index
        local other=edges[key]
        local strength=1
        if not other then
            if a.group then
                if opts.edgeCollision~=false then table.insert(sim.edges,{a,b}) end
                a.near[b],b.near[a]=true,true
                length+=(a.rest-b.rest).Magnitude
                count+=1
            end
            edges[key]=opposite
        elseif other~=opposite then
            a,b,strength=other,opposite,0.12
        else
            return
        end
        -- Animation moves pin targets, but two fully pinned endpoints always have zero mobility.
        local rest=(a.rest-b.rest).Magnitude
        if a.pin==1 and b.pin==1 then
            fixedLinks+=1
        else
            table.insert(sim.links,{a,b,rest,strength})
        end
    end
    for _,track in tracks do
        local src=track.source
        if src.mesh_collider and opts.collisions~=false then addSurface(sim,track,level) end
        if not src.cloth then continue end
        track.pins={}
        if opts.selfCollision~=false and (opts.selfCollision or src.self_distance) then
            local distance=opts.thickness or src.self_distance or 0.035
            assert(distance>0 and distance<math.huge,"Invalid self-contact distance")
            groups[src.name]=groups[src.name] or {distance=distance}
        end
        local points=objects[src.name] or {}
        objects[src.name]=points
        local byIndex={}
        for _,piece in track.pieces do
            for index,v in piece.vertices do
                local info=src.cloth[index+1]
                local point=points[info[1]]
                if not point then
                    local x=piece.mesh:GetPosition(v.id)
                    point={rest=x,x=x,old=x,pin=info[2],refs={},index=#sim.points+1}
                    if point.pin~=1 then allPinned=false end
                    point.group=groups[src.name]
                    point.target=x
                    if point.pin>0 and opts.animatedPins~=false then
                        table.insert(track.pins,{point=point,offset=v.offset})
                    end
                    if point.group then point.near={[point]=true} end
                    points[info[1]]=point
                    table.insert(sim.points,point)
                    assert(#sim.points<=4096,"Live cloth vertex budget exceeded")
                end
                table.insert(point.refs,{piece.mesh,v})
                byIndex[index]=point
            end
        end
        local indices=src.levels[level]
        for j=1,#indices,3 do
            local a,b,c=byIndex[indices[j]],byIndex[indices[j+1]],byIndex[indices[j+2]]
            table.insert(sim.faces,{a,b,c})
            edge(a,b,c)
            edge(b,c,a)
            edge(c,a,b)
        end
    end
    if count>0 then sim.cell=math.max(0.001,length/count*1.35) end
    sim.linkCount=#sim.links+fixedLinks
    -- Targets animate, but pin weights are fixed for the lifetime of the cloth.
    sim.iterations=if allPinned and #sim.points>0 then 0 else 5
    return sim
end

local function stepCloth(sim,seconds,advance)
    local dt=1/60
    sim.carry=math.min(sim.carry+seconds,dt*4)
    if sim.carry<dt then return end
    while sim.carry>=dt do
        sim.carry-=dt
        sim.steps+=1
        advance(dt)
        local accel=(Vector3.new(0,-12,0)+sim.wind)*dt*dt
        for _,p in sim.points do
            local x=p.x
            p.x=(x+(x-p.old)*0.989+accel):Lerp(p.target,p.pin)
            p.old=x
        end
        if sim.iterations==0 and sim.cell then
            -- The skipped self-contact grid would reject a NaN key before upload.
            for _,p in sim.points do
                if p.group and p.x~=p.x then error("NaN in self-contact position") end
            end
        end
        for iteration=1,sim.iterations do
            for _,e in sim.links do
                local a,b=e[1],e[2]
                local d=b.x-a.x
                local length=d.Magnitude
                local mobility=2-a.pin-b.pin
                if length>1e-7 and mobility>0 then
                    local correction=d*((length-e[3])*e[4]/(mobility*length))
                    a.x+=correction*(1-a.pin)
                    b.x-=correction*(1-b.pin)
                end
            end
            if iteration==1 or iteration==5 then selfCollide(sim) end
            if iteration==5 then edgeContacts(sim) end
            if iteration==1 or iteration==5 then collideSurfaces(sim) end
            collide(sim,sim.colliders,iteration==1)
            collide(sim,sim.extra,iteration==1)
            if iteration==5 then
                collideFaces(sim,sim.colliders)
                collideFaces(sim,sim.extra)
            end
        end
        for _,s in sim.colliders do s.previous=s.frame end
        for _,s in sim.extra do s.previous=s.frame end
        for _,surface in sim.surfaces do
            if surface.moved then
                for _,v in surface.vertices do v.old=v.x end
                surface.moved=false
            end
        end
    end
    for _,p in sim.points do p.normal=Vector3.zero end
    for _,f in sim.faces do
        local n=(f[2].x-f[1].x):Cross(f[3].x-f[1].x)
        for _,p in f do p.normal+=n end
    end
    for _,p in sim.points do
        for _,ref in p.refs do
            ref[1]:SetPosition(ref[2].id,p.x)
            if p.normal.Magnitude>1e-6 then ref[1]:SetNormal(ref[2].normal,p.normal.Unit) end
        end
    end
end

local function clothStats(sim)
    local motion,drift,depth,center=0,0,0,Vector3.zero
    local minFree=math.huge
    for _,p in sim.points do
        center+=p.x
        local delta=(p.x-p.rest).Magnitude
        if p.pin==1 then drift=math.max(drift,(p.x-p.target).Magnitude) end
        motion=math.max(motion,delta)
        if p.pin<1 then minFree=math.min(minFree,p.x.Y) end
    end
    local count=#sim.colliders+#sim.extra
    if count>0 then
        local bounds=count>=4 and #sim.points>=64 and clothBounds(sim,false)
        depth=math.max(penetration(sim.points,sim.colliders,bounds),penetration(sim.points,sim.extra,bounds))
    end
    return {steps=sim.steps,points=#sim.points,links=sim.linkCount,displacement=motion,pinDrift=drift,
        meshContacts=sim.meshContacts,edgeContacts=sim.edgeContacts,
        penetration=depth,meanX=center.X/math.max(1,#sim.points),meanY=center.Y/math.max(1,#sim.points),
        contacts=sim.contacts,faceContacts=sim.faceContacts,selfContacts=sim.selfContacts,minFreeY=minFree<math.huge and minFree or nil}
end
