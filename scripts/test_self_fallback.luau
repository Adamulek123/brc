-- From the checkout root: lune run scripts/test_self_fallback.luau
local fs=require("@lune/fs")
local r=require("@lune/roblox")
local V=r.Vector3
local make,collide,visits=require("@lune/luau").load(table.concat({
    "local Vector3,CFrame=...",
    fs.readFile("studio/Contacts.luau"),
    fs.readFile("studio/Dynamics.luau"),
    [[
    local visits={}
    local resolve=separate
    separate=function(sim,p,...)
        table.insert(visits,p)
        resolve(sim,p,...)
    end
    return clothState,selfCollide,visits
    ]],
},"\n"))(V,r.CFrame)

local positions={V.zero,V.xAxis,V.yAxis,V.new(.2,.2,.01),V.new(.3,.3,.02)}
local function track(name,ids,indices,distance)
    local vertices,cloth={},{}
    for i,id in ids do
        vertices[i-1]={id=id}
        cloth[i]={id,0}
    end
    local mesh={GetPosition=function(_,id) return positions[id] end}
    return {source={name=name,cloth=cloth,levels={indices},self_distance=distance},
        pieces={{vertices=vertices,mesh=mesh}}}
end

-- A second material shares vertex 1 and contributes two nonadjacent points.
-- Interleave another object at the same positions and a track without self-contact.
local function run(mixed)
    local tracks={track("a",{1,2,3},{0,1,2},.04)}
    if mixed then
        table.insert(tracks,track("b",{1,2,3,4,5},{0,1,2},.04))
        table.insert(tracks,track("off",{1,2,3,4,5},{0,1,2}))
    end
    table.insert(tracks,track("a",{1,4,5},{},.04))
    local sim=make({colliders={}},tracks,1,{})
    local group=sim.faces[1][1].group
    table.clear(visits)
    collide(sim)
    assert(not group.points and #visits>0)
    if mixed then assert(#visits==20) end -- Both grid queries still visit both groups.

    sim.cell=.05 -- The unit triangle now exceeds the grid traversal limit.
    local cached
    for pass=1,3 do
        table.clear(visits)
        sim.selfContacts=0
        for _,p in sim.points do p.x=p.rest end
        collide(sim)
        if pass==1 then cached=group.points end
        assert(group.points==cached and #cached==5)
        local count=0
        for _,face in sim.faces do
            if not face[1].group then continue end
            for _,p in sim.points do
                if p.group==face[1].group then
                    count+=1
                    assert(visits[count]==p,"changed fallback order")
                end
            end
        end
        assert(#visits==count and count==(mixed and 10 or 5))
        assert(sim.selfContacts==(mixed and 4 or 2))
    end
end
run(false)
run(true)

local off=make({colliders={}},{track("off",{1,2,3},{0,1,2})},1,{})
table.clear(visits)
collide(off)
assert(#visits==0 and off.selfContacts==0)
