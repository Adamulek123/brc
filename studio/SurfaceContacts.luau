-- Segment interiors are a separate case from vertex-on-face contact. Use
-- closest line parameters and retain the side at the start of this step.
local function edgePair(sim,e,f)
    local a,b,c,d=e[1],e[2],f[1],f[2]
    if a.group~=c.group or a.near[c] or a.near[d] or b.near[c] or b.near[d] then return end
    local u,v=b.x-a.x,d.x-c.x
    local axis=u:Cross(v)
    local det=axis:Dot(axis)
    if det<1e-10 then return end
    local r=c.x-a.x
    local t,s=r:Cross(v):Dot(axis)/det,r:Cross(u):Dot(axis)/det
    if t<=0 or t>=1 or s<=0 or s>=1 then return end
    local n=axis.Unit
    local before=a.old:Lerp(b.old,t)-c.old:Lerp(d.old,s)
    if before:Dot(n)<0 then n=-n end
    local depth=a.group.distance+r:Dot(n)
    if depth<=0 then return end
    local ma,mb=(1-t)*(1-a.pin),t*(1-b.pin)
    local mc,md=(1-s)*(1-c.pin),s*(1-d.pin)
    local mass=(1-t)*ma+t*mb+(1-s)*mc+s*md
    if mass<1e-6 then return end
    local shift=n*(depth/mass)
    a.x+=shift*ma
    b.x+=shift*mb
    c.x-=shift*mc
    d.x-=shift*md
    sim.edgeContacts+=1
end

-- Bin swept edge bounds in three dimensions.
-- Reuse the buckets and visit each pair once, including oversized segments.
local function edgeContacts(sim)
    local edges=sim.edges
    if #edges==0 then return end
    local cell=sim.cell
    local grid=sim.edgeGrid
    local buckets=sim.buckets
    local long=sim.long
    -- clothState fixes edge order and group ownership. Only split at
    -- boundaries if each group occurs in one contiguous run.
    local starts=sim.edgeStarts
    if not starts then
        starts={}
        local seen,bySize={},{}
        local first=1
        while first<=#edges do
            local group=edges[first][1].group
            if seen[group] then starts={} break end
            seen[group]=true
            local last=first
            while last<#edges and edges[last+1][1].group==group do last+=1 end
            -- Share scratch only between equally sized runs. A large grid
            -- should not have to be cleared for every small panel.
            local size=last-first+1
            if first==1 then
                bySize[size]={grid=grid,buckets=buckets}
            else
                local pool=bySize[size] or {grid={},buckets={}}
                bySize[size]=pool
                starts[first]=pool
            end
            first=last+1
        end
        sim.edgeStarts=starts
    end
    local first,firstLong=1,1
    table.clear(grid)
    table.clear(long)
    local used=0
    local function test(e,f)
        local lo,hi=e.lo,e.hi
        if f.hi.X>=lo.X and f.lo.X<=hi.X and f.hi.Y>=lo.Y and f.lo.Y<=hi.Y and
            f.hi.Z>=lo.Z and f.lo.Z<=hi.Z then edgePair(sim,e,f) end
    end
    for i,e in edges do
        local a,b=e[1],e[2]
        local pool=starts[i]
        if pool then
            grid,buckets,used=pool.grid,pool.buckets,0
            table.clear(grid)
            first,firstLong=i,#long+1
        end
        local pad=Vector3.one*(a.group.distance*.5)
        local lo=a.x:Min(a.old,b.x,b.old)-pad
        local hi=a.x:Max(a.old,b.x,b.old)+pad
        e.lo,e.hi=lo,hi
        e.seen=nil
        local x,y,z=math.floor(lo.X/cell),math.floor(lo.Y/cell),math.floor(lo.Z/cell)
        local u,v,w=math.floor(hi.X/cell),math.floor(hi.Y/cell),math.floor(hi.Z/cell)
        if (u-x+1)*(v-y+1)*(w-z+1)>64 then
            for j=first,i-1 do test(e,edges[j]) end
            table.insert(long,e)
            continue
        end
        for j=firstLong,#long do test(e,long[j]) end
        for j=x,u do
            for k=y,v do
                local row=j*16777216+k*4096
                for l=z,w do
                    local key=row+l
                    local bucket=grid[key]
                    if not bucket then
                        used+=1
                        bucket=buckets[used]
                        if bucket then table.clear(bucket) else bucket={} buckets[used]=bucket end
                        grid[key]=bucket
                    end
                    for _,f in bucket do
                        if f.seen~=e then
                            f.seen=e
                            test(e,f)
                        end
                    end
                    table.insert(bucket,e)
                end
            end
        end
    end
end

