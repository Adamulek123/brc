-- From the checkout root with Lune 0.10.4: lune run scripts/test_obstacle_keys.luau
local fs=require("@lune/fs")
local luau=require("@lune/luau")
local r=require("@lune/roblox")
local V,C=r.Vector3,r.CFrame
local mount,move,setObstacles=luau.load("local Vector3,CFrame=...\n"
    ..fs.readFile("studio/Contacts.luau").."\n"..fs.readFile("studio/Dynamics.luau")
    .."\nreturn clothState,moveShapes,setObstacles")(V,C)

local function key(x,h)
    return {x,0,0,1,0,0,0,h,h,h}
end
local function packet()
    return {obstacles={
        {name="box",shape="box",keys={key(1,1),key(5,1)}},
        {name="ball",shape="sphere",keys={key(2,1),key(6,3)}},
        {name="static",shape="box",keys={key(7,1)}},
    }}
end
local function solver(scene)
    local tracks={}
    for i,source in scene.obstacles do tracks[i]={source={name=source.name}} end
    local sim=mount(scene,tracks,1,{})
    assert(tracks[1].collider==sim.colliders[1])
    assert(not tracks[2].collider and not tracks[3].collider)
    return sim
end

local scene=packet()
local a=solver(scene)
move(a,1,2,0.5,true)
move(a,1,2,1,false)
setObstacles(a,C.new(),{{frame=C.new(),radius=1}})
local b=solver(scene)
assert(a.colliders~=b.colliders and #b.extra==0)
for i,s in a.colliders do
    local other=b.colliders[i]
    assert(s~=other and s.keys==other.keys,"share only the converted keys")
    assert(other.frame==other.keys[1].frame and other.previous==other.frame)
    assert(other.half==V.one)
end
assert(a.colliders[1].box and a.colliders[1].rigid)
assert(not a.colliders[2].box and not a.colliders[2].rigid)
move(b,1,2,0.25,true)
assert(b.colliders[1].previous.Position.X==2 and b.colliders[2].half.X==1.5)
assert(a.colliders[1].previous.Position.X==3 and a.colliders[1].frame.Position.X==5)
assert(a.colliders[2].half.X==3 and a.colliders[3].frame.Position.X==7)
assert(solver(packet()).colliders[1].keys~=a.colliders[1].keys)
assert(#mount(scene,{},1,{collisions=false}).colliders==0)

-- Disabled collisions skip conversion. A failed enabled mount must not publish any keys.
local broken=packet()
broken.obstacles[2].keys={}
assert(#mount(broken,{},1,{collisions=false}).colliders==0)
assert(not pcall(mount,broken,{},1,{}))
broken.obstacles[1].keys[1][1]=9
broken.obstacles[2].keys={key(2,1),key(6,3)}
local fixed=solver(broken)
assert(fixed.colliders[1].frame.Position.X==9)
assert(solver(broken).colliders[1].keys==fixed.colliders[1].keys)

local legacy={colliders={{1,2,3,4}}}
local sphere=mount(legacy,{},1,{}).colliders[1]
legacy.obstacles={}
local again=mount(legacy,{},1,{}).colliders[1]
assert(sphere~=again and sphere.frame.Position==V.new(1,2,3))
assert(again.previous==sphere.frame and again.half==V.one*4 and not again.keys)
print("Obstacle key sharing, solver isolation, retry and legacy spheres passed")
