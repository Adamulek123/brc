-- Native skinning. EditableMesh bind frames are mesh-space. Bone.Transform is
-- relative to the parent and to the local rest frame of the matching Bone.
local function frameOf(scene,v)
    local p = (Vector3.new(v[4],v[8],v[12])-Vector3.new(unpack(scene.center)))*scene.scale
    return CFrame.fromMatrix(p,Vector3.new(v[1],v[5],v[9]).Unit,Vector3.new(v[2],v[6],v[10]).Unit)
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
        local record = {rest=rest,id=id,bone=bone,parent=parent,frames={}}
        for k,pose in data.poses do record.frames[k]=frameOf(scene,pose) end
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
local function clothState(scene,tracks,level)
    local sim={points={},faces={},links={},carry=0,steps=0,colliders={},wind=Vector3.zero}
    for _,p in scene.colliders do
        table.insert(sim.colliders,{center=Vector3.new(p[1],p[2],p[3]),radius=p[4]})
    end
    local objects,edges={},{}
    local function edge(a,b,opposite)
        if a==b then return end
        if a.index>b.index then a,b=b,a end
        local key=a.index*1000000+b.index
        local other=edges[key]
        if not other then
            edges[key]=opposite
            table.insert(sim.links,{a,b,(a.rest-b.rest).Magnitude,1})
        elseif other~=opposite then
            table.insert(sim.links,{other,opposite,(other.rest-opposite.rest).Magnitude,0.12})
        end
    end
    for _,track in tracks do
        local src=track.source
        if not src.cloth then continue end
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
    return sim
end

local function stepCloth(sim,seconds)
    local dt=1/60
    sim.carry=math.min(sim.carry+seconds,dt*4)
    if sim.carry<dt then return end
    while sim.carry>=dt do
        sim.carry-=dt
        sim.steps+=1
        local accel=(Vector3.new(0,-12,0)+sim.wind)*dt*dt
        for _,p in sim.points do
            local x=p.x
            p.x=(x+(x-p.old)*0.989+accel):Lerp(p.rest,p.pin)
            p.old=x
        end
        for _=1,5 do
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
            for _,sphere in sim.colliders do
                local radius=sphere.radius+0.012
                for _,p in sim.points do
                    local d=p.x-sphere.center
                    if p.pin<1 and d.Magnitude<radius then
                        p.x=sphere.center+(d.Magnitude>1e-6 and d.Unit or Vector3.yAxis)*radius
                    end
                end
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
    local motion,drift,penetration,center=0,0,0,Vector3.zero
    for _,p in sim.points do
        center+=p.x
        local delta=(p.x-p.rest).Magnitude
        if p.pin==1 then drift=math.max(drift,delta) end
        motion=math.max(motion,delta)
        for _,s in sim.colliders do
            penetration=math.max(penetration,s.radius-(p.x-s.center).Magnitude)
        end
    end
    return {steps=sim.steps,points=#sim.points,links=#sim.links,displacement=motion,pinDrift=drift,
        penetration=penetration,meanX=center.X/math.max(1,#sim.points)}
end
