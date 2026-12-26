-- From the checkout root: lune run scripts/test_surface_bounds.luau
local V=require("@lune/roblox").Vector3
local collide,visits=require("@lune/luau").load(table.concat({
    "local Vector3=...",
    require("@lune/fs").readFile("studio/SurfaceContacts.luau"),
    [[
    local visits={}
    local query=querySurface
    querySurface=function(sim,node,p,...)
        table.insert(visits,p)
        query(sim,node,p,...)
    end
    return collideSurfaces,visits
    ]],
},"\n"))(V)

-- Each tree is one horizontal triangle. Both diagonal corners come first
-- so Lune's binary Vector3 Min and Max include the whole triangle.
local function plane(y)
    local face={}
    for i,x in {V.new(0,y,0),V.new(1,y,1),V.new(1,y,0)} do
        face[i]={x=x,old=x}
    end
    return {tree={face=face},dirty=true}
end

local sim={points={},surfaces={},meshContacts=0}
for i=1,8 do sim.surfaces[i]=plane(-i) end
local far=V.new(.75,2,.25)
for i=1,129 do sim.points[i]={x=far,old=far,pin=0} end
collide(sim)
assert(#visits==0 and sim.meshContacts==0)
for _,s in sim.surfaces do assert(not s.dirty) end

-- Refit a previously distant root. The first hit pushes the last point
-- into reach of the next plane, outside its initial padded sweep.
local first=sim.surfaces[1]
first.tree.face=plane(.005).tree.face
first.dirty=true
sim.surfaces[2]=plane(-.016)
local p=sim.points[129]
local origin=V.new(.75,0,.25)
p.pin,p.old,p.x=.5,origin,origin
sim.points[1]={pin=1,x=origin,old=origin}
collide(sim)
assert(not first.dirty and #visits==8 and sim.meshContacts==2)
for _,point in visits do assert(point==p) end
assert(math.abs(p.x.Y+.004)<1e-6 and p.old==origin and sim.points[1].x==origin)

-- A fresh pass must include old positions, even inside a previously clear block.
table.clear(visits)
p.pin=1
local q=sim.points[77]
q.old=V.new(.75,-.1,.25)
collide(sim)
assert(visits[1]==sim.points[65] and q.x.Y<0 and sim.meshContacts>2)

-- NaN must disable the skip even if later finite extrema mask the component.
for _,field in {"old","x"} do
    table.clear(visits)
    q.x,q.old=far,far
    q[field]=V.new(.75,0/0,.25)
    collide(sim)
    assert(table.find(visits,q))
end

-- A padded sweep touching the root exactly is still a candidate.
table.clear(visits)
q.x,q.old=origin,origin
sim.surfaces[1]=plane(-.012)
collide(sim)
assert(table.find(visits,q))

-- Dirty geometry must be refitted even when every point is fixed.
table.clear(visits)
for _,point in sim.points do point.pin=1 end
sim.surfaces[8]=plane(3)
collide(sim)
assert(#visits==0 and not sim.surfaces[8].dirty and sim.surfaces[8].tree.lo.Y==3)
