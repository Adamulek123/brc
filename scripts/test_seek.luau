-- From the checkout root with Lune 0.10.4:
-- lune run scripts/test_seek.luau
-- lune run scripts/test_seek.luau --bench [path/to/baseline/Scene.luau]
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local process = require("@lune/process")

-- Run the real player with a held pose, no geometry and a manual Heartbeat.
-- Observe exactly the two samples and weight passed to the lighting system.
local function loadPlayer(path)
    return luau.load("local game,script,Instance,CFrame,Enum,mountLamps,seekLamps = ...\n"..fs.readFile(path),
        {environment = {task = require("@lune/task")}})
end
local function noop() end
local function player(factory,times,fps)
    local part = {poses={""},keys=table.create(#times,1),levels={{}}}
    local scene = {version=1,times=times,fps=fps,parts={part},maps={},particles=table.create(#times,{})}
    local beat,a,b,weight
    local services = {
        Heartbeat={Connect=function(_,callback)
            beat=callback
            return {Disconnect=function() beat=nil end}
        end},
        JSONDecode=function() return scene end,
        Base64Decode=noop,
        CreateSurfaceAppearanceAsync=function() return {} end,
    }
    local script = {
        FindFirstChildWhichIsA=function() return {Name="clip"} end,
        FindFirstChild=function() return {Value="",GetChildren=function() return {} end} end,
    }
    local instance = {new=function() return {Destroying={Connect=noop}} end}
    local api = factory({GetService=function() return services end},script,instance,{}, {AlphaMode={}},noop,
        function(_,left,right,t) a,b,weight=left,right,t end)
    local handle = api("new",{})
    return handle,function() return beat,a,b,weight end
end

local candidate = loadPlayer("studio/Scene.luau")
local checked = 0
local function check(times,fps)
    local n = #times
    local handle,state = player(candidate,times,fps)
    local duration = (times[n]-times[1])/fps
    local elapsed
    local function expect(seconds,playing)
        local frame = math.clamp(times[1]+seconds*fps,times[1],times[n])
        local i = 1
        while i<n and times[i+1]<=frame do i+=1 end
        local j = math.min(i+1,n)
        local t = i==j and 0 or (frame-times[i])/(times[j]-times[i])
        local beat,a,b,weight = state()
        assert((beat~=nil)==playing and a==i and b==j and weight==t,
            `{n} samples at {fps} fps, {seconds}s: expected {i}/{j}/{t}, got {a}/{b}/{weight}`)
        elapsed = (frame-times[1])/fps
        checked+=1
        return frame
    end
    local function seek(seconds)
        local frame = handle("seek",seconds)
        assert(frame==expect(seconds,false) and handle("stop")==elapsed)
    end
    expect(0,false)
    seek(1e20)
    seek(-1e20)
    for _,time in times do
        local s = (time-times[1])/fps
        seek(s-1e-8)
        seek(s)
        seek(s+1e-8)
    end
    for i=n,1,-1 do seek((times[i]-times[1])/fps) end
    for _=1,1000 do seek(duration*math.random()) end
    assert(not pcall(handle,"play",math.huge))
    if n==1 then
        assert(not pcall(handle,"play"))
        return
    end
    for _,speed in {1,-1,0,9.25,-3.5} do
        seek(duration*.75)
        assert(handle("play",speed)==duration)
        for _,dt in {0,1/60,1/60,duration*.5,duration*1000,1/24} do
            local beat = state()
            beat(dt)
            expect((elapsed+dt*speed)%duration,true)
        end
        seek(duration)
    end
end

math.randomseed(2387)
for _,n in {1,2,3,8,30,599,600} do
    local times = {-34}
    for i=2,n do times[i]=times[i-1]+math.random(1,13) end
    check(times,24)
    check(times,29.97)
    for i=1,n do times[i]=i+.25 end
    check(times,60)
end
print(`{checked} exact seek and playback checks passed`)

if process.args[1]~="--bench" then return end
local factories = {candidate}
if process.args[2] then table.insert(factories,1,loadPlayer(process.args[2])) end
print("Median us/call (optional baseline first, candidate last)")
for _,n in {1,2,8,30,600} do
    local times = {}
    for i=1,n do times[i]=i end
    local duration = (n-1)/30
    for _,mode in {"first","late","random","play","reverse"} do
        local playing = mode=="play" or mode=="reverse"
        if n==1 and mode~="first" then continue end
        local inputs = {}
        for i=1,1024 do
            inputs[i]=duration*(if mode=="first" then 0 elseif mode=="late" then .95 else math.random())
        end
        local runners,results = {},{}
        for index,factory in factories do
            local handle,state = player(factory,times,30)
            if playing then handle("play",if mode=="reverse" then -1 else 1) end
            local beat = state()
            runners[index]=function()
                local start = os.clock()
                for _=1,4 do
                    for _,s in inputs do
                        if beat then beat(1/60) else handle("seek",s) end
                    end
                end
                return (os.clock()-start)*1e6/(4*#inputs)
            end
            results[index]={}
            runners[index]()
        end
        for rep=1,7 do
            for j=1,#factories do
                local index = (j+rep)%#factories+1
                table.insert(results[index],runners[index]())
            end
        end
        local line = string.format("%3d %-7s",n,mode)
        for _,samples in results do
            table.sort(samples)
            line..=string.format(" %.4f",samples[4])
        end
        print(line)
    end
end
