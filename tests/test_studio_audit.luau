-- Offline fixtures only. Run with lune run tests/test_studio_audit.luau
local Audit = require("../studio/Audit/Audit")
local serde = require("@lune/serde")

local bases = {
    MeshPart = "TriangleMeshPart", UnionOperation = "PartOperation", PartOperation = "TriangleMeshPart",
    TriangleMeshPart = "BasePart", Part = "BasePart", SpecialMesh = "FileMesh", Texture = "Decal",
}

local function isA(self, target)
    local class = self.ClassName
    while class do
        if class == target then return true end
        class = bases[class]
    end
    return false
end

local function node(class, name, fields, children)
    local item = fields or {}
    item.Name, item.ClassName, item.IsA = name, class, isA
    item.GetChildren = function() return children or {} end
    if item:IsA("BasePart") or item:IsA("Decal") then
        item.Transparency = item.Transparency or 0
    end
    for _, child in ipairs(children or {}) do child.Parent = item end
    return item
end

local function freezeTree(item)
    for _, child in ipairs(item:GetChildren()) do freezeTree(child) end
    table.freeze(item)
end

local function enum(name)
    return { Name = name }
end

local function uri(value)
    return { SourceType = enum("Uri"), Uri = value }
end

local function binding(object)
    return { SourceType = enum("Object"), Object = object }
end

local none = { SourceType = enum("None") }
local function maps(fields)
    fields.NormalMapContent = fields.NormalMapContent or none
    fields.MetalnessMapContent = none
    fields.RoughnessMapContent = none
    fields.EmissiveMaskContent = none
    return fields
end

local function service(getComposition)
    return {
        GetService = function(_, name)
            if name == "SceneAnalysisService" then
                return { GetTriangleCompositionAsync = getComposition }
            end
            assert(name == "HttpService", "unexpected service " .. name)
            return {
                JSONEncode = function(_, report)
                    -- All empty tables in this format are lists. Studio encodes
                    -- those as [], while Lune's serde defaults to {}.
                    return (serde.encode("json", report):gsub(":%{%}", ":[]"))
                end,
            }
        end,
    }
end

local function emit(dataModel, root, limit, sample)
    local json = Audit.json(dataModel, root, limit, sample)
    print(json)
    return serde.decode("json", json)
end

