-- From the checkout root: lune run scripts/test_obstacles.luau [trials] [baseline.luau] [compat]
-- Without a baseline, one shape per call exercises the unculled narrow phase.
local fs=require("@lune/fs")
local r=require("@lune/roblox")
local luau=require("@lune/luau")
local args=require("@lune/process").args
local V,C=r.Vector3,r.CFrame
local function loadContacts(path)
    local src=fs.readFile(path)
    if args[3]=="compat" then
        -- Lune 0.10.4 ignores c for Min/Max. Test both sides with all three vertices.
        src=src:gsub("a:Min%(b,c%),a:Max%(b,c%)","a:Min(b):Min(c),a:Max(b):Max(c)")
    end
    return luau.load("local Vector3,CFrame=...\n"..src.."\nreturn collide,collideFaces,setObstacles")(V,C)
end
local points,faces,setObstacles=loadContacts("studio/Contacts.luau")
local function singles(fn)
    return function(sim,shapes,sweep)
        for _,s in shapes do fn(sim,{s},sweep) end
    end
end
local reference,referenceFaces=singles(points),singles(faces)
if args[2] then reference,referenceFaces=loadContacts(args[2]) end

local function reset(sim)
    sim.contacts,sim.faceContacts=0,0
    for _,p in sim.points do p.x=p.rest end
end

