-- Lune 0.10.4, from the checkout root. Supply a previous Pack.luau for paired timings.
local R = require("@lune/roblox")
local serde = require("@lune/serde")
local C, V = R.CFrame, R.Vector3
local far = V.new(0, 0, 500)
local shared = {shareStatic = true, autoLOD = false}
local function noop() end
local function connect(signal, callback)
    signal.fire = callback
    return {Disconnect = function() signal.fire = nil end}
end

local function fixture(path, triangles)
    local world = {live = 0, builds = 0, decodes = 0, CurrentCamera = {CFrame = C.identity}}
    local indices = {}
    for i = 1, triangles or 2 do
        table.insert(indices, 0)
        table.insert(indices, 1)
        table.insert(indices, 2)
    end
    local body = serde.encode("json", {
        kind = "pack", version = 1, lod_distance = 30,
        maps = {{size = 1, rgba = "rgba"}},
        meshes = {{pose = string.rep("a", 36), uv = {{0,0},{1,0},{0,1}}, indices = indices, far = {0,1,2}}},
        assets = {{maps = {ColorMap = 1}, parts = {{mesh = 1, double_sided = true}},
            bounds = {{0,0,0},{1,1,1}}}},
        groups = {{asset = 1, placements = {{0,0,0,0},{1,0,0,0}}}},
    })
    world.root = {Value = " ", ["1"] = {Value = body}, GetChildren = function() return {1} end}
    local function resource(fields)
        world.live += 1
        function fields:Destroy()
            assert(not self.dead, "double destroy")
            self.dead = true
            world.live -= 1
        end
        function fields:Clone()
            assert(not self.dead, "released template")
            if world.onClone then world.onClone() end
            local copy = {Destroy = noop}
            if self.mesh then world.lastPart = copy end
            return copy
        end
        return fields
    end
    local services = {
        HttpService = {JSONDecode = function(_, packet)
            world.decodes += 1
            return serde.decode("json", packet)
        end},
        EncodingService = {Base64Decode = function(_, data) return data end},
        AssetService = {
            CreateEditableImage = function()
                world.builds += 1
                return resource({WritePixelsBuffer = noop})
            end,
            CreateSurfaceAppearanceAsync = function(_, maps)
                assert(not maps.ColorMap.dead)
                return resource({})
            end,
            CreateEditableMesh = function()
                return resource({AddVertex = noop, AddUV = noop, AddNormal = noop,
                    AddTriangle = noop, SetFaceUVs = noop, SetFaceNormals = noop})
            end,
            CreateMeshPartAsync = function(_, mesh)
                if world.onMesh then world.onMesh() end
                return resource({mesh = mesh})
            end,
        },
    }
    local env = {
        workspace = world, CFrame = C, Vector3 = V, Vector2 = R.Vector2, Color3 = R.Color3, Enum = R.Enum,
        Content = {fromObject = function(object) return object end},
        Instance = {new = function() return {Destroying = {Connect = connect}, Destroy = noop} end},
        game = {GetService = function(_, key) return services[key] end},
        script = {FindFirstChildWhichIsA = function() return world.root end},
    }
    return require("@lune/luau").load(require("@lune/fs").readFile(path), {environment = env})(), world
end

local candidate = "studio/Pack.luau"
local create, w = fixture(candidate)
local a = create("new", shared)
local part = w.lastPart
part.Name = "Edited"
local b = create("new", {shareStatic = true, pivot = C.new(far), autoLOD = false})
assert(w.decodes == 1 and w.builds == 1 and w.live == 6, "overlap rebuilt templates")
assert(part.Name == "Edited" and w.lastPart.Name == "Prop2_1")
assert(part.Parent == a("model") and w.lastPart.Parent == b("model"))
assert(a("model") ~= b("model") and a("stats").farParts == 0 and b("stats").farParts == 2)
for _, h in {a, b} do
    local stats = h("stats")
    assert(stats.placements == 2 and stats.meshParts == 2 and stats.proxies == 2)
    assert(stats.editableImages == 1 and stats.editableMeshes == 2)
    stats.farParts = -1
    assert(h("stats").farParts >= 0)
end
for _, options in {{autoLOD = false}, {shareStatic = 1, autoLOD = false}} do
    local private = create("new", options)
    assert(w.live == 12)
    private("clear")
