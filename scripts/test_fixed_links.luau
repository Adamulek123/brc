-- From the checkout root: lune run scripts/test_fixed_links.luau
local fs=require("@lune/fs")
local r=require("@lune/roblox")
local V=r.Vector3
local make,step,stats=require("@lune/luau").load(table.concat({
    "local Vector3,CFrame=...",
    fs.readFile("studio/SurfaceContacts.luau"),
    fs.readFile("studio/Contacts.luau"),
    fs.readFile("studio/Dynamics.luau"),
    "return clothState,stepCloth,clothStats",
},"\n"))(V,r.CFrame)

local scene={colliders={}}
local function track(positions,pins,indices)
    local vertices,cloth={},{}
    for i,pin in pins do
        vertices[i-1]={id=i,offset=i,normal=i}
        cloth[i]={i,pin}
    end
    local mesh={positions={},normals={}}
    function mesh:GetPosition(id) return positions[id] end
    function mesh:SetPosition(id,x) self.positions[id]=x end
    function mesh:SetNormal(id,n) self.normals[id]=n end
    return {source={name="cloth",cloth=cloth,levels={indices}},pieces={{vertices=vertices,mesh=mesh}}}
end

local function noop() end
local empty=make(scene,{},1,{})
assert(stats(empty).links==0)
local quad={V.zero,V.xAxis,V.xAxis+V.zAxis,V.zAxis}
local faces={0,1,2,0,2,3}
local function check(pins,active,bends)
    local t=track(quad,pins,faces)
    local sim=make(scene,{t},1,{selfCollision=true})
    -- The shared diagonal is structural. Its opposite vertices form the bend link.
    assert(#sim.edges==5 and #sim.links==active and stats(sim).links==6)
    local count=0
    for _,link in sim.links do
        assert(link[1].pin<1 or link[2].pin<1)
        if link[4]==0.12 then count+=1 end
    end
    assert(count==bends)
    local shift=V.new(0,0.25,0)
    step(sim,1/60,function()
        for _,pin in t.pins do pin.point.target=quad[pin.offset]+shift end
    end)
    local mesh=t.pieces[1].mesh
    for i,pin in pins do
        assert(mesh.positions[i] and mesh.normals[i])
        if pin==1 then assert(mesh.positions[i]==quad[i]+shift) end
    end
    assert(stats(sim).links==6 and stats(sim).pinDrift==0)
end

-- A failed second track must not leave the first track's link count in a retry.
local fixed=track(quad,{1,1,1,1},faces)
local bad=track(quad,{1,1,1,1},faces)
bad.source.name="bad"
bad.pieces[1].mesh.GetPosition=function() error("failed mesh read") end
local ok,err=pcall(make,scene,{fixed,bad},1,{})
assert(not ok and string.find(err,"failed mesh read"))
assert(stats(make(scene,{fixed},1,{})).links==6)

check({0,0,0,0},6,1)
check({1,1,0,0},5,1)
check({1,1,1,254/255},3,1)
check({1,1,0,1},3,0)
check({1,1,1,1},0,0)

-- A fixed triangle must still repel both a nearby vertex and a crossing edge.
local function contact(first)
    local t=track({V.new(1.2,0.01,-2),V.zero,V.xAxis,V.zAxis,first,V.new(0.015,0.01,1.2)},
        {0,1,1,1,0,0},{1,2,3,4,5,0})
    local sim=make(scene,{t},1,{selfCollision=true,thickness=0.04})
    assert(#sim.links==3 and #sim.edges==6)
    step(sim,1/60,noop)
    return stats(sim)
end
assert(contact(V.new(0.2,0.01,0.2)).selfContacts>0)
assert(contact(V.new(0.015,0.01,-0.015)).edgeContacts>0)
print("Fixed cloth links passed")
