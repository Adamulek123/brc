-- Load and exercise the actual Rojo package with Lune instance data.
local rb = require("@lune/roblox")
local fs = require("@lune/fs")
local process = require("@lune/process")
local luau = require("@lune/luau")
local serde = require("@lune/serde")
local Instance = rb.Instance
local package = rb.deserializeModel(fs.readFile(assert(process.args[1], "Pass BRCAudit.rbxmx")))
local entry = package[1]
assert(#package == 1 and entry.ClassName == "Script" and entry.Name == "BRCAudit" and #entry:GetChildren() == 3)
local function verify(node, file)
	assert(node.Source:gsub("\r", "") == fs.readFile("studio/Audit/" .. file):gsub("\r", ""))
end
verify(entry, "Plugin.server.luau")
local modules = {}
for _, node in entry:GetChildren() do
	assert(node.ClassName == "ModuleScript")
	verify(node, node.Name .. ".luau")
	modules[node.Name] = luau.load(node.Source, {environment = {Enum = rb.Enum}})()
end
function modules.Findings.key(node) return node:GetDebugId() end

local function signal()
	local self = {}
	function self:Connect(fn)
		self.fn = fn
		return {Disconnect = function() self.fn = nil end}
	end
	function self:fire()
		if self.fn then self.fn() end
	end
	return self
end
local events = {}
local function event(node, name)
	local k = node:GetDebugId() .. name
	events[k] = events[k] or signal()
	return events[k]
end
for _, name in {"Activated", "Changed", "AncestryChanged"} do
	rb.implementProperty(if name == "Activated" then "GuiButton" else "Instance", name, function(node)
		return event(node, name)
	end)
end
rb.implementMethod("Instance", "GetPropertyChangedSignal", event)
local widget = Instance.new("DockWidgetPluginGui")
widget.Enabled = false
local toggle = {Click = signal(), SetActive = function() end}
local plugin = {
	Unloading = signal(),
	CreateToolbar = function() return {CreateButton = function() return toggle end} end,
	CreateDockWidgetPluginGuiAsync = function() return widget end,
}
local world = Instance.new("Folder")
world.Name = "Workspace"
local city = Instance.new("Model")
city.Name, city.Parent = "Town", world
local id = "Sign_000000000001"
city:SetAttribute("BRCAsset", id)
local function add(name)
	local part = Instance.new("Part")
	part.Name, part.Anchored, part.CanCollide, part.CanTouch, part.CanQuery = name, true, false, false, false
	part.Parent = city
	return part
end
local target = add("Window")
local control = add("Door")
control.CanQuery = true
local editing, selected, commits = true, {}, 0
local data = serde.encode("json", {exit = 0, result = {schema = "brc.project-audit.v1", assets = {{
	id = id, sha256 = string.rep("a", 64), content_sha256 = string.rep("b", 64),
	triangles = 100000, texture_bytes = 1024, path = "window.glb",
}}}})
local services = {
	RunService = {IsEdit = function() return editing end},
	Selection = {
		Get = function() return selected end, Set = function(_, items) selected = items end,
		SelectionChanged = signal(),
	},
	StudioService = {PromptImportFileAsync = function()
		if data then return {Size = #data, GetBinaryContents = function() return data end} end
	end},
	HttpService = {
		JSONEncode = function(_, obj) return (serde.encode("json", obj):gsub(":%{%}", ":[]")) end,
		JSONDecode = function(_, str) return serde.decode("json", str) end,
	},
	ChangeHistoryService = {
		TryBeginRecording = function() return "ticket" end,
		FinishRecording = function(_, ticket, action)
			assert(ticket == "ticket" and action == rb.Enum.FinishRecordingOperation.Commit)
			commits += 1
		end,
	},
}
local waitHook
luau.load(entry.Source, {environment = {
	plugin = plugin, workspace = world, script = entry,
	require = function(node) return assert(modules[node.Name]) end,
	game = {GetService = function(_, name) return assert(services[name]) end},
	Instance = Instance, Color3 = rb.Color3, UDim2 = rb.UDim2, Vector2 = rb.Vector2, Enum = rb.Enum,
	DockWidgetPluginGuiInfo = {new = function() return {} end},
	task = {wait = function() if waitHook then waitHook() end end},
	os = {clock = (function()
		local now = 0
		return function() now += 0.006 return now end
	end)()},
}})()
local ui = {}
for _, item in widget:GetDescendants() do ui[item.Name] = item end
local function click(name, expected)
	ui[name].Activated:fire()
	local output = ui.Message.Text
	if expected then assert(output:find(expected, 1, true), name .. " · " .. output:sub(1, 200)) end
end
toggle.Click:fire()
assert(widget.Enabled and not ui.Apply.Active)
click("Selection", "Select")
click("Load", "Project loaded")
click("Workspace", "Click a finding")
assert(ui.Summary.Text:find("OVER") and ui.Finding1.Text:find("Sources"), ui.Summary.Text)
click("Finding1", "window.glb")
assert(#selected == 1 and selected[1] == city)
click("Filter")
click("ShowAreas")
click("Finding1", "Use Selection")
click("Selection")
click("Raw")
assert(serde.decode("json", ui.Message.Text).root == "Town")
click("Page")
click("Handoff")
local export = serde.decode("json", ui.Message.Text)
assert(export.schema == "brc.studio-handoff.v1" and export.placements[1].id == id)
click("Page")
click("Replacement", "unique BRCPlacement")
city:SetAttribute("BRCPlacement", "front")
click("Replacement", "existing Sync visual")
local old = Instance.new("Model")
old.Name, old.Parent = "BRCVisual", city
old:SetAttribute("BRCSyncNode", 1)
old:SetAttribute("BRCSyncId", id)
old:SetAttribute("BRCSyncDigest", string.rep("a", 64))
rb.implementMethod("Model", "GetPivot", function() return rb.CFrame.new(5, 6, 7) end)
rb.implementMethod("Model", "GetScale", function() return 1.5 end)
click("Replacement")
local snapshot = serde.decode("json", ui.Message.Text)
assert(snapshot.schema == "brc.replacement-audit.v1" and snapshot.hosts[1].key == "front"
	and snapshot.hosts[1].pivot[3] == 7 and snapshot.hosts[1].scale == 1.5)
click("Page")
old:Destroy()
data = "{}"
click("Load", "successful")
click("Workspace")
assert(not ui.Summary.Text:find("Source matches"))
data = nil
click("Load", "cleared")
ui.Triangles.Text = "-1"
click("Workspace", "whole limits")
ui.Triangles.Text = "100"
local function preview()
	selected = {city}
	click("Selection", "Click a finding")
	click("Filter")
	click("ShowShadows")
	click("Finding1", "CastShadow")
	services.Selection.SelectionChanged:fire()
	assert(ui.Preview.Active and selected[1] == target)
	click("Preview", "true → false")
	assert(ui.Apply.Active and target.CastShadow)
end
preview()
target.Changed:fire()
assert(not ui.Apply.Active)
preview()
selected = {control}
services.Selection.SelectionChanged:fire()
assert(not ui.Apply.Active)
preview()
editing = false
click("Apply", "Edit mode")
assert(commits == 0 and target.CastShadow)
editing = true
preview()
click("Apply", "Studio Undo")
assert(commits == 1 and not target.CastShadow and control.CastShadow and control.CanQuery)
click("Apply")
assert(commits == 1)
for i = 1, 300 do
	local part = Instance.new("MeshPart")
	part.Name, part.MeshContent, part.Parent = string.rep("z", 80), rb.Content.fromUri("rbxassetid://" .. i), city
	part:SetAttribute("BRCAsset", id)
end
waitHook = function()
	widget.Enabled = false
	event(widget, "Enabled"):fire()
end
click("Workspace", "cancelled")
waitHook = nil
toggle.Click:fire()
click("Workspace", "Click a finding")
click("Raw")
local parts = {}
repeat
	table.insert(parts, ui.Message.Text)
	local current, count = ui.Page.Text:match("(%d+) / (%d+)")
	if current == count then break end
	click("Next")
until false
assert(#parts > 1 and serde.decode("json", table.concat(parts)).mesh.ids == 300)
click("Page")
for i = 1, 220 do add("Trim") end
click("Workspace")
assert(ui.Finding10.Visible)
click("Next")
assert(ui.Page.Text:find("2 /"))
click("Back")
assert(ui.Page.Text:find("1 /"))
plugin.Unloading:fire()
assert(not ui.Apply.Active and not ui.Finding1.Visible)
print("Rojo plugin passed · load, selection, areas, limits, paging, export, cancel, stale preview and Edit-only Apply")

-- Check the separately built Edit fixture with simulated history before queuing it.
if process.args[2] then
	local place = rb.deserializePlace(fs.readFile(process.args[2]))
	local fixture = place.ReplicatedStorage.AuditTest
	verify(fixture, "tests/acceptance.luau")
	for _, module in fixture:GetChildren() do verify(module, module.Name .. ".luau") end
	local trim = place.Workspace.AuditFixture.Trim
	local function waypoint() return true, "BRCAudit" end
	services.ChangeHistoryService.GetCanUndo = waypoint
	services.ChangeHistoryService.GetCanRedo = waypoint
	services.ChangeHistoryService.Undo = function() trim.CastShadow = true end
	services.ChangeHistoryService.Redo = function() trim.CastShadow = false end
	selected = {}
	local exercise = luau.load(fixture.Source, {environment = {
		workspace = place.Workspace, script = fixture,
		require = function(node) return assert(modules[node.Name]) end,
		game = {PlaceId = 0, GetService = function(_, name) return assert(services[name]) end},
		task = {wait = function() end, delay = function(_, fn) fn() end},
	}})()
	assert(exercise() == "scheduled")
	local output = exercise()
	local result = serde.decode("json", output)
	assert(result.ok and result.restored and result.raw.parts == 2 and #selected == 0, output)
	print("Edit fixture passed offline with simulated history")
end
