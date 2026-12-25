-- From the checkout root: lune run scripts/test_cloth_stats.luau
local fs=require("@lune/fs")
local luau=require("@lune/luau")
local r=require("@lune/roblox")
local V,C=r.Vector3,r.CFrame
local src="local Vector3,CFrame=...\n"
for _,name in {"SurfaceContacts","Contacts","Dynamics"} do
    src..=fs.readFile("studio/"..name..".luau").."\n"
end
local state,stats,step,move,set,boxDepth=luau.load(src..
    "return clothState,clothStats,stepCloth,moveShapes,setObstacles,boxDepth")(V,C)

-- Exhaustive reference, including pinned vertices. Use the solver's
-- box depth so the query must agree without the benefit of contact padding.
local function check(sim)
    local depth=0
    for _,shapes in {sim.colliders,sim.extra} do
        for _,p in sim.points do
            for _,s in shapes do
                local d
                if s.box then d=boxDepth(s.frame:PointToObjectSpace(p.x),s.half)
                else d=s.half.X-(p.x-s.frame.Position).Magnitude end
                depth=math.max(depth,d)
            end
        end
    end
    local result=stats(sim)
    assert(result.penetration==depth,`expected {depth}, got {result.penetration}`)
    return result
end

local function point(x)
    return {x=x,rest=x,old=x,target=x,pin=1,refs={}}
end
local sim=state({colliders={}}, {},1,{})
local far={frame=C.new(-24,-15,-6),radius=0.25}
-- Only an interior list entry can intersect. Exercise both sides of the
-- bounds threshold, negative coordinates and fallback at large translations.
for _,count in {63,64,65} do
    for _,offset in {-2^20,-128,-3,0,127.5,2^20} do
        for _,angle in {0,0.7} do
            local f=C.new(offset,-2,-1)*C.Angles(angle,-angle,angle)
            local away=f:PointToWorldSpace(V.new(-2,0,0))
            sim.points=table.create(count)
            for i=1,count do sim.points[i]=point(away) end
            for _,shape in {{frame=f,size=V.new(0.5,0.125,0.01)},{frame=f,radius=0.25}} do
                set(sim,C.identity,{far,shape,far,far})
                for _,x in {-0.251,-0.25,-0.249,0,0.249,0.25,0.251} do
                    sim.points[32].x=f:PointToWorldSpace(V.new(x,0,0))
                    local report=check(sim)
                    assert(report.minFreeY==nil)
                    if offset==0 and angle==0 then
                        assert((report.penetration>0)==(math.abs(x)<0.25))
                    end
                end
            end
        end
    end
end

-- Legacy sphere and a large external box enclosing it. Cloth stays near
-- the origin so the fallback depends only on the obstacle transform.
sim=state({colliders={{0,0,0,0.125}}}, {},1,{})
for i=1,64 do sim.points[i]=point(V.zero) end
local extras=table.create(32,far)
set(sim,C.identity,extras)
assert(check(sim).penetration==0.125)
extras[32]={frame=C.new(-2^20,0,0),size=V.new(2^21+1,2,2)}
set(sim,C.identity,extras)
assert(check(sim).penetration==0.5)

-- Seek an animated collider through a pin, then replace the external list.
sim=state({obstacles={{shape="box",keys={
    {0,4,0,1,0,0,0,0.5,0.25,0.5},{0,0,0,1,0,0,0,0.5,0.25,0.5}
}}}}, {},1,{})
for i=1,64 do sim.points[i]=point(V.new(-2,0,0)) end
sim.points[32]=point(V.zero)
set(sim,C.identity,{far,far,far})
assert(check(sim).penetration==0)
move(sim,1,2,1,true)
assert(check(sim).penetration==0.25)
local near={frame=C.identity,radius=0.5}
set(sim,C.identity,{far,near,far})
local prior=check(sim)
assert(prior.penetration==0.5)
prior.penetration=-1
assert(not pcall(set,sim,C.identity,{far,{}}))
assert(check(sim).penetration==0.5)
set(sim,C.identity,{})
assert(check(sim).penetration==0.25)
move(sim,1,2,0,true)
assert(check(sim).penetration==0)

-- A failed mesh upload still leaves the new point state visible to stats.
set(sim,C.identity,{far,near,far})
local p=sim.points[32]
p.pin=0
assert(check(sim).penetration==0.5)
local mesh={SetPosition=function() error("upload failed") end}
p.refs={{mesh,{id=1}}}
local function advance() end
local ok,err=pcall(step,sim,1/60,advance)
assert(not ok and string.find(err,"upload failed",1,true))
local failed=check(sim)
assert(failed.steps==1 and failed.penetration==0 and failed.minFreeY==p.x.Y)
mesh.SetPosition=function() end
step(sim,1/60,advance)
assert(check(sim).steps==2)
print("Cloth stats matched the exhaustive scan")
