-- lune run tests/test_illuminate.luau --bench [path/to/Scene.luau]
-- The benchmark times reconstruction and dispatch, excluding the engine upload.
local fs=require("@lune/fs")
local luau=require("@lune/luau")
local args=require("@lune/process").args
local r=require("@lune/roblox")
local source=fs.readFile(args[2] or "studio/Scene.luau")
local body=assert(source:match("(local function illuminate%b().-)local function appearance"))
local camera={}
local world={}
local active={pivot=r.CFrame.new(12,-5,9)}
local allocations,copies=0,0
local failAllocation=false
local tracked=table.clone(buffer)
function tracked.create(n)
    allocations+=1
    if failAllocation then error("out of memory") end
    return buffer.create(n)
end
function tracked.copy(...)
    copies+=1
    buffer.copy(...)
end
-- Let the benchmark call native buffer functions without instrumentation.
local params="local Vector3,Vector2,workspace,active,decode,Run"
if args[1]~="--bench" then params..=",buffer" end
local run={Heartbeat={Connect=function(_,fn) return fn end}}
local illuminate=luau.load(params.."=...\n"..body.."return illuminate")(
    r.Vector3,r.Vector2,world,active,function(data) return data end,run,tracked)
local function at(phase)
    local a=phase*math.pi/128
    return active.pivot*r.CFrame.new(math.cos(a),math.sin(a),0)
end

-- The single-pixel test encodes the phase in red. For timing, spread the
-- lobe centers around the orbit and limit the kernel to 32 bins.
local function mount(size,empty)
    local base=buffer.fromstring(string.rep(string.char(0,240,7,128),size*size))
    local kernels=buffer.create(256)
    for i=0,(if size==1 then 255 else 31) do buffer.writeu8(kernels,i,i) end
    local lobes=buffer.create(if empty then 0 else size*size*9)
    for i=0,buffer.len(lobes)-1,9 do
        buffer.writeu32(lobes,i,i/9*4)
        buffer.writeu8(lobes,i+4,i%256)
        buffer.writeu8(lobes,i+6,255)
        buffer.writeu8(lobes,i+7,255)
    end
    local image={writes=0}
    function image:WritePixelsBuffer(_,_,pixels)
        if self.fail then error("upload failed") end
        self.writes+=1
        self.pixels=pixels
    end
    illuminate({origin={0,0,0},x={1,0,0},y={0,1,0},kernels=kernels,lobes=lobes},
        image,r.Vector2.new(size,size),base)
    return active.lightConnection,image,lobes
end

if args[1]=="--bench" then
    world.CurrentCamera=camera
    camera.CFrame=at(0)
    local refresh,image=mount(512)
    local function measure(name,n,phase)
        local times={}
        local before=image.writes
        for i=1,n do
            camera.CFrame=at(phase(i))
            local start=os.clock()
            refresh()
            times[i]=(os.clock()-start)*1000
        end
        table.sort(times)
        print(name,"median ms",(times[n/2]+times[n/2+1])/2,"writes",image.writes-before)
    end
    measure("held",1000,function() return 0 end)
    measure("orbit",32,function(i) return i*8 end)
    measure("edge",32,function(i) return (if i%2==1 then 0.72 else 0.69)*256/360 end)
    return
end

local refresh,image,lobes=mount(1)
assert(image.writes==0)
world.CurrentCamera=camera
local function check(phase,expectedCopies)
    camera.CFrame=at(phase)
    local before,writes=copies,image.writes
    refresh()
    local k=(-phase)%256
    assert(buffer.tostring(image.pixels)==string.char(k,math.min(255,240+k),7,128))
    assert(image.writes==writes+1 and copies==before+expectedCopies)
end
for phase=0,256 do check(phase,1) end
assert(allocations==1)
check(255,1)
assert(allocations==2)
world.CurrentCamera=nil
refresh()
world.CurrentCamera=camera
camera.CFrame=at(255.25)
refresh()
assert(image.writes==258)
for _,phase in {0,255,0} do check(phase,0) end
check(1,1)
check(0,0)
check(255,1)
check(0,0)

