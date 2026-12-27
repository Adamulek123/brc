local fs = require("@lune/fs")
local luau = require("@lune/luau")
local rb = require("@lune/roblox")

-- Use the real player and vector math with a held pose and no geometry.
local factory = luau.load([[
local game,script,Instance,CFrame,Vector3,Color3,Enum,mountLamps,seekLamps = ...
]] .. fs.readFile("studio/Scene.luau"), {environment = {task = require("@lune/task")}})
local function noop() end
local function player(frames)
    local scene = {version=1,times={},fps=1,maps={},particles=frames,
        parts={{poses={""},keys=table.create(#frames,1),levels={{}}}},
        byId="user data",particleIndex="user data"}
    for i=1,#frames do scene.times[i]=i end
    local services = {
        JSONDecode=function() return scene end,
        Base64Decode=noop,
        CreateSurfaceAppearanceAsync=function() return {Destroy=noop} end,
    }
    local script = {
        FindFirstChildWhichIsA=function() return {Name="clip"} end,
        FindFirstChild=function() return {Value="",GetChildren=function() return {} end} end,
    }
    local instance = {new=function(kind)
        if kind=="Model" then return {Destroying={Connect=noop},Destroy=noop,parts={}} end
        return setmetatable({}, {__newindex=function(part,key,value)
            if key=="Parent" then table.insert(value.parts,part) end
            rawset(part,key,value)
        end})
    end}
    return factory({GetService=function() return services end},script,instance,rb.CFrame,
        rb.Vector3,rb.Color3,rb.Enum,noop,noop),scene
end

-- Each test owns its ID reads, even when both entry points share this module.
local function samples()
    local probe = {reads=0, left={{"__index",2,0,0,0.25},{"gone",3,0,0,0.25}}}
    function probe.target(x)
        return setmetatable({[2]=x,[3]=0,[4]=0,[5]=0.5}, {__index=function(_,key)
            assert(key==1)
            probe.reads+=1
            return "__index"
        end})
    end
    return probe
end

-- Compare arbitrary jumps with a fresh last-ID-wins lookup at every seek.
local function check(rows)
    local frames = {}
    for i,ids in rows do
        local frame = {}
        for j,id in ids do frame[j] = {id,10*i+j,0,0,0.25} end
        frames[i] = frame
    end
    local make = player(frames)
    local h = make("new")
    local pool = h("model").parts
    for _,i in {#rows,2,1,3,2,#rows,1,4,4,3} do
        h("seek",i-0.5)
        local right = {}
        for _,q in frames[math.min(i+1,#rows)] do right[q[1]] = q end
        for j,part in pool do
            local p = frames[i][j]
            if p then
                local q = right[p[1]] or p
                local x = if i==#rows then p[2] else (p[2]+q[2])/2
                assert(part.Transparency==0 and part.Position.X==x)
            else
                assert(part.Transparency==1)
            end
        end
        assert(#pool>=#frames[i])
    end
    h("clear")
end

return {player=player, samples=samples, check=check}
