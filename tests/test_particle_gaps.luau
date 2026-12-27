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

-- Three misses exhaust the gap buffers. A rolling tail should recover
-- without rereading source IDs on every seek.
local function window(a,b,c,d)
    return {{a,1,0,0,0.25},{b,2,0,0,0.25},{c,3,0,0,0.25},{d,4,0,0,0.25}}
end
local forward = window("a","b","c","d")
local reverse = window("d","c","b","a")
local tail = window("g","h","i","j")
tail[4] = target(8)
local nextRow = window("h","i","j","k")
nextRow[3] = target(12)
local recover = player({forward,reverse,forward,reverse,forward,window("e","f","g","h"),
    window("f","g","h","i"),tail,nextRow,{}})
local handle = recover("new")
local reads = samples.reads
handle("seek",7.5)
assert(handle("model").parts[4].Position.X==10)
assert(samples.reads==reads,"rolling tail kept using hashes")
handle("clear")

-- A repeated sample can match the prefix but cannot seed a shift. Both
-- occurrences must find the same target, including the truncated slot.
local repeated = window("f","g","h","i")
repeated[4] = repeated[3]
local alias = player({forward,reverse,forward,reverse,forward,window("e","f","g","h"),
    repeated,{{"f",1,0,0,0.25},{"g",2,0,0,0.25},{"h",9,0,0,0.25}},{}})
local duplicate = alias("new")
duplicate("seek",6.5)
local parts = duplicate("model").parts
assert(parts[3].Position.X==6 and parts[4].Position.X==6)
duplicate("clear")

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
