-- lune run tests/test_quality.luau [--bench]
-- Lune supplies the instance tree and cloning. Drive engine signals explicitly.
local rb = require("@lune/roblox")
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local C, Instance = rb.CFrame, rb.Instance
local source = fs.readFile("studio/Quality.luau")
local menu = fs.readFile("studio/QualityMenu.client.luau")
luau.compile(fs.readFile("scripts/test_quality.luau"))
local connections = 0
local function signal()
	local event = {}
	function event:Connect(fn)
		assert(not self.fire, "duplicate listener")
		self.fire = fn
		connections += 1
		return {Disconnect = function()
			assert(self.fire)
			self.fire = nil
			connections -= 1
		end}
	end
	return event
end

local signals = {}
local function event(obj, key)
	local id = obj:GetDebugId() .. "/" .. key
	signals[id] = signals[id] or signal()
	return signals[id]
end
for _, key in {"AncestryChanged", "ChildAdded", "ChildRemoved", "DescendantAdded", "DescendantRemoving", "Destroying"} do
	rb.implementProperty("Instance", key, function(obj) return event(obj, key) end)
end
rb.implementMethod("Instance", "GetPropertyChangedSignal", event)
rb.implementMethod("Instance", "GetAttributeChangedSignal", event)
rb.implementMethod("Model", "PivotTo", function(model, cf) model:SetAttribute("Pivot", cf) end)
local function new(kind, name, parent)
	local obj = Instance.new(kind)
	obj.Name = name
	obj.Parent = parent
	return obj
end
local world = new("Workspace", "Workspace")
local camera = new("Camera", "Camera")
camera.CFrame = C.identity
world.CurrentCamera = camera
local folder = new("ModuleScript", "BRCQuality")
local anchors = {}
local heartbeat, added, removed = signal(), signal(), signal()
local services = {
	RunService = {
		Heartbeat = heartbeat,
		IsClient = function() return true end,
		IsRunning = function() return true end,
		IsStudio = function() return false end,
		IsEdit = function() error("Requires PluginOrOpenCloud") end,
	},
	CollectionService = {
		GetTagged = function() return anchors end,
		GetInstanceAddedSignal = function() return added end,
		GetInstanceRemovedSignal = function() return removed end,
	},
}
local env = {
	catalog = {prop = {Low = "L", Medium = "M", High = "H"}, alias = {Low = "L", Medium = "L", High = "L"}},
	game = {GetService = function(_, key) return services[key] end},
	workspace = world, script = folder, warn = function() end,
	Instance = {new = function(kind)
		if kind ~= "BindableEvent" then return Instance.new(kind) end
		local e = signal()
		return {
			Event = e,
			Destroy = function()
				if e.fire then
					e.fire = nil
					connections -= 1
				end
			end,
			Fire = function(_, ...) if e.fire then e.fire(...) end end,
		}
	end},
}
local Q = luau.load(source, {environment = env})()
local live = services.RunService
local studio = table.clone(live)
studio.IsClient = function() return false end
studio.IsStudio = function() return true end
services.RunService = studio
local editQuality = luau.load(source, {environment = env})()
assert(not pcall(editQuality.start) and connections == 0, "running server")
studio.IsRunning = function() return false end
local edit = editQuality.start()
assert(not heartbeat.fire, "Edit fixture must advance explicitly")
edit:Destroy()
assert(connections == 0)
services.RunService = live
local function template(name, count)
	local model = new("Model", name, folder)
	for _ = 1, count do new("MeshPart", "Mesh", model) end
	return model
end
local function anchor()
	local part = new("Part", "Anchor", world)
	part.CFrame = C.identity
	part.Position = rb.Vector3.zero
	part:SetAttribute("BRCAsset", "prop")
	table.insert(anchors, part)
	return part
end
local function drain(q, max)
	local steps = 0
	while q.pending > 0 do
		local before = q.switches
		heartbeat.fire(0)
		steps += 1
		assert(q.switches - before <= (max or 4) and steps < 1000)
	end
	return steps
end

for _, bad in {
	{maxSwaps = 0}, {maxSwaps = 5}, {maxCachedTemplates = -1}, {maxCachedTemplates = 1.5},
	{distance = {medium = 5, low = 6, hysteresis = 1}},
	{distance = {medium = 5, low = math.huge, hysteresis = 1}},
	{distance = {medium = 0/0, low = 10, hysteresis = 1}},
} do
	assert(not pcall(Q.start, "Auto", bad) and connections == 0)
end

