-- From the checkout root: lune run scripts/test_particle_pool.luau
-- Optional paired benchmark: pass a saved pre-change Scene.luau as the first argument.
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local rb = require("@lune/roblox")
local baseline = require("@lune/process").args[1]

-- Run the real seek path with no tracks, cloth or lamps.
local function loadSeek(path)
    local src = fs.readFile(path)
    local first = assert(src:find("local function particles(", 1, true))
    local last = assert(src:find("local function joint(", first, true))
    return luau.load("return function(active, Instance, Vector3, Color3, Enum)\n"
        .. "local function seekLamps() end\n" .. src:sub(first, last-1)
        .. "return seek end")()
end

local candidate = loadSeek("studio/Scene.luau")
local function create(make, n, instance)
    local frames, byId = {{},{},{},{}}, {{},{},{},{}}
    for i=1,n do
        frames[1][i] = {i,i,1,0,0.25}
        frames[4][i] = {i,i,4,0,0.5}
    end
    for i=1,4 do frames[3][i] = frames[1][5-i] end
    for k,frame in frames do
        for _,p in frame do byId[k][p[1]] = p end
    end
    local active = {scene={fps=30,times={0,1,2,3},particles=frames}, byId=byId,
        pivot=rb.CFrame.new(0,0,2), model=rb.Instance.new("Model"), pool={}, tracks={}}
    local seek = make(active, instance, rb.Vector3, rb.Color3, rb.Enum)
    return seek, active
end

-- Count even same-value writes and interrupt the update after a property change.
local hides, failAt = 0, nil
local function part()
    local data = {Transparency=0}
    return setmetatable({}, {__index=data, __newindex=function(_, key, value)
        data[key] = value
        if key=="Transparency" then
            if value==1 then hides+=1 end
            if failAt then
                failAt-=1
                if failAt==0 then failAt=nil error("interrupted") end
            end
        end
    end})
end

local function check(active, count)
    for i,p in active.pool do
        assert(p.Transparency==(if i<=count then 0 else 1), "wrong visibility at "..i)
    end
end

local seek, a = create(candidate, 32, {new=part})
local other, b = create(candidate, 8, {new=part})
seek(0)
other(0)
assert(#a.pool==32 and #b.pool==8)
seek(2.5/30)
check(a, 4)
for i=1,4 do
    assert(a.pool[i].Position==rb.Vector3.new(5-i,2.5,2))
    assert(a.pool[i].Size==rb.Vector3.one*0.75)
end
assert(hides==28)
seek(2/30)
seek(1/30)
for _=1,60 do seek(1/30) end
assert(hides==32, "redundant tail writes: "..(hides-32))
check(a, 0)
check(b, 8)
other(1/30)
check(b, 0)
for _,frame in {3,1,0,2,3,2,1,1} do
    seek(frame/30)
    check(a, #a.scene.particles[frame+1])
end
for _,frame in {0,1} do
    failAt = 6
    local ok, err = pcall(seek, frame/30)
    assert(not ok and string.find(tostring(err), "interrupted"))
    seek(2/30)
    check(a, 4)
    seek(0)
    check(a, 32)
end
a.model:Destroy()
b.model:Destroy()
print("Particle pool checks passed")

if not baseline then return end
local before = loadSeek(baseline)
local function time(seek, frame, reps)
    local start = os.clock()
    for j=1,reps do seek((frame+(j%8)/16)/30) end
    return (os.clock()-start)*1e6/reps
end

print("Lune Parts: peak live median us/seek before after (11 alternating pairs)")
for _,n in {32,256,1024} do
    local old, x = create(before, n, rb.Instance)
    local new, y = create(candidate, n, rb.Instance)
    old(0)
    new(0)
    for frame=1,3 do
        local count = #x.scene.particles[frame+1]
        old(frame/30)
        new(frame/30)
        local left, right = {}, {}
        local reps = math.max(10, math.ceil((if frame==3 then 2500 else 30000)/n))
        for i=1,11 do
            if i%2==1 then left[i] = time(old, frame, reps) end
            right[i] = time(new, frame, reps)
            if i%2==0 then left[i] = time(old, frame, reps) end
        end
        check(x, count)
        check(y, count)
        for i,p in x.pool do
            assert(p.Size==y.pool[i].Size and p.Position==y.pool[i].Position)
        end
        table.sort(left)
        table.sort(right)
        print(string.format("%d %d %.3f %.3f", n, count, left[6], right[6]))
    end
    x.model:Destroy()
    y.model:Destroy()
end