-- Retry a failed hit, then a miss which overwrote the spare before failing.
image.fail=true
camera.CFrame=at(255)
assert(not pcall(refresh))
image.fail=false
check(255,1)
check(0,1)
image.fail=true
camera.CFrame=at(1)
assert(not pcall(refresh))
image.fail=false
check(1,1)
check(0,1)
buffer.writeu32(lobes,0,4)
camera.CFrame=at(255)
assert(not pcall(refresh))
assert(not pcall(refresh))
buffer.writeu32(lobes,0,0)
check(1,1)
check(255,1)
assert(allocations==2)
local emptyRefresh,empty=mount(1,true)
for _,phase in {0,1,0,1} do
    camera.CFrame=at(phase)
    emptyRefresh()
    assert(buffer.tostring(empty.pixels)==string.char(0,240,7,128))
end
assert(allocations==3 and empty.pixels~=image.pixels)

-- A denied spare falls back permanently. Even an oversized input should
-- still render, without trying to allocate a spare above the 1 MiB cap.
for _,size in {1,513} do
    camera.CFrame=at(0)
    local step,out=mount(size)
    local before=allocations
    failAllocation=true
    for _,phase in {255,0,255,0,255} do
        camera.CFrame=at(phase)
        step()
        assert(buffer.readu8(out.pixels,0)==(-phase)%256)
    end
    failAllocation=false
    assert(out.writes==6 and allocations-before==(if size==1 then 1 else 0))
end

-- Sweep every kernel strength against every red gain. The last two lobes
-- overlap one pixel and wrap in a different row. Ignore a trailing fragment.
local base=buffer.fromstring(string.rep(string.char(0,20,7,128),256))
local kernels=buffer.create(256*256)
local records=buffer.create(258*9+8)
local function lobe(i,pixel,center,row,red,green,blue)
    buffer.writeu32(records,i*9,pixel*4)
    buffer.writestring(records,i*9+4,string.char(center,row,red,green,blue))
end
for i=0,255 do
    buffer.writeu8(kernels,i,i)
    buffer.writeu8(kernels,255*256+i,255-i)
    lobe(i,i,0,0,i,255-i,(i*73)%256)
end
lobe(256,123,1,255,0,128,127)
lobe(257,123,255,255,0,200,254)
local fit={origin={0,0,0},x={1,0,0},y={0,1,0},kernels=kernels,lobes=records}
local atlas={writes=0,WritePixelsBuffer=image.WritePixelsBuffer}
camera.CFrame=at(0)
illuminate(fit,atlas,r.Vector2.new(16,16),base)
for phase=0,255 do
    camera.CFrame=at(phase)
    active.lightConnection()
    local expected=buffer.fromstring(buffer.tostring(base))
    for i=0,257*9,9 do
        local center,row=buffer.readu8(records,i+4),buffer.readu8(records,i+5)
        local k=buffer.readu8(kernels,row*256+(center-phase)%256)
        for channel=0,2 do
            local index=buffer.readu32(records,i)+channel
            local gain=buffer.readu8(records,i+6+channel)
            local v=buffer.readu8(expected,index)+math.round(k*gain/255)
            buffer.writeu8(expected,index,math.min(255,v))
        end
    end
    assert(atlas.writes==phase+1 and buffer.tostring(atlas.pixels)==buffer.tostring(expected),phase)
end

-- A zero kernel skips even an invalid offset. On a nonzero kernel, red and
-- green still write before the out-of-bounds blue read fails. Retry in place.
world.CurrentCamera=nil
local retry,bad,data=mount(1)
buffer.writeu32(data,0,2)
world.CurrentCamera=camera
camera.CFrame=at(0)
retry()
camera.CFrame=at(255)
assert(not pcall(retry) and bad.writes==1)
assert(buffer.tostring(bad.pixels)==string.char(0,240,8,129))
buffer.writeu32(data,0,0)
retry()
assert(bad.writes==2 and buffer.tostring(bad.pixels)==string.char(1,241,7,128))
buffer.writeu8(data,5,1) -- Missing kernel row must not wrap into row zero.
camera.CFrame=at(254)
assert(not pcall(retry) and bad.writes==2)
buffer.writeu8(data,5,0)
retry()
assert(bad.writes==3 and buffer.tostring(bad.pixels)==string.char(2,242,7,128))
print("Fitted lighting checks passed")