local empty = node("Folder", "Empty")
local blank = emit(service(nil), empty)
assert(blank.visited == 1 and blank.parts == 0 and blank.viewport.status == "skipped")
assert(blank.mesh.ids == 0 and #blank.mesh.groups == 0)
for _, bad in ipairs({ 0, -1, 0.5, 101, "2", math.huge }) do
    assert(not pcall(Audit.report, nil, empty, bad))
end

local longId = "90071992547409931"
local first = node("MeshPart", "Seat", {
    MeshContent = uri("rbxassetid://00" .. longId), MeshId = "1",
    TextureContent = uri("rbxassetid://42"), TextureID = "7",
    CollisionFidelity = enum("PreciseConvexDecomposition"), CanCollide = true, Transparency = 0.2,
}, {
    node("SurfaceAppearance", "Paint", maps({
        ColorMapContent = uri("42"), NormalMapContent = uri("https://www.roblox.com/asset/?id=42"),
        AlphaMode = enum("Transparency"),
    })),
    node("Texture", "Stamp", maps({ Texture = "42", Transparency = 1 })),
})
local second = node("MeshPart", "Seat", {
    MeshId = "http://www.roblox.com/asset?id=" .. longId, TextureID = "42",
    CollisionFidelity = enum("Default"), CanCollide = false,
})
local root = node("Folder", "Props", {}, {
    first, second,
    node("Part", "Leg", {}, {
        node("SpecialMesh", "File", {
            MeshType = enum("FileMesh"), MeshId = longId,
            TextureId = "https://assetdelivery.roblox.com/v1/asset/?id=42",
        }),
        node("SpecialMesh", "Sphere", { MeshType = enum("Sphere"), MeshId = "9", TextureId = "9" }),
    }),
    node("UnionOperation", "Rail", { TriangleCount = 71, CollisionFidelity = enum("Box") }),
    node("UnionOperation", "Unmeasured", { CollisionFidelity = enum("Hull") }),
    node("MeshPart", "A/B[2]#%", {
        MeshId = "https://bad.example/asset?id=42", TextureID = "rbxassetid://42?version=1",
    }),
    node("Decal", "Sign", maps({ ColorMapContent = uri("49"), Transparency = 0.3 })),
    node("Beam", "Light", { Texture = "rbxassetid://44" }),
    node("Trail", "Tail", { Texture = "rbxassetid://45" }),
    node("ParticleEmitter", "Spray", { Texture = "rbxassetid://45" }),
})
freezeTree(root)
local dataModel = service(function()
    return {
        Sizes = { Triangles = 123, Drawcalls = 20 },
        Children = {
            { Name = "Transparent", Sizes = { Triangles = 23, Drawcalls = 4 } },
            { Name = "Opaque", Sizes = { Triangles = 100, Drawcalls = 16 } },
        },
    }
end)
local report = emit(dataModel, root, 3, true)
assert(report.visited == 15 and report.parts == 6)
assert(report.mesh.ids == 1 and report.mesh.repeated == 1 and report.mesh.placements == 3)
local mesh = report.mesh.groups[1]
assert(mesh.id == longId and mesh.faces == nil and mesh.references == 3)
assert(mesh.paths[1] == "Props/Seat#MeshContent" and mesh.paths[2] == "Props/Seat[2]#MeshId")
assert(mesh.collisionCandidates == 2)
assert(report.mesh.unresolved.count == 1 and report.texture.unresolved.count == 1)
assert(report.mesh.unresolved.paths[1] == "Props/A%2FB%5B2%5D%23%25#MeshId")
assert(report.texture.ids == 4 and report.texture.repeated == 2 and report.texture.omitted == 1)
assert(report.texture.references == 10 and report.texture.placements == 7)
local texture = report.texture.groups[1]
assert(texture.id == "42" and texture.references == 6 and texture.placements == 3)
assert(report.texture.groups[2].id == "45" and report.texture.groups[3].id == "44")
assert(report.review.preciseCollision.count == 1 and report.review.defaultCollision.count == 1)
assert(report.review.unknownCollision.count == 1 and report.collidableCandidates == 1)
assert(report.review.partialTransparency.count == 2 and report.fullyTransparent == 1)
assert(report.review.alphaMode.paths[1] == "Props/Seat/Paint")
assert(report.operations.placements == 2 and report.operations.measured == 1)
assert(report.operations.knownTriangles == 71 and report.operations.largest.path == "Props/Rail")
assert(report.viewport.status == "measured" and report.viewport.passes[1].name == "Opaque")
assert(report.viewport.triangles == 123 and report.viewport.drawCalls == 20)
local subtree = Audit.report(nil, first)
assert(subtree.mesh.placements == 1 and subtree.texture.references == 4)
assert(subtree.texture.placements == 1 and subtree.texture.repeated == 0)

local reads = 0
local editable = node("EditableMesh", "Editable", {
    GetFaces = function()
        reads += 1
        return { 5, 8, 20 }
    end,
})
local image = node("EditableImage", "Paint", { Size = { X = 128, Y = 64 } })
local function linked(object)
    return node("MeshPart", "Link", {
        MeshContent = binding(object), TextureContent = binding(image), CollisionFidelity = enum("Hull"),
    })
end
local broken = node("EditableMesh", "Destroyed", { GetFaces = function() error("destroyed") end })
local bound = node("Folder", "Bound", {}, { linked(editable), linked(editable), linked(broken) })
local objects = emit(service(function() error("denied") end), bound, 5, true)
assert(objects.mesh.objects == 2 and objects.mesh.ids == 0 and objects.mesh.repeated == 1)
assert(reads == 1 and objects.mesh.groups[1].faces == 3 and objects.mesh.groups[2].faces == nil)
assert(objects.texture.objects == 1 and objects.texture.groups[1].width == 128)
assert(objects.texture.groups[1].height == 64 and objects.viewport.status == "unavailable")
local capped = Audit.report(nil, bound, 1)
assert(capped.mesh.omitted == 1 and reads == 2)
local denied = setmetatable({}, { __index = function() error("restricted") end })
local unreadable = Audit.report(nil, node("MeshPart", "Private", {
    MeshContent = denied, TextureContent = none, TextureID = "9",
}))
assert(unreadable.mesh.unresolved.count == 1 and unreadable.texture.ids == 0)
local malformed = service(function() return { Sizes = { Triangles = -1 }, Children = {} } end)
assert(Audit.report(malformed, empty, 1, true).viewport.status == "unavailable")

-- Exercise output bounds and same-name siblings independently of the small fixtures.
local copies = {}
for i = 1, 2000 do
    copies[i] = node("MeshPart", "Item", {
        MeshId = tostring(i % 200 + 1), TextureID = "", CollisionFidelity = enum("Box"),
    })
end
local large = emit(service(nil), node("Folder", "Large", {}, copies), 1)
assert(large.mesh.ids == 200 and large.mesh.repeated == 200 and large.mesh.placements == 2000)
assert(#large.mesh.groups == 1 and large.mesh.omitted == 199)
assert(large.mesh.groups[1].paths[2] == "Large/Item[400]#MeshId")

-- Check hierarchy dispatch and Content access with Lune's offline Roblox types.
-- CollisionFidelity isn't reliably exposed by Lune, so use the frozen fixtures above for that.
local R = require("@lune/roblox")
local model = R.Instance.new("Folder")
model.Name = "Offline"
local part = R.Instance.new("MeshPart")
part.MeshContent = R.Content.fromUri("rbxassetid://1234")
part.TextureContent = R.Content.fromUri("rbxassetid://222")
part.Parent = model
local surface = R.Instance.new("SurfaceAppearance")
surface.ColorMapContent = R.Content.fromUri("rbxassetid://222")
surface.Parent = part
local copy = part:Clone()
copy.Parent = model
local snapshot = emit(service(nil), model)
assert(snapshot.mesh.groups[1].id == "1234" and snapshot.mesh.placements == 2)
assert(snapshot.texture.groups[1].id == "222" and snapshot.texture.placements == 2)
assert(snapshot.texture.references == 4 and snapshot.visited == 5)
assert(copy.Parent == model and part.Parent == model and surface.Parent == part)