local low, medium, high = template("L", 1), template("M", 3), template("H", 12)
new("Script", "Unwanted", medium)
new("WeldConstraint", "Weld", medium)
medium.Mesh:AddTag("BRCProp")
for _ = 1, 100 do anchor() end
local a, last = anchors[1], anchors[100]
local options = {maxSwaps = 2, maxCachedTemplates = 2, distance = {medium = 20, low = 40, hysteresis = 4}}
local q = Q.start("Auto", options)
assert(q.preparations == 0 and not pcall(Q.start))
assert(drain(q, 2) >= 50)
local visual = q.byAnchor[a].visual
assert(q.preparations == 1 and q.hits == 99 and #q.cache == 1)
assert(q:GetQuality(a) == "Medium" and #visual:GetChildren() == 3)
assert(visual.Mesh.Anchored and not visual.Mesh.CanCollide and not visual.Mesh.CanTouch and not visual.Mesh.CanQuery)
assert(not visual.Mesh:HasTag("BRCProp") and medium.Mesh:HasTag("BRCProp"))
assert(not event(high, "DescendantAdded").fire)
for _ = 1, 1200 do heartbeat.fire(1/60) end
drain(q, 2)
assert(q:GetQuality() == "High" and q:GetQuality(last) == "High")
local function move(z, expected)
	camera.CFrame = C.new(0, 0, z)
	heartbeat.fire(0.2)
	drain(q, 2)
	assert(q:GetQuality(a) == expected, tostring(z))
end
move(20, "Medium")
move(19, "Medium")
move(16, "Medium")
move(15, "High")
move(60, "Low")
assert(q.cache[1].name == "H" and q.cache[2].name == "L", "evict the least recently used model")
move(36, "Low")
move(35, "Medium")
move(0, "High")
assert(q.evictions > 0 and #q.cache == 2)
local before = q.switches
for _ = 1, 50 do heartbeat.fire(1/60) end
assert(q.pending == 0 and q.switches == before)
q:TrimCache()
assert(#q.cache == 0 and q.cachedDescendants == 0 and #q.visuals:GetChildren() == 100)
move(41, "Low")
q:SetQuality("High", a)
drain(q, 2)
assert(q:GetQuality(a) == "High" and q:GetQuality(last) == "Low")
camera.CFrame = C.identity
heartbeat.fire(0.2)
drain(q, 2)
assert(q:GetQuality(last) == "High")
q:SetQuality("Low")
for i = 1, 105 do
	q:SetQuality(if i % 2 == 0 then "High" else "Medium", a)
	heartbeat.fire(0)
end
assert(q:GetQuality(last) == "Low", "starved by first anchor")
a:SetAttribute("BRCAsset", "alias")
event(a, "BRCAsset").fire()
drain(q, 2)
visual = q.byAnchor[a].visual
local prepared = q.preparations
q:SetQuality("High", a)
drain(q, 2)
assert(q:GetQuality(a) == "High" and q.byAnchor[a].visual == visual and q.preparations == prepared)
a.CFrame = C.new(1, 2, 3)
event(a, "CFrame").fire()
assert(visual:GetAttribute("Pivot") == a.CFrame)
a:SetAttribute("BRCAsset", "prop")
event(a, "BRCAsset").fire()
drain(q, 2)
local unaffected = q.byAnchor[last].visual
local extra = new("MeshPart", "Late", high)
event(high, "DescendantAdded").fire(extra)
drain(q, 2)
assert(q.byAnchor[a].visual.Late and q.byAnchor[last].visual == unaffected)
extra:Destroy()
event(high, "DescendantRemoving").fire()
drain(q, 2)
assert(not q.byAnchor[a].visual:FindFirstChild("Late"))
local duplicate = template("H", 1)
folder.ChildAdded.fire(duplicate)
drain(q, 2)
local actual, requested = q:GetQuality(a)
assert(actual == "Medium" and requested == "High")
duplicate.Name = "Other"
event(duplicate, "Name").fire()
drain(q, 2)
assert(q:GetQuality(a) == "High")
high.Archivable = false
event(high, "Archivable").fire()
drain(q, 2)
assert(q:GetQuality(a) == "Medium")
high.Archivable = true
event(high, "Archivable").fire()
drain(q, 2)
assert(q:GetQuality(a) == "High")
local empty = template("Empty", 0)
folder.ChildAdded.fire(empty)
env.catalog.incomplete = {Low = "L", High = "Empty"}
a:SetAttribute("BRCAsset", "incomplete")
event(a, "BRCAsset").fire()
drain(q, 2)
assert(q:GetQuality(a) == "Low", "empty High falls past missing Medium")
local arriving = new("MeshPart", "Arriving", empty)
event(empty, "DescendantAdded").fire(arriving)
drain(q, 2)
assert(q:GetQuality(a) == "High" and q.byAnchor[a].visual.Arriving)
a:SetAttribute("BRCAsset", "prop")
event(a, "BRCAsset").fire()
empty.Name = "L"
event(empty, "Name").fire()
drain(q, 2)
assert(q:GetQuality(last) == nil, "never upgrade")
empty.Parent = nil
folder.ChildRemoved.fire(empty)
drain(q, 2)
assert(q:GetQuality(last) == "Low")
removed.fire(last)
added.fire(last)
drain(q, 2)
assert(q:GetQuality(last) == "Low" and #q.items == 100)
q:SetQuality("High")
heartbeat.fire(0)
assert(q.pending > 0)
q:Destroy()
q:Destroy()
assert(not heartbeat.fire and connections == 0 and next(q.entries) == nil and next(q.byAnchor) == nil)
assert(#q.cache == 0 and not world:FindFirstChild("BRCVisuals") and low.Parent == folder)
assert(not pcall(q.SetQuality, q, "Auto"))
table.clear(anchors)
a = anchor()
local b = anchor()
a:SetAttribute("BRCGroup", "Market")
b:SetAttribute("BRCGroup", "Market")
q = Q.start("High")
q:SetQuality("Auto", "Market")
q:SetQuality("High", a)
drain(q)
assert(q:GetQuality(a) == "High" and q:GetQuality(b) == "Medium")
for _ = 1, 200 do heartbeat.fire(1) end
for _ = 1, 110 do heartbeat.fire(1/20) end
assert(q:GetQuality("Market") == "Medium")
for _ = 1, 50 do heartbeat.fire(1/20) end
drain(q)
assert(q:GetQuality() == "High" and q:GetQuality(b) == "Low")
q:SetQuality(nil, a)
drain(q)
assert(q:GetQuality(a) == "Low")
q:SetQuality(nil, "Market")
drain(q)
assert(q:GetQuality(a) == "High")
a.Parent = folder
event(a, "AncestryChanged").fire()
assert(q:GetQuality(a) == nil)
a.Parent = world
event(a, "AncestryChanged").fire()
drain(q)
assert(q:GetQuality(a) == "High")
q:Destroy()
assert(connections == 0)
table.remove(anchors)

local oversized = template("Huge", 257)
template("A", 130)
template("B", 130)
env.catalog.large = {Low = "A", Medium = "B"}
env.catalog.huge = {Low = "Huge"}
a:SetAttribute("BRCAsset", "large")
q = Q.start("Low")
drain(q)
q:SetQuality("Medium")
drain(q)
assert(#q.cache == 1 and q.evictions == 1 and q.cachedDescendants == 130)
q:TrimCache()
a:SetAttribute("BRCAsset", "huge")
event(a, "BRCAsset").fire()
drain(q)
assert(q:GetQuality(a) == "Low" and #q.cache == 0)
removed.fire(a)
assert(#q.items == 0)
folder.Destroying.fire()
assert(connections == 0 and oversized.Parent == folder)

-- Exercise the shipped LocalScript, including button state and teardown.
local playerGui = new("Folder", "PlayerGui")
local module = {Destroying = signal()}
local localScript = {Destroying = signal()}
services.Players = {LocalPlayer = {WaitForChild = function() return playerGui end}}
services.ReplicatedStorage = {WaitForChild = function() return module end}
local clicks = {}
rb.implementProperty("GuiButton", "Activated", function(button)
	local click = {}
	clicks[button.Name] = click
	function click:Connect(fn) self.fire = fn end
	return click
end)
a:SetAttribute("BRCAsset", "prop")
local ui = luau.load(menu, {environment = {
	game = env.game, script = localScript, Instance = Instance,
	Vector2 = rb.Vector2, Color3 = rb.Color3, UDim2 = rb.UDim2,
	require = function(value) assert(value == module) return Q end,
}})
for _, destroy in {localScript.Destroying, module.Destroying} do
	ui()
	local gui = playerGui.PropQuality
	assert(gui.Auto.Text == "Auto · Medium" and not gui.ResetOnSpawn)
	clicks.High.fire()
	heartbeat.fire(0)
	assert(gui.Auto.Text == "Auto" and world.BRCVisuals.H)
	clicks.Auto.fire()
	heartbeat.fire(0)
	assert(gui.Auto.Text == "Auto · Medium" and world.BRCVisuals.M)
	destroy.fire()
	assert(connections == 0 and #playerGui:GetChildren() == 0)
end
print("Quality lifecycle, sharing, distance and switching checks passed")

-- Timings include Lune instance operations and simulated callbacks. Report
-- work counts separately so the correctness checks never depend on timing.
if require("@lune/process").args[1] ~= "--bench" then return end
for _, count in {1, 10, 100} do
	table.clear(anchors)
	for _ = 1, count do anchor() end
	local function trial(limit)
		local controller = Q.start("Medium", {maxCachedTemplates = limit})
		local start = os.clock()
		local ticks = drain(controller)
		local first = os.clock() - start
		assert(controller.preparations == (if limit == 0 then count else 1))
		start = os.clock()
		for i = 1, 6 do
			controller:SetQuality(if i % 2 == 0 then "Medium" else "High")
			ticks += drain(controller)
		end
		local ms = (os.clock() - start) * 1000
		local stats = controller:GetStats()
		assert(stats.switches == count * 7 and stats.preparations == (if limit == 0 then count * 7 else 2))
		controller:SetQuality("High")
		controller:SetQuality("Medium")
		drain(controller)
		assert(controller.switches == stats.switches and controller.preparations == stats.preparations)
		controller:Destroy()
		assert(connections == 0)
		print(string.format("%d anchors, cache %d, first %.2f ms, six switches %.2f ms, %d ticks, %d preparations, %d hits",
			count, limit, first * 1000, ms, ticks, stats.preparations, stats.hits))
	end
	for _, limit in {0, 4, 4, 0, 0, 4} do trial(limit) end
end