end
a("model").Destroying.fire()
a("clear")
assert(not pcall(a, "stats") and w.live == 6 and b("update", far) == 0)
local original = w.root["1"].Value
w.root["1"] = {Value = "!"}
assert(not pcall(create, "new", shared) and w.live == 6)
w.root["1"].Value = original:gsub('"lod_distance":30', '"lod_distance":60')
local replacement = create("new", shared)
assert(w.live == 12 and replacement("update", V.new(0,0,45)) == 0)
w.root["1"].Value = original
local peer = create("new", shared)
assert(w.live == 12 and peer("update", V.new(0,0,45)) == 2)
b("clear")
b("clear")
peer("clear")
assert(w.live == 6 and replacement("update", far) == 2)
replacement("clear")
assert(w.live == 0)

-- Fail both during asynchronous preparation and during placement. A failed
-- borrower must also leave the original mount usable.
local function fail() error("injected failure") end
local function failed()
    local ok, err = pcall(create, "new", shared)
    assert(not ok and string.find(err, "injected failure"))
end
w.onMesh = fail
failed()
w.onMesh = nil
w.onClone = fail
failed()
w.onClone = nil
assert(w.live == 0)
local owner = create("new", shared)
w.onClone = fail
failed()
w.onClone = nil
assert(w.live == 6 and owner("update", far) == 2)
owner("clear")
assert(w.live == 0)

-- A callback can clear a borrower midway through a swap. The current call
-- finishes, but keeping its handle must not keep the destroyed model alive.
local sibling = create("new", shared)
local borrower = create("new", shared)
local models = setmetatable({borrower("model"), sibling("model")}, {__mode = "v"})
w.onClone = function()
    w.onClone = nil
    borrower("clear")
end
assert(borrower("update", far) == 1 and w.live == 6)
assert(sibling("update", far) == 2) -- Also replaces the mock's lastPart reference.
for _ = 1, 4096 do
    if not models[1] then break end
    buffer.create(4096)
end
assert(not models[1] and models[2] == sibling("model"), "cleared handle retained its model")
borrower("clear")
assert(not pcall(borrower, "stats"))
sibling("clear")
assert(w.live == 0)

-- A suspended builder should use a peer that completed first. A suspended
-- placement that goes on to fail must never supply a peer's templates.
for _, stage in {"onMesh", "onClone"} do
    w[stage] = function()
        w[stage] = nil
        coroutine.yield()
        if stage == "onClone" then fail() end
    end
    local thread = coroutine.create(function() return create("new", shared) end)
    assert(coroutine.resume(thread) and coroutine.status(thread) == "suspended")
    local builds = w.builds
    local winner = create("new", shared)
    assert(w.builds == builds + 1, "borrowed an unfinished mount")
    local ok, result = coroutine.resume(thread)
    assert(coroutine.status(thread) == "dead" and w.live == 6)
    if stage == "onMesh" then
        assert(ok)
        result("clear")
    else
        assert(not ok and string.find(result, "injected failure"))
    end
    local nextHandle = create("new", shared)
    assert(w.builds == builds + 1)
    winner("clear")
    assert(nextHandle("update", far) == 2)
    nextHandle("clear")
    assert(w.live == 0)
end
print("Pack template checks passed")

local baseline = require("@lune/process").args[1]
if not baseline then return end
local function sample(path, mode, position)
    local mount, world = fixture(path, 1024)
    local options = {autoLOD = false, pivot = C.new(position), shareStatic = mode ~= "private"}
    local first = mount("new", options)
    if mode == "remount" then first("clear") end
    local function batch()
        local start = os.clock()
        for _ = 1, 50 do
            local handle = mount("new", options)
            assert(handle("stats").farParts == (if position == far then 2 else 0))
            handle("clear")
        end
        return (os.clock() - start) * 1e6 / 50
    end
    batch()
    return batch, first
end
for _, mode in {"overlap", "private", "remount"} do
    for _, position in {V.zero, far} do
        local before, left = sample(baseline, mode, position)
        local after, right = sample(candidate, mode, position)
        local old, new, ratios = {}, {}, {}
        for i = 1, 9 do
            if i % 2 == 1 then
                old[i], new[i] = before(), after()
            else
                new[i], old[i] = after(), before()
            end
            ratios[i] = old[i] / new[i]
        end
        for _, times in {old, new, ratios} do table.sort(times) end
        print(string.format("%s %s %.2f -> %.2f us/mount+clear, paired median %.2fx",
            mode, if position == far then "far" else "near", old[5], new[5], ratios[5]))
        left("clear")
        right("clear")
    end
end
