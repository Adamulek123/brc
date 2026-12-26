local fs=require("@lune/fs")
local V=require("@lune/roblox").Vector3
local collide,visits=require("@lune/luau").load(table.concat({
    "local Vector3=...",
    fs.readFile("studio/Contacts.luau"),
    [[
    local visits={}
    local resolve=separate
    separate=function(sim,p,...)
        table.insert(visits,p)
        resolve(sim,p,...)
    end
    return selfCollide,visits
    ]],
},"\n"))(V)

local group,other={distance=4},{distance=4}
local points={}
local function point(x,y,z,owner)
    local v=V.new(x,y,z)
    local p={x=v,old=v,pin=1,group=owner,near={}}
    p.near[p]=true
    table.insert(points,p)
    return p
end

local a=point(-1.25,-1.25,-1.25,group)
local b=point(-.25,-1.25,-1.25,group)
local c=point(-1.25,-.25,-1.25,group)
local moving=point(-1.125,-1.125,-1.125,group)
moving.pin=0
-- Same hash as a and moving, despite its distant Z coordinate.
local alias=point(-2,-3,4094,other)
local high=point(3,2,2,other)
local low=point(-6,-6,-6,other)
point(-2,5,-2,other)
point(-2,-2,4,other)
point(-2,-2,-2,nil)

local misses=0
local grid=setmetatable({},{__index=function() misses+=1 end})
local sim={points=points,faces={{a,b,c},{a,b,c}},cell=1,grid=grid,selfContacts=0}
local function check()
    table.clear(visits)
    misses=0
    moving.x=moving.old
    sim.selfContacts=0
    collide(sim)
    -- Both queries use the initial grid, even after the first correction.
    local expected={low,alias,moving,a,c,b,high}
    assert(#visits==2*#expected)
    for i,p in visits do assert(p==expected[(i-1)%#expected+1]) end
    assert(sim.selfContacts==1 and moving.x==V.new(-1.125,-1.125,2.75))
end
check()
assert(misses<=#points,"wide sparse query probed empty cells")

-- Fill the hash range outside the Y bounds to force direct traversal.
for i=1,257 do point(-2,100+i,-2,other) end
check()
assert(misses>1000)
