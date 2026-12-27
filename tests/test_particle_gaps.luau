local fixture = require("./particle_fixture")
local player, check = fixture.player, fixture.check
local samples = fixture.samples()
local left, target = samples.left, samples.target

check({{"a","b","u","v"},{"b","c","v","w"},{"b","c","v","w"},{"c","d","w","x"},{}})
check({{1,2,3},{3,2,2},{false,3,2},{2,3}})
check({{"a","b"},{"b","a","a"},{"a","b"},{"b","a"}})

-- A missing interior particle breaks both adjacent shifts. The next interval
-- must still match by slot, even across arbitrary jumps and a second mount.
local function row(x)
    return {{"a",1,0,0,0.25},target(x),{"b",3,0,0,0.25}}
end
local gap = player({row(2),{{"a",1,0,0,0.25},{"b",3,0,0,0.25}},row(6),row(10),{}})
local first = gap("new")
local second = gap("new")
first("seek",2.5)
assert(first("model").parts[2].Position.X==8)
second("seek",0.5)
assert(second("model").parts[2].Position.X==2)
assert(samples.reads==3,"gap or recovered interval read source IDs at seek")
first("clear")
second("clear")

-- The largest encodable slot is valid. Wider targets must not wrap to zero.
for _,width in {65535,65536} do
    local wide = table.create(width,{"other",3,0,0,0.25})
    wide[width] = {"__index",8,0,0,0.25}
    local make = player({left,wide,{}})
    local h = make("new")
    h("seek",0.5)
    assert(h("model").parts[1].Position.X==5)
    h("clear")
end
print("Particle gap checks passed")