local function compare(sim,run,minContacts)
    -- Keep the small adversarial cases eligible for the broad phase.
    -- Add pins at the last vertex without changing any face.
    local last=sim.points[#sim.points]
    while #sim.points<16 do
        table.insert(sim.points,{rest=last.rest,old=last.old or last.rest,pin=1})
    end
    reset(sim)
    run(reference,referenceFaces)
    local a,b=sim.contacts,sim.faceContacts
    assert(a+b>=minContacts,"fixture missed contact")
    for _,p in sim.points do p.expected=p.x end
    reset(sim)
    run(points,faces)
    assert(a==sim.contacts and b==sim.faceContacts,"contact counts changed")
    for _,p in sim.points do assert(p.expected==p.x,"position changed") end
end

local far={frame=C.new(20,30,40),radius=0.1}
local function crossing(old,x,first,last)
    local sim={points={{old=old,rest=x,pin=0}},extra={}}
    setObstacles(sim,C.new(),{far,first,far,far})
    setObstacles(sim,C.new(),{far,last,far,far})
    compare(sim,function(fn) fn(sim,sim.extra,true) end,1)
end
local sphere={frame=C.new(),radius=0.1}
crossing(-V.xAxis*10,V.xAxis*10,sphere,sphere)
crossing(V.zero,V.zero,{frame=C.new(10,0,0),radius=0.1},{frame=C.new(-10,0,0),radius=0.1})
-- Both endpoints outside, but the segment crosses in the rotating box's frame.
crossing(V.zero,V.zero,{frame=C.new(5,0,0),size=V.one},
    {frame=C.new(5,0,0)*C.Angles(0,math.pi,0),size=V.one})
-- Cancellation in the swept sphere discriminant can register a grazing contact.
local tiny={frame=C.new(),radius=0.0001}
crossing(V.new(-120,0.021,0),V.new(120,0.021,0),tiny,tiny)
crossing(V.new(-10000,1,0),V.new(10000,1,0),sphere,sphere)
-- Extreme translations and shape extents should take the direct path.
local center=V.new(2^20,0,0)
local translated={frame=C.new(center),size=V.one}
crossing(center-V.xAxis*8,center+V.xAxis*8,translated,translated)
crossing(V.zero,V.zero,{frame=C.new(10000,0,0),radius=0.5},{frame=C.new(-10000,0,0),radius=0.5})
local thin={frame=C.new(0,0.011,0),size=V.new(2000,1e-6,1)}
crossing(V.zero,V.zero,thin,thin)

-- A swept hit can end outside the padded shape. Later solver passes
-- must ignore the old position, even for partially pinned vertices.
for _,shape in {{frame=C.new(),size=V.one},{frame=C.new(),radius=0.5}} do
    local edge=(V.one*0.5+V.one*0.012).X
    local crossingPoint={old=-V.xAxis*2,rest=V.xAxis*2,pin=0.5}
    local pinned={old=V.zero,rest=V.zero,pin=1}
    local miss={old=V.new(-2,edge+0.001,0),rest=V.new(2,edge+0.001,0),pin=0}
    local sim={points={crossingPoint,pinned,miss},extra={}}
    setObstacles(sim,C.new(),{shape})
    for _,sweep in {false,true} do
        reset(sim)
        points(sim,sim.extra,sweep)
        assert(sim.contacts==(sweep and 1 or 0))
        local expected=sweep and -V.xAxis*edge or crossingPoint.rest
        assert((crossingPoint.x-expected).Magnitude<1e-6)
        assert(pinned.x==pinned.rest and miss.x==miss.rest)
    end
end

-- A static box boundary is a miss. An interior tie still projects along X.
local boundary=V.one*0.5+V.one*0.012
local box={points={{x=boundary,pin=0},{x=V.zero,pin=0}},extra={},contacts=0}
setObstacles(box,C.new(),{{frame=C.new(),size=V.one}})
points(box,box.extra,false)
assert(box.contacts==1 and box.points[1].x==boundary and box.points[2].x==V.xAxis*boundary.X)

-- Only the first sphere overlaps initially. For faces only the pinned end
-- reaches its center, but the free edge moves into the second sphere.
local chain={points={{rest=V.new(0,0.1,0),pin=0}},extra={}}
setObstacles(chain,C.new(),{{frame=C.new(),radius=0.5},far,{frame=C.new(0,0.6,0),radius=0.2},far})
compare(chain,function(fn) fn(chain,chain.extra,false) end,2)
chain.points={{rest=V.new(0,0.1,0),pin=1},{rest=V.new(2,0.1,-1),pin=0},{rest=V.new(2,0.1,1),pin=0}}
chain.faces={table.clone(chain.points)}
setObstacles(chain,C.new(),{{frame=C.new(0.25,0,0),radius=0.5},far,{frame=C.new(1.9,0.6,0),radius=0.2},far})
compare(chain,function(_,fn) fn(chain,chain.extra) end,3)

-- A sphere pushes right into a box, which pushes left into another sphere.
-- The third candidate switches the rest of the list to direct traversal.
local x=V.new(0.1,0,0)
local mixed={points={{rest=x,old=x,pin=0}},extra={}}
setObstacles(mixed,C.new(),{far,{frame=C.new(),radius=0.5},
    {frame=C.new(0.6,0,0),size=V.one*0.4},far,{frame=C.new(0.31,0,0),radius=0.09},
    {frame=C.new(0.4,0,0),size=V.one*0.2},far})
compare(mixed,function(fn) fn(mixed,mixed.extra,false) end,4)
compare(mixed,function(fn) fn(mixed,mixed.extra,true) end,3)

local function grid(active)
    local sim={points={},faces={},extra={}}
    local p=sim.points
    for j=0,14 do
        for i=0,14 do
            local x=V.new(-1.4+2.8*j/14,0.6,-1.05+2.1*i/14)
            table.insert(p,{rest=x,old=x+V.new(0,0.00333,0),pin=j==0 and 1 or 0})
            if i*j>0 then
                local k=#p
                table.insert(sim.faces,{p[k-16],p[k-15],p[k]})
                table.insert(sim.faces,{p[k-16],p[k],p[k-1]})
            end
        end
    end
    for step=-1,0 do
        local list={}
        for i=1,32 do
            local box=i%2==0
            local x,z=((i-1)%8-3.5)*0.34,(math.floor((i-1)/8)-1.5)*0.48
            local y=i<=active and (box and 0.51 or 0.34) or -0.55
            local f=C.new(x+step*0.01,y+step*0.015,z)*C.Angles(0,0,box and 0.27+step*0.01 or 0)
            list[i]=box and {frame=f,size=V.new(1.3,0.36,1.54)} or {frame=f,radius=0.53}
        end
        setObstacles(sim,C.new(),list)
    end
    return sim
end
for _,active in {0,1,2,32} do
    local sim=grid(active)
    local function run(fn,faceFn)
        local t=os.clock()
        for i=1,5 do fn(sim,sim.extra,i==1) end
        faceFn(sim,sim.extra)
        return (os.clock()-t)*1000
    end
    compare(sim,run,active>0 and 1 or 0)
    if active==0 then assert(sim.contacts+sim.faceContacts==0) end
    print("active",active,sim.contacts,sim.faceContacts)
    local base,candidate,ratio={},{},{}
    for i=1,tonumber(args[1]) or 0 do
        reset(sim)
        if i%2==1 then base[i]=run(reference,referenceFaces) else candidate[i]=run(points,faces) end
        reset(sim)
        if i%2==0 then base[i]=run(reference,referenceFaces) else candidate[i]=run(points,faces) end
        ratio[i]=base[i]/candidate[i]
        print(i,base[i],candidate[i],ratio[i])
    end
    local function median(values)
        table.sort(values)
        return (values[math.ceil(#values/2)]+values[math.floor(#values/2)+1])/2
    end
    if #base>0 then print("median (base ms, candidate ms, paired speedup)",median(base),median(candidate),median(ratio)) end
end