-- Build once at the selected LOD, refit swept bounds when a pose changes.
-- Leaves reference the same decoded corners as the rendered triangles.
local function surfaceTree(faces)
    if #faces==1 then return {face=faces[1]} end
    local lo,hi=faces[1].center,faces[1].center
    for _,f in faces do lo,hi=lo:Min(f.center),hi:Max(f.center) end
    local size=hi-lo
    local axis=size.X>=size.Y and "X" or "Y"
    if size.Z>math.max(size.X,size.Y) then axis="Z" end
    table.sort(faces,function(a,b) return a.center[axis]<b.center[axis] end)
    local mid=math.floor(#faces/2)
    return {left=surfaceTree(table.move(faces,1,mid,1,{})),
        right=surfaceTree(table.move(faces,mid+1,#faces,1,{}))}
end

local function refit(node)
    local f=node.face
    if f then
        local a,b,c=f[1],f[2],f[3]
        node.lo=a.x:Min(b.x,c.x,a.old,b.old,c.old)
        node.hi=a.x:Max(b.x,c.x,a.old,b.old,c.old)
        f.u,f.v=b.x-a.x,c.x-a.x
        local n=f.u:Cross(f.v)
        f.n=n.Magnitude>1e-8 and n.Unit or nil
        f.inv=f.n and 1/n.Magnitude
    else
        local a,b=node.left,node.right
        refit(a)
        refit(b)
        node.lo,node.hi=a.lo:Min(b.lo),a.hi:Max(b.hi)
    end
end

local function addSurface(sim,track,level)
    local indices=track.source.levels[level]
    local faces,vertices={},{}
    for _,piece in track.pieces do
        for index,v in piece.vertices do
            v.x=piece.mesh:GetPosition(v.id)
            v.old=v.x
            vertices[index]=v
        end
    end
    for i=1,#indices,3 do
        local a,b,c=vertices[indices[i]],vertices[indices[i+1]],vertices[indices[i+2]]
        table.insert(faces,{a,b,c,center=(a.x+b.x+c.x)/3})
    end
    if #faces==0 then return end
    local tree=surfaceTree(faces)
    refit(tree)
    track.surface={tree=tree,vertices=vertices}
    table.insert(sim.surfaces,track.surface)
end

local function querySurface(sim,node,p,lo,hi)
    local min,max=node.lo,node.hi
    if min.X>hi.X or min.Y>hi.Y or min.Z>hi.Z or max.X<lo.X or max.Y<lo.Y or max.Z<lo.Z then return end
    local f=node.face
    if not f then
        querySurface(sim,node.left,p,lo,hi)
        querySurface(sim,node.right,p,lo,hi)
        return
    end
    if not f.n then return end
    local a,b,c=f[1],f[2],f[3]
    local r=p.x-a.x
    local y,z=r:Cross(f.v):Dot(f.n)*f.inv,f.u:Cross(r):Dot(f.n)*f.inv
    local previous=a.old*(1-y-z)+b.old*y+c.old*z
    local before=p.old-previous
    local signed=before:Dot(f.n)
    local now=r:Dot(f.n)
    local sign=signed<0 and -1 or 1
    local gap=0.012-now*sign
    if y< -1e-5 or z< -1e-5 or y+z>1.00001 then
        -- At a concave crease the end projection can miss both adjacent
        -- faces. Check where the relative sweep actually pierced the plane.
        if signed*now>=0 then return end
        local hit=r+(before-r)*(now/(now-signed))
        y,z=hit:Cross(f.v):Dot(f.n)*f.inv,f.u:Cross(hit):Dot(f.n)*f.inv
        if y< -1e-5 or z< -1e-5 or y+z>1.00001 then return end
    end
    if gap>0 then
        p.x+=f.n*(sign*gap)
        sim.meshContacts+=1
    end
end

local function collideSurfaces(sim)
    -- A point can move only in its own queries. Skip a block only if its
    -- padded sweeps miss every refitted root, before any corrections.
    local function clear(points,first,last,surfaces,pad)
        local low,high
        for i=first,last do
            local p=points[i]
            if p.pin<1 then
                local old,x=p.old,p.x
                if old~=old or x~=x then return false end
                if not low then low,high=old,old end
                low,high=low:Min(old):Min(x),high:Max(old):Max(x)
            end
        end
        if not low then return nil end
        local lo,hi=low-pad,high+pad
        for _,surface in surfaces do
            local min,max=surface.tree.lo,surface.tree.hi
            if min.X>hi.X or min.Y>hi.Y or min.Z>hi.Z or max.X<lo.X or max.Y<lo.Y or max.Z<lo.Z then continue end
            return false
        end
        return true
    end

    local pad=Vector3.one*.012
    local points,surfaces=sim.points,sim.surfaces
    for _,surface in surfaces do
        if surface.dirty then
            refit(surface.tree)
            surface.dirty=false
        end
    end
    -- Bound the wasted scan on dense cloth to one block.
    local first=1
    if #surfaces>=8 and #points>=128 then
        for i=1,#points,32 do
            local last=math.min(i+31,#points)
            local miss=clear(points,i,last,surfaces,pad)
            if miss==false then break end
            if last==#points then return end
            -- Keep array iteration for short, entirely pinned prefixes.
            if miss or last>=#points/2 then first=last+1 end
        end
    end
    for _,surface in surfaces do
        local tree=surface.tree
        if first==1 then
            for _,p in points do
                if p.pin<1 then querySurface(sim,tree,p,p.old:Min(p.x)-pad,p.old:Max(p.x)+pad) end
            end
        else
            for i=first,#points do
                local p=points[i]
                if p.pin<1 then querySurface(sim,tree,p,p.old:Min(p.x)-pad,p.old:Max(p.x)+pad) end
            end
        end
    end
end
