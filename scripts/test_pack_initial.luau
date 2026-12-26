-- From the checkout root with Lune 0.10.4: lune run scripts/test_pack_initial.luau
local R = require("@lune/roblox")
local C, V = R.CFrame, R.Vector3
local function noop() end
local destroying = {}
function destroying:Connect(callback)
    self.fire = callback
    return {Disconnect = function() self.fire = nil end}
end
R.implementProperty("Model", "Destroying", function() return destroying end)

-- One switchable and one fixed part per placement. The first is exactly at the limit.
local source = {
    kind = "pack", version = 1, lod_distance = 30,
    maps = {{size = 1, rgba = "rgba"}},
    meshes = {{pose = "", indices = {}, far = {}}, {pose = "", indices = {}}},
    assets = {{maps = {ColorMap = 1}, bounds = {{0,0,0},{1,1,1}},
        parts = {{mesh = 1, double_sided = true}, {mesh = 2, double_sided = false}}}},
    groups = {{asset = 1, placements = {{0,0,0,0},{1,0,0,90}}}},
}
local world = {}
local image = {Destroy = noop, WritePixelsBuffer = noop}
local meshes, surfaces, templates = 0, 0, 0
local services = {
    RunService = {}, -- autoLOD = false must not connect to Heartbeat.
    HttpService = {JSONDecode = function() return source end},
    EncodingService = {Base64Decode = function(_, data) return data end},
    AssetService = {
        CreateEditableImage = function() return image end,
        CreateEditableMesh = function() return {Destroy = noop} end,
        CreateMeshPartAsync = function()
            templates += 1
            local detail = ({"near", "far", "fixed"})[templates]
            -- The camera can appear while constructing the last template.
            if detail == "fixed" then world.CurrentCamera = {CFrame = C.identity} end
            return {Destroy = noop, Clone = function()
                meshes += 1
                local part = R.Instance.new("MeshPart")
                part:SetAttribute("Detail", detail)
                return part
            end}
        end,
        CreateSurfaceAppearanceAsync = function(_, maps)
            assert(maps.ColorMap == image)
            return {Destroy = noop, Clone = function()
                surfaces += 1
                return R.Instance.new("SurfaceAppearance")
            end}
        end,
    },
}
local env = {
    workspace = world, CFrame = C, Vector3 = V, Vector2 = R.Vector2, Color3 = R.Color3, Enum = R.Enum,
    Content = {fromObject = function(object) return object end}, Instance = R.Instance,
    game = {GetService = function(_, key) return services[key] end},
    script = {FindFirstChildWhichIsA = function() return {Value = "", GetChildren = function() return {} end} end},
}
local create = require("@lune/luau").load(require("@lune/fs").readFile("studio/Pack.luau"), {environment = env})()
local parent = R.Instance.new("Folder")
local scene = create("new", {autoLOD = false, pivot = C.new(30, 0, 0), parent = parent})
local model, stats = scene("model"), scene("stats")
assert(stats.meshParts == 4 and stats.proxies == 2 and stats.farParts == 1)
assert(meshes == 4 and surfaces == 4, "mount cloned a temporary part or appearance")
assert(#model:GetChildren() == 6 and model.Parent == parent)
for name, detail in {Prop1_1 = "near", Prop2_1 = "far", Prop1_2 = "fixed", Prop2_2 = "fixed"} do
    local part = model[name]
    assert(part:GetAttribute("Detail") == detail and part.DoubleSided == (detail ~= "fixed"))
    assert(#part:GetChildren() == 1 and part:FindFirstChildWhichIsA("SurfaceAppearance"))
end

local far, box = model.Prop2_1, model.Collider2
far.Transparency = 0.5
assert(scene("update", V.zero) == 1 and scene("update", V.new(3,0,0)) == 1)
assert(model.Prop2_1 == far and far.Transparency == 0.5 and meshes == 4)
assert(scene("update", V.new(4,0,0)) == 0) -- Return at exactly 90% of the limit.
assert(model.Prop2_1:GetAttribute("Detail") == "near" and model.Collider2 == box)
assert(meshes == 5 and surfaces == 5)
scene("clear")
assert(not destroying.fire and #parent:GetChildren() == 0)
print("Pack initial detail checks passed")
