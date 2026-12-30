-- Exercise both embedded loaders using in-memory map bytes and real Lune instances.
local fs, luau, rb = require("@lune/fs"), require("@lune/luau"), require("@lune/roblox")
local function noop() end
local function one() return 1 end
rb.implementProperty("Model", "Destroying", function()
    return {Connect = function() return {Disconnect = noop} end}
end)
local function exercise(loader, rgba, expected, size)
    local map = {size = size or 1, rgba = rgba}
    local pose = string.rep("\0", 36)
    local indices, uv = {0, 1, 2}, {{0, 0}, {1, 0}, {0, 1}}
    local packet
    if loader == "Pack" then
        packet = {kind = "pack", version = 1, lod_distance = 30, maps = {map},
            assets = {{maps = {ColorMap = 1}, parts = {{mesh = 1, double_sided = false}}}},
            groups = {{asset = 1, placements = {{0, 0, 0, 0}}}},
            meshes = {{pose = pose, uv = uv, indices = indices, far = indices}}}
    else
        packet = {version = 1, times = {0}, fps = 1, particles = {{}}, maps = {ColorMap = map},
            parts = {{name = "prop", double_sided = false, poses = {pose}, keys = {1},
                levels = {indices}, uv = uv}}}
    end
    local images = {}
    -- A non-color data map must never supply the part's transparency.
    local normal = {size = 1, rgba = string.char(128, 128, 255, 19)}
    if loader == "Pack" then
        packet.maps[2] = normal
        packet.assets[1].maps.NormalMap = 2
        -- Reuse the same color image and templates across two assets.
        packet.assets[2] = table.clone(packet.assets[1])
        packet.groups[2] = {asset = 2, placements = {{1, 0, 0, 0}}}
    else
        packet.maps.NormalMap = normal
    end
    local function root() return {Name = "prop", Value = "", GetChildren = function() return {} end} end
    local api = {
        JSONDecode = function() return packet end,
        Base64Decode = function(_, bytes) return bytes end,
        CreateEditableImage = function()
            return {Destroy = noop, WritePixelsBuffer = function(self, _, _, bytes)
                self.bytes = buffer.tostring(bytes)
            end}
        end,
        CreateSurfaceAppearanceAsync = function(_, maps)
            assert(maps.NormalMap.bytes == normal.rgba)
            if images[#images] ~= maps.ColorMap then table.insert(images, maps.ColorMap) end
            return rb.Instance.new("SurfaceAppearance")
        end,
        CreateEditableMesh = function() return {Destroy = noop, AddVertex = one, AddUV = one,
            AddNormal = one, AddTriangle = one, SetFaceUVs = noop, SetFaceNormals = noop} end,
        CreateMeshPartAsync = function() return rb.Instance.new("MeshPart") end,
    }
    local env = {task = require("@lune/task"), game = {GetService = function() return api end},
        workspace = {}, Instance = rb.Instance,
        Content = {fromObject = function(obj) return obj end}, Vector2 = rb.Vector2, Vector3 = rb.Vector3,
        CFrame = rb.CFrame, Color3 = rb.Color3, Enum = rb.Enum, script = {FindFirstChild = root,
            FindFirstChildWhichIsA = root}, mountLamps = noop, seekLamps = noop}
    local create = luau.load(fs.readFile("studio/" .. loader .. ".luau"), {environment = env})()
    local opts = {parent = rb.Instance.new("Folder"), autoLOD = false, shareStatic = true}
    local a, b = create("new", opts), create("new", opts)
    local function check(handle)
        local parts = handle("model"):GetChildren()
        assert(#parts == (if loader == "Pack" then 2 else 1))
        for _, part in parts do
            assert(math.abs(part.Transparency - expected) < 1e-6, loader .. " transparency " .. part.Transparency)
            assert(part:FindFirstChildOfClass("SurfaceAppearance").AlphaMode == rb.Enum.AlphaMode.Transparency)
        end
    end
    check(a)
    a("clear")
    check(b)
    if loader == "Pack" then
        assert(b("update", rb.Vector3.new(0, 0, 100)) == 2)
        check(b)
        assert(b("update", rb.Vector3.zero) == 0)
        check(b)
    end
    b("clear")
    local uploaded = if expected > 0 then string.sub(rgba, 1, 3) .. "\255" else rgba
    assert(#images == 1 and images[1].bytes == uploaded)
    assert(map.rgba == rgba)
    opts.shareStatic = false
    local private = create("new", opts)
    check(private)
    private("clear")
    assert(#images == 2 and images[2].bytes == uploaded and map.rgba == rgba)
end

local function pixel(a) return string.char(24, 132, 218, a) end
for _, loader in {"Scene", "Pack"} do
    exercise(loader, pixel(255), 0)
    exercise(loader, pixel(0), 0)
    exercise(loader, pixel(0) .. pixel(255) .. pixel(0) .. pixel(255), 0, 2)
    exercise(loader, pixel(43) .. pixel(255) .. pixel(0) .. pixel(128), 0, 2)
    for _, alpha in {1, 43, 76, 127, 128, 254} do
        exercise(loader, pixel(alpha), 1 - alpha / 255)
    end
end
print("Uniform alpha checks passed")
