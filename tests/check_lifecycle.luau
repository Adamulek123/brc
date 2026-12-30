-- Offline packet integrity only. No engine transforms or change history stand-ins.
local rb = require("@lune/roblox")
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local serde = require("@lune/serde")
local args = require("@lune/process").args
local place = rb.deserializePlace(fs.readFile(args[1]))
local test = place:GetService("ReplicatedStorage").Lifecycle
for _, item in place:GetDescendants() do
	assert(not item:IsA("BaseScript"))
	if item:IsA("ModuleScript") then luau.compile(item.Source) end
end
assert(test.Sync.Source:gsub("\r", "") == fs.readFile("studio/Sync/Sync.luau"):gsub("\r", ""))
local Sync = luau.load(test.Sync.Source, {environment = {Vector3 = rb.Vector3}})()
local doors = serde.decode("json", test.Doors.Value)
assert(#doors == 2)
for _, door in doors do
	local index = Sync.index(door.index)
	local file = index.ids[door.index[2][1]]
	assert(file.count == 5 and #door.nodes == 8 and #door.meshes == 3)
	assert(door.nodes[door.root].name == "Entry")
	for _, mesh in door.meshes do
		assert(#mesh.triangles == 12)
		for _, face in mesh.triangles do
			for _, i in face do assert(mesh.vertices[i]) end
		end
	end
end
print("Offline packet decoded, Luau compiled, both Sync indexes accepted")
