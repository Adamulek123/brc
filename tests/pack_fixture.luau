local R = require("@lune/roblox")
local C, V = R.CFrame, R.Vector3
local function noop() end
local function connect(signal, callback)
    signal.fire = callback
    return {Disconnect = function() signal.fire = nil end}
end

return function(path, placements, distance, fixed)
    local world = {Heartbeat = {Connect = connect}, clones = 0, swaps = 0}
    local source = {
        kind = "pack", version = 1, lod_distance = distance, maps = {},
        assets = {{maps = {}, parts = {{mesh = 1}}}},
        groups = {{asset = 1, placements = placements}},
        meshes = {{pose = "", indices = {}, far = if fixed then nil else {}}},
    }
    local function clone()
        world.clones += 1
        assert(world.clones ~= world.failAt, "clone failed")
        local part = {Destroy = function()
            world.swaps += 1
            if world.onDestroy then world.onDestroy() end
        end}
        if world.onParent then
            setmetatable(part, {__newindex = function(self, key, value)
                rawset(self, key, value)
                if key == "Parent" and world.onParent then world.onParent() end
            end})
        end
        return part
    end
    local services = {
        RunService = world,
        HttpService = {JSONDecode = function() return source end},
        EncodingService = {Base64Decode = function(_, data) return data end},
        AssetService = {
            CreateEditableMesh = function() return {Destroy = noop} end,
            CreateMeshPartAsync = function() return {Destroy = noop, Clone = clone} end,
            CreateSurfaceAppearanceAsync = function() return {Destroy = noop, Clone = function() return {} end} end,
        },
    }
    local env = {
        workspace = world, CFrame = C, Vector3 = V, Vector2 = R.Vector2, Color3 = R.Color3, Enum = R.Enum,
        Content = {fromObject = function(mesh) return mesh end},
        Instance = {new = function() return {Destroying = {Connect = connect}, Destroy = noop} end},
        game = {GetService = function(_, key) return services[key] end},
        script = {FindFirstChildWhichIsA = function() return {Value = "", GetChildren = function() return {} end} end},
    }
    local create = require("@lune/luau").load(require("@lune/fs").readFile(path), {environment = env})()
    return create, world
end
