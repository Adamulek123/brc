-- Narrow phase in normalized scene space. Static v1 packets have only spheres.
-- Decoded obstacles are immutable. Only live solvers keep their private key data alive.
local obstacleKeys=setmetatable({}, {__mode="kv"})
local function collisionShapes(scene)
    local shapes={}
    local cached=obstacleKeys[scene]
    local shared=cached or {}
    for i,source in scene.obstacles or {} do
        if not cached then
            local keys=if type(source.keys)=="table" then table.create(#source.keys) else {}
            for j,k in source.keys do
                keys[j]={frame=CFrame.new(k[1],k[2],k[3],k[5],k[6],k[7],k[4]),
                    half=Vector3.new(k[8],k[9],k[10])}
            end
            local rigid=true
            for _,k in keys do
                if (k.half-keys[1].half).Magnitude>1e-5 then rigid=false end
            end
            shared[i]=table.freeze({keys=table.freeze(keys),rigid=rigid})
        end
        local keys=shared[i].keys
        table.insert(shapes,{name=source.name,box=source.shape=="box",keys=keys,rigid=shared[i].rigid,
            frame=keys[1].frame,half=keys[1].half,previous=keys[1].frame,shared=shared})
    end
    -- Publish only after every obstacle converted successfully.
    if not cached and #shapes>0 then obstacleKeys[scene]=table.freeze(shared) end
    if #shapes==0 then
        for _,k in scene.colliders do
            local frame=CFrame.new(k[1],k[2],k[3])
            table.insert(shapes,{frame=frame,previous=frame,half=Vector3.one*k[4]})
        end
    end
    return shapes
end

local function moveShapes(sim,a,b,t,teleport)
    for _,s in sim.colliders do
        if s.keys and #s.keys>1 then
            local left,right=s.keys[a],s.keys[b]
            s.frame=left.frame:Lerp(right.frame,t)
            s.half=left.half:Lerp(right.half,t)
            if teleport then s.previous=s.frame end
        end
    end
end

-- Extra world-space primitives can follow gameplay objects without exporting them.
local function setObstacles(sim,pivot,list)
    assert(type(list)=="table" and #list<=32,"Expected up to 32 primitives")
    local extra={}
    for i=1,#list do
        local item=list[i]
        assert(typeof(item.frame)=="CFrame","Expected world CFrame")
        local frame=pivot:ToObjectSpace(item.frame)
        local box=item.size~=nil
        assert((box and typeof(item.size)=="Vector3" and not item.radius)
            or (not box and type(item.radius)=="number"),"Supply size or radius")
        local half=box and item.size*0.5 or Vector3.one*item.radius
        assert(math.min(half.X,half.Y,half.Z)>0 and half.Magnitude<math.huge,"Invalid obstacle size")
        local last=sim.extra[i]
        extra[i]={box=box,frame=frame,half=half,previous=last and last.previous or frame}
    end
    sim.extra=extra
end

local function boxDepth(d,h)
    local depth=h-d:Abs()
    -- Both callers only use positive depth. Avoid building a normal on misses.
    if depth.X<=0 or depth.Y<=0 or depth.Z<=0 then return 0 end
    if depth.X<=depth.Y and depth.X<=depth.Z then return depth.X,Vector3.xAxis*(d.X<0 and -1 or 1) end
    if depth.Y<=depth.Z then return depth.Y,Vector3.yAxis*(d.Y<0 and -1 or 1) end
    return depth.Z,Vector3.zAxis*(d.Z<0 and -1 or 1)
end

local function sphereCorrection(p,center,previous,radius)
    local d=p.x-center
    if previous then
        -- Relative segment vs sphere. Keep a fast moving sphere from passing
        -- through a stationary vertex between two solver steps.
        local start=p.old-previous
        local v=d-start
        local dot=start:Dot(v)
        local c=start:Dot(start)-radius*radius
        if dot<0 and c>=0 then
            local n=v:Dot(v)
            local det=dot*dot-n*c
            if det>=0 and n>1e-12 then
                local t=(-dot-math.sqrt(det))/n
                if t>=0 and t<=1 then
                    local normal=(start+v*t).Unit
                    return normal*math.max(0,radius-normal:Dot(d))
                end
            end
        end
    end
    local length=d.Magnitude
    if length<radius then return (length>1e-7 and d.Unit or Vector3.yAxis)*(radius-length) end
end

local axes={Vector3.xAxis,Vector3.yAxis,Vector3.zAxis}

local function boxCorrection(p,frame,previous,h)
    local d=frame:PointToObjectSpace(p.x)
    if previous then
        local start=previous:PointToObjectSpace(p.old)
        local v=d-start
        local enter,leave,normal=0,1,nil
        -- Segment in the moving box's local frame, linear between endpoints.
        for _,axis in axes do
            local speed=axis:Dot(v)
            local pos=axis:Dot(start)
            local extent=axis:Dot(h)
            if math.abs(speed)<1e-8 then
                if math.abs(pos)>extent then return nil end
            else
                local t1,t2=(-extent-pos)/speed,(extent-pos)/speed
                local near=math.min(t1,t2)
                if near>=enter then
                    enter=near
                    normal=axis*(speed<0 and 1 or -1)
                end
                leave=math.min(leave,math.max(t1,t2))
                if enter>leave then return nil end
            end
        end
        if normal then return frame:VectorToWorldSpace(normal*(-normal:Dot(v)*(1-enter))) end
    end
    local depth,normal=boxDepth(d,h)
    if depth>0 then return frame:VectorToWorldSpace(normal*depth) end
end

local function pointContacts(sim,s,sweep)
    -- Shape transforms and padded extents stay fixed during this pass.
    local correction,pose,extent,previous
    if s.box then
        correction,pose,extent=boxCorrection,s.frame,s.half+Vector3.one*0.012
        if sweep then previous=s.previous end
    else
        correction,pose,extent=sphereCorrection,s.frame.Position,s.half.X+0.012
        if sweep then previous=s.previous.Position end
    end
    for _,p in sim.points do
        if p.pin==1 then continue end
        local delta=correction(p,pose,previous,extent)
        if delta then
            p.x+=delta
            sim.contacts+=1
        end
    end
end

local function segment(a,b)
    local v=b-a
    return a+v*math.clamp(-a:Dot(v)/math.max(v:Dot(v),1e-15),0,1)
end

-- Closest point of triangle abc to a sphere centered on the origin.
local function closest(a,b,c)
    local u,v=b-a,c-a
    local n=u:Cross(v)
    local nn=n:Dot(n)
    if nn>1e-14 then
        local y,z=v:Cross(a):Dot(n),a:Cross(u):Dot(n)
        if y>=0 and z>=0 and y+z<=nn then return n*(a:Dot(n)/nn) end
    end
    local p,q,r=segment(a,b),segment(a,c),segment(b,c)
    if p:Dot(p)>q:Dot(q) then p=q end
    return p:Dot(p)<r:Dot(r) and p or r
end

-- Separating axes of an oriented box and a triangle. Return the shallowest
-- outward support plane in box space or nil as soon as one axis separates.
local function boxPlane(a,b,c,h)
    local minDepth,normal,extent=math.huge,nil,nil
    local function overlap(axis)
        local length=axis.Magnitude
        if length<1e-8 then return true end
        local r=h:Dot(axis:Abs())
        local x,y,z=a:Dot(axis),b:Dot(axis),c:Dot(axis)
        local pos,neg=r-math.min(x,y,z),r+math.max(x,y,z)
        if pos<=0 or neg<=0 then return false end
        local depth=math.min(pos,neg)/length
        if depth<minDepth then
            minDepth=depth
            extent=r/length
            normal=axis*(pos<neg and 1/length or -1/length)
        end
        return true
    end
    local ab,ac,bc=b-a,c-a,c-b
    if not overlap(ab:Cross(ac)) then return end
    for _,axis in axes do
        if not overlap(axis) or not overlap(axis:Cross(ab)) or
            not overlap(axis:Cross(ac)) or not overlap(axis:Cross(bc)) then return end
    end
    return normal,extent
end

local function faceContacts(sim,s)
    local h=s.half+Vector3.one*0.008
    for _,p in sim.points do p.localX=s.frame:PointToObjectSpace(p.x) end
    for _,face in sim.faces do
        local a,b,c=face[1].localX,face[2].localX,face[3].localX
        local lo,hi=a:Min(b,c),a:Max(b,c)
        if lo.X>=h.X or lo.Y>=h.Y or lo.Z>=h.Z or hi.X<=-h.X or hi.Y<=-h.Y or hi.Z<=-h.Z then continue end
        local normal,extent
        if s.box then
            normal,extent=boxPlane(a,b,c,h)
            if not normal then continue end
        else
            local d=closest(a,b,c)
            if d.Magnitude>=h.X then continue end
            if d.Magnitude<1e-8 then
                -- At the center there is no radial direction. Preserve
                -- the previous side, using winding for a coplanar start.
                d=(b-a):Cross(c-a)
                if d:Dot(d)<=1e-14 then continue end
                local x,y,z=face[1].old,face[2].old,face[3].old
                if (x-s.previous.Position):Dot((y-x):Cross(z-x))<0 then d=-d end
            end
            normal,extent=d.Unit,h.X
        end
        for _,p in face do
            local gap=extent-p.localX:Dot(normal)
            if p.pin<1 and gap>0 then
                p.localX+=normal*gap
                p.x=s.frame:PointToWorldSpace(p.localX)
                sim.faceContacts+=1
            end
        end
    end
end

-- A cheap density hint can only turn culling off. Never use these
-- sampled points or a primitive's world radius to reject a contact.
local function nearSpan(s,lo,hi)
    local p=s.frame.Position
    return (p-p:Max(lo):Min(hi)).Magnitude<=s.half.Magnitude
end

-- Limit culling to normalized scene coordinates. At this scale the 0.008
-- slack beyond the larger (0.012) skin covers hundreds of float32 ULPs.
local boundsLimit=128
local boundsSkin=0.02

local function clothBounds(sim,sweep)
    local lo,hi=sim.points[1].x,sim.points[1].x
    for _,p in sim.points do
        -- Pinned vertices still contribute to the extent of movable faces.
        lo,hi=lo:Min(p.x),hi:Max(p.x)
        if sweep then lo,hi=lo:Min(p.old),hi:Max(p.old) end
    end
    local scale=math.max(lo.Magnitude,hi.Magnitude)
    if not (scale<=boundsLimit) then return end
    return {lo=lo,hi=hi,scale=scale,corners={
        lo,hi,Vector3.new(lo.X,lo.Y,hi.Z),Vector3.new(lo.X,hi.Y,lo.Z),
        Vector3.new(hi.X,lo.Y,lo.Z),Vector3.new(hi.X,hi.Y,lo.Z),
        Vector3.new(hi.X,lo.Y,hi.Z),Vector3.new(lo.X,hi.Y,hi.Z)}}
end

-- Use exactly the narrow phase transform at the extrema of each
-- coordinate. Rotation during sweeps requires both local endpoint boxes.
local function localBounds(frame,corners)
    local lo=frame:PointToObjectSpace(corners[1])
    local hi=lo
    for i=2,8 do
        local x=frame:PointToObjectSpace(corners[i])
        lo,hi=lo:Min(x),hi:Max(x)
    end
    return lo,hi
end

local function separated(s,bounds,sweep,faces)
    local scale=math.max(bounds.scale,s.frame.Position.Magnitude)
    if sweep then scale=math.max(scale,s.previous.Position.Magnitude) end
    if not (scale<=boundsLimit and s.half.Magnitude<=boundsLimit) then return false end
    local lo,hi,h
    if s.box or faces then
        lo,hi=localBounds(s.frame,bounds.corners)
        if sweep then
            local oldLo,oldHi=localBounds(s.previous,bounds.corners)
            lo,hi=lo:Min(oldLo),hi:Max(oldHi)
            if not (lo.Magnitude<=512 and hi.Magnitude<=512) then return false end
        end
        h=s.half+Vector3.one*boundsSkin
    else
        local a,b=s.frame.Position,s.frame.Position
        if sweep then a,b=a:Min(s.previous.Position),b:Max(s.previous.Position) end
        lo,hi=bounds.lo-b,bounds.hi-a
        -- Cancellation in the swept sphere discriminant can register a
        -- hit at a miss distance of order sqrt(float epsilon) times scale.
        h=Vector3.one*(s.half.X+boundsSkin+(sweep and scale*0.01 or 0))
    end
    return lo.X>h.X or lo.Y>h.Y or lo.Z>h.Z or hi.X< -h.X or hi.Y< -h.Y or hi.Z< -h.Z
end

-- Stats never move vertices, so both lists can share one current bound.
local function penetration(points,shapes,bounds)
    local maximum=0
    for _,s in shapes do
        if bounds and separated(s,bounds,false,false) then continue end
        if s.box then
            local frame,h=s.frame,s.half
            for _,p in points do
                local d=h-frame:PointToObjectSpace(p.x):Abs()
                maximum=math.max(maximum,math.min(d.X,d.Y,d.Z))
            end
        else
            local center,radius=s.frame.Position,s.half.X
            for _,p in points do
                maximum=math.max(maximum,radius-(p.x-center).Magnitude)
            end
        end
    end
    return maximum
end

local function primitives(sim,shapes,sweep,resolve)
    local points=sim.points
    local bounds
    -- Projecting eight corners at each sweep endpoint needs enough points
    -- and shapes to amortize the work. Sample the list before a full scan.
    if #shapes>=4 and #points>=16 then
        local a,b=points[1].x,points[#points].x
        local lo,hi=a:Min(b),a:Max(b)
        if not (nearSpan(shapes[1],lo,hi) and nearSpan(shapes[#shapes],lo,hi)
            and nearSpan(shapes[math.ceil(#shapes/2)],lo,hi)) then
            bounds=clothBounds(sim,sweep)
        end
    end
    -- Any narrow phase may move the cloth. Rebuild before testing another
    -- shape, switching to direct traversal after at most three scans.
    local candidates=0
    for i,s in shapes do
        if not bounds then
            resolve(sim,s,sweep)
        elseif not separated(s,bounds,sweep,resolve==faceContacts) then
            resolve(sim,s,sweep)
            candidates+=1
            bounds=candidates<=2 and i<#shapes and clothBounds(sim,sweep)
        end
    end
end

local function collide(sim,shapes,sweep)
    primitives(sim,shapes,sweep,pointContacts)
end

local function collideFaces(sim,shapes)
    primitives(sim,shapes,false,faceContacts)
end

-- Vertex vs nonadjacent triangle. Retain the previous side at a crossing and
-- distribute the separation by inverse mass and barycentric coordinates.
local function separate(sim,p,a,b,c,u,v,normal,oldNormal)
    if p.group~=a.group or p.near[a] or p.near[b] or p.near[c] then return end
    local dx=p.x-a.x
    local side=(p.old-a.old):Dot(oldNormal)<0 and -1 or 1
    local distance=dx:Dot(normal)*side
    local gap=a.group.distance
    if distance>=gap then return end
    local inv=1/normal:Dot(u:Cross(v))
    local y,z=dx:Cross(v):Dot(normal)*inv,u:Cross(dx):Dot(normal)*inv
    local x=1-y-z
    if math.min(x,y,z)<-1e-5 then return end
    local m=1-p.pin
    local ma,mb,mc=(1-a.pin)*x,(1-b.pin)*y,(1-c.pin)*z
    local denom=m+x*ma+y*mb+z*mc
    if denom<=1e-7 then return end
    local push=normal*((gap-distance)*side/denom)
    p.x+=push*m
    a.x-=push*ma
    b.x-=push*mb
    c.x-=push*mc
    sim.selfContacts+=1
end

local function selfCollide(sim)
    if not sim.cell then return end
    local grid=sim.grid
    table.clear(grid)
    local cell=sim.cell
    local reach=0
    for _,p in sim.points do
        if not p.group then continue end
        local coord=p.x/cell
        local key=math.floor(coord.X)*16777216+math.floor(coord.Y)*4096+math.floor(coord.Z)
        p.nextPoint=grid[key]
        grid[key]=p
        reach=math.max(reach,(p.x-p.old).Magnitude)
    end
    local keys
    local wide=0
    for _,face in sim.faces do
        local a,b,c=face[1],face[2],face[3]
        if not a.group then continue end
        local u,v=b.x-a.x,c.x-a.x
        local n=u:Cross(v)
        if n.Magnitude<1e-9 then continue end
        n=n.Unit
        local old=(b.old-a.old):Cross(c.old-a.old)
        local pad=Vector3.one*math.max(a.group.distance,reach*2)
        local lo=(a.x:Min(b.x,c.x)-pad)/cell
        local hi=(a.x:Max(b.x,c.x)+pad)/cell
        local size=hi-lo
        if size.X>12 or size.Y>12 or size.Z>12 then
            -- Group membership is fixed after welding. Index once on the first
            -- oversized face, preserving point order for in-place corrections.
            if not a.group.points then
                for _,p in sim.points do
                    local group=p.group
                    if group then
                        group.points=group.points or {}
                        table.insert(group.points,p)
                    end
                end
            end
            for _,p in a.group.points do separate(sim,p,a,b,c,u,v,n,old) end
            continue
        end
        -- These boxes probe at least 729 cells. Amortize sorting the grid
        -- over enough wide queries, and keep packed keys below 2^53.
        local large=size.X>=8 and size.Y>=8 and size.Z>=8 and lo.Magnitude<2^28
        if large and not keys then
            wide+=1
            if wide*256>=#sim.points then
                keys={}
                for key in grid do table.insert(keys,key) end
                table.sort(keys)
            end
        end
        if large and keys then
            -- Sorted hashes preserve aliases and bucket order.
            -- Each span is below 4096. The key range bounds X and the
            -- low two base-4096 digits of the offset test Z and Y.
            local x,y,z=math.floor(lo.X),math.floor(lo.Y),math.floor(lo.Z)
            local first=x*16777216+y*4096+z
            local dy,dz=math.floor(hi.Y)-y,math.floor(hi.Z)-z
            local last=math.floor(hi.X)*16777216+math.floor(hi.Y)*4096+math.floor(hi.Z)
            local left,right=1,#keys+1
            while left<right do
                local mid=math.floor((left+right)/2)
                if keys[mid]<first then left=mid+1 else right=mid end
            end
            -- A dense slice can cost more to scan than to probe directly.
            if not keys[left+256] or keys[left+256]>last then
                for i=left,#keys do
                    local key=keys[i]
                    if key>last then break end
                    local d=key-first
                    if d%4096>dz or math.floor(d/4096)%4096>dy then continue end
                    local p=grid[key]
                    while p do
                        separate(sim,p,a,b,c,u,v,n,old)
                        p=p.nextPoint
                    end
                end
                continue
            end
        end
        for i=math.floor(lo.X),math.floor(hi.X) do
            for j=math.floor(lo.Y),math.floor(hi.Y) do
                local key=i*16777216+j*4096
                for k=math.floor(lo.Z),math.floor(hi.Z) do
                    local p=grid[key+k]
                    while p do
                        separate(sim,p,a,b,c,u,v,n,old)
                        p=p.nextPoint
                    end
                end
            end
        end
    end
end
