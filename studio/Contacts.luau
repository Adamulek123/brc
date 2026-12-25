-- Narrow phase in normalized scene space. Static v1 packets have only spheres.
local function collisionShapes(scene)
    local shapes={}
    for _,source in scene.obstacles or {} do
        local keys={}
        for i,k in source.keys do
            keys[i]={frame=CFrame.new(k[1],k[2],k[3],k[5],k[6],k[7],k[4]),
                half=Vector3.new(k[8],k[9],k[10])}
        end
        local rigid=true
        for _,k in keys do
            if (k.half-keys[1].half).Magnitude>1e-5 then rigid=false end
        end
        table.insert(shapes,{name=source.name,box=source.shape=="box",keys=keys,rigid=rigid,
            frame=keys[1].frame,half=keys[1].half,previous=keys[1].frame})
    end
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
    if depth.X<=depth.Y and depth.X<=depth.Z then return depth.X,Vector3.xAxis*(d.X<0 and -1 or 1) end
    if depth.Y<=depth.Z then return depth.Y,Vector3.yAxis*(d.Y<0 and -1 or 1) end
    return depth.Z,Vector3.zAxis*(d.Z<0 and -1 or 1)
end

local function sphereCorrection(s,p,sweep)
    local radius=s.half.X+0.012
    local d=p.x-s.frame.Position
    if sweep then
        -- Relative segment vs sphere. Keep a fast moving sphere from passing
        -- through a stationary vertex between two solver steps.
        local start=p.old-s.previous.Position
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

local function boxCorrection(s,p,sweep)
    local h=s.half+Vector3.one*0.012
    local d=s.frame:PointToObjectSpace(p.x)
    if sweep then
        local start=s.previous:PointToObjectSpace(p.old)
        local v=d-start
        local enter,leave,normal=0,1,nil
        -- Segment in the moving box's local frame, linear between endpoints.
        for _,axis in {Vector3.xAxis,Vector3.yAxis,Vector3.zAxis} do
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
        if normal then return s.frame:VectorToWorldSpace(normal*(-normal:Dot(v)*(1-enter))) end
    end
    local depth,normal=boxDepth(d,h)
    if depth>0 then return s.frame:VectorToWorldSpace(normal*depth) end
end

-- Amortize one scan across a list of primitives. Include pinned vertices:
-- a face spanning an obstacle can move even if its nearest vertex is pinned.
local function clothBounds(sim,shapes,sweep)
    if #shapes<4 or #sim.points==0 then return end
    local lo,hi=sim.points[1].x,sim.points[1].x
    for _,p in sim.points do
        lo,hi=lo:Min(p.x),hi:Max(p.x)
        if sweep then lo,hi=lo:Min(p.old),hi:Max(p.old) end
    end
    return lo,hi
end

local function localBounds(frame,center,half)
    local d=frame:PointToObjectSpace(center)
    local inv=frame:Inverse()
    local r=inv.XVector:Abs()*half.X+inv.YVector:Abs()*half.Y+inv.ZVector:Abs()*half.Z
    return d-r,d+r
end

local function separated(s,lo,hi,sweep,faces)
    local scale=math.max(1,lo.Magnitude,hi.Magnitude,s.frame.Position.Magnitude)
    if sweep then scale=math.max(scale,s.previous.Position.Magnitude) end
    -- Cover both skins and transform roundoff. In the sphere quadratic,
    -- cancellation near tangency can lose precision of order sqrt(epsilon).
    local margin=0.012+scale*(sweep and not s.box and 0.004 or 1e-5)
    local h
    if s.box or faces then
        h=s.half+Vector3.one*margin
        -- Box sweeps interpolate in local space. A rotating box can hit even
        -- when both world-space poses are far away from the entire cloth.
        local center,half=(lo+hi)*0.5,(hi-lo)*0.5
        lo,hi=localBounds(s.frame,center,half)
        if sweep then
            local a,b=localBounds(s.previous,center,half)
            lo,hi=lo:Min(a),hi:Max(b)
        end
    else
        h=Vector3.one*(s.half.X+margin)
        local a,b=s.frame.Position,s.frame.Position
        if sweep then a,b=a:Min(s.previous.Position),b:Max(s.previous.Position) end
        lo,hi=lo-b,hi-a
    end
    return lo.X>h.X or lo.Y>h.Y or lo.Z>h.Z or hi.X< -h.X or hi.Y< -h.Y or hi.Z< -h.Z
end

-- Two consecutive candidates suggest a dense list. Drop the bounds for
-- the rest of this pass instead of maintaining them through many contacts.
local function collide(sim,shapes,sweep)
    local lo,hi=clothBounds(sim,shapes,sweep)
    local last=-1
    for i,s in shapes do
        if lo then
            if separated(s,lo,hi,sweep,false) then continue end
            if last==i-1 then lo=nil end
            last=i
        end
        local correction=s.box and boxCorrection or sphereCorrection
        for _,p in sim.points do
            if p.pin==1 then continue end
            local delta=correction(s,p,sweep)
            if delta then
                p.x+=delta
                -- Later shapes see the corrected positions in list order.
                if lo then lo,hi=lo:Min(p.x),hi:Max(p.x) end
                sim.contacts+=1
            end
        end
    end
end

local function penetration(p,shapes)
    local maximum=0
    for _,s in shapes do
        local depth
        if s.box then depth=boxDepth(s.frame:PointToObjectSpace(p.x),s.half)
        else depth=s.half.X-(p.x-s.frame.Position).Magnitude end
        maximum=math.max(maximum,depth)
    end
    return maximum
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

local axes={Vector3.xAxis,Vector3.yAxis,Vector3.zAxis}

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

local function collideFaces(sim,shapes)
    local lower,upper=clothBounds(sim,shapes,false)
    local last=-1
    for i,s in shapes do
        if lower then
            if separated(s,lower,upper,false,true) then continue end
            if last==i-1 then lower=nil end
            last=i
        end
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
                if d.Magnitude>=h.X or d.Magnitude<1e-8 then continue end
                normal,extent=d.Unit,h.X
            end
            for _,p in face do
                local gap=extent-p.localX:Dot(normal)
                if p.pin<1 and gap>0 then
                    p.localX+=normal*gap
                    p.x=s.frame:PointToWorldSpace(p.localX)
                    if lower then lower,upper=lower:Min(p.x),upper:Max(p.x) end
                    sim.faceContacts+=1
                end
            end
        end
    end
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
            -- Bound grid traversal for an unusually stretched triangle.
            for _,p in sim.points do separate(sim,p,a,b,c,u,v,n,old) end
            continue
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
