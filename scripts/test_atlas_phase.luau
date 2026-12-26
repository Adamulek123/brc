-- From the checkout root with Lune 0.10.4: lune run scripts/test_atlas_phase.luau
local fs,luau,r=require("@lune/fs"),require("@lune/luau"),require("@lune/roblox")
local source=fs.readFile("studio/Scene.luau")
local body=assert(source:match("(local function illuminate%b().-)local function appearance"))
local make=luau.load("local Vector3,Vector2,workspace,active,decode,Run,buffer=...\n"..body.."return illuminate")
local run={Heartbeat={Connect=function(_,fn) return fn end}}
local function decode(data) return data end
local tracked=table.clone(buffer)
local builds,copies=0,0
function tracked.readu32(...)
    builds+=1 -- Exactly one nonzero lobe per reconstruction.
    return buffer.readu32(...)
end
function tracked.copy(dst,offset,src)
    assert(dst~=src,"self-copy")
    copies+=1
    buffer.copy(dst,offset,src)
end

local function fixture()
    local kernels=buffer.create(256)
    for i=0,255 do buffer.writeu8(kernels,i,255-i) end
    local lobes=buffer.create(9)
    buffer.writeu8(lobes,6,255)
    return {origin={0,0,0},x={1,0,0},y={0,1,0},kernels=kernels,lobes=lobes,
        cachedAtlas={phase=0,pixels=buffer.create(4)}}
end

local function mount(fit,green)
    local active={pivot=r.CFrame.identity}
    local world={}
    local image={writes=0}
    function image:WritePixelsBuffer(_,_,pixels)
        if self.fail then error("upload failed") end
        self.writes+=1
        self.pixels=pixels
    end
    local illuminate=make(r.Vector3,r.Vector2,world,active,decode,run,tracked)
    illuminate(fit,image,r.Vector2.one,buffer.fromstring(string.char(0,green,7,128)))
    function image:step(phase,expectedBuilds,expectedCopies)
        local a=phase*math.pi/128
        world.CurrentCamera={CFrame=r.CFrame.new(math.cos(a),math.sin(a),0)}
        local b,c,w=builds,copies,self.writes
        active.lightConnection()
        assert(builds-b==expectedBuilds and copies-c==expectedCopies)
        assert(self.writes-w==(if self.phase==phase then 0 else 1))
        assert(buffer.tostring(self.pixels)==string.char(255-(-phase)%256,green,7,128))
        self.phase=phase
    end
    return image
end

local fit=fixture()
local a,b=mount(fit,12),mount(fit,12)
a:step(0,1,1)
b:step(0,0,1)
assert(a.pixels~=b.pixels)
mount(fixture(),99):step(0,1,1)
b:step(0,0,0)
a:step(20,1,1)
b:step(30,1,1)
assert(buffer.readu8(a.pixels,0)==19)
a:step(30,0,1)
a:step(20,1,1)
a:step(30,0,0) -- Private reversal wins, then publishes to a new peer.
mount(fit,12):step(30,0,1)

-- A failed upload must leave neither a stale source nor a new shared hit.
local other=fixture()
local owner,peer=mount(other,4),mount(other,4)
owner:step(10,1,1)
owner.fail=true
assert(not pcall(owner.step,owner,40,1,1))
owner.fail=false
mount(other,4):step(40,1,1)
peer:step(10,1,1)
owner:step(40,1,1)
peer.fail=true
assert(not pcall(peer.step,peer,40,0,1))
peer.fail=false
peer:step(40,0,1)
assert(owner.pixels~=peer.pixels)

-- A partial reconstruction already copied the base over the published pixels.
buffer.writeu32(other.lobes,0,4)
assert(not pcall(peer.step,peer,60,1,1))
buffer.writeu32(other.lobes,0,0)
mount(other,4):step(40,1,1)
peer:step(60,1,1)
print("Shared atlas phase checks passed")
