-- Run in an isolated local Studio benchmark in Edit mode. Put the generated
-- BRCQuality ModuleScript in ReplicatedStorage. No imports or playtest needed.
local RS = game:GetService("ReplicatedStorage")
assert(game:GetService("RunService"):IsEdit() and game.PlaceId == 0)
assert(#game:GetService("CollectionService"):GetTagged("BRCProp") == 0)
local runtime = RS.BRCQuality.Source
local first = assert(runtime:find("local RunService", 1, true))
local test = Instance.new("Folder")
test.Name = "BRC test anchors"
test.Parent = workspace
local m = Instance.new("ModuleScript")
m.Name = "QualityTest"
m.Source = 'local catalog = {prop = {Low = "L", Medium = "M", High = "H"}}\n' .. runtime:sub(first)
m.Parent = RS
local set
local ok, result = pcall(function()
	local names = {"L", "M", "H"}
	for i, name in names do
		local template = Instance.new("Model")
		template.Name = name
		local part = Instance.new("MeshPart")
		part.CFrame = CFrame.new(0, i, 0)
		part.Parent = template
		template.WorldPivot = CFrame.new()
		template.Parent = m
	end
	local Q = require(m)
	local anchors = {}
	for i = 1, 100 do
		local a = Instance.new("Part")
		a.Anchored, a.Transparency, a.CanCollide = true, 1, true
		a.CFrame = CFrame.new(i * 4, -50, 0) * CFrame.Angles(0, 0.4, 0)
		a:SetAttribute("BRCAsset", "prop")
		if i < 10 then a:SetAttribute("BRCGroup", "near") end
		a:AddTag("BRCProp")
		a.Parent = test
		anchors[i] = a
	end
	set = Q.start()
	local function drain()
		local ticks, maxTime, total = 0, 0, 0
		while set.dirty or set.cursor <= #set.items do
			local before = os.clock()
			local n = #set.visuals:GetChildren()
			set:_step(0)
			local d = (os.clock() - before) * 1000
			assert(#set.visuals:GetChildren() <= n + 4)
			ticks += 1
			assert(ticks < 200)
			maxTime = math.max(maxTime, d)
			total += d
		end
		return {ticks = ticks, totalMs = total, maxMs = maxTime, models = #set.visuals:GetChildren()}
	end
	local out = {first = drain()}
	local a = anchors[1]
	assert(set:GetQuality(a) == "Medium")
	assert(not pcall(Q.start))
	local visual = set.byAnchor[a].visual
	local part = visual:FindFirstChildWhichIsA("BasePart")
	assert(not part.CanQuery and not part.CanTouch and not part.CanCollide and a.CanCollide)
	assert(visual:GetPivot():FuzzyEq(a.CFrame, 0.0001))
	set:SetQuality("High")
	out.bulk = drain()
	assert(out.first.ticks >= 25 and out.bulk.ticks >= 25)
	assert(set:GetQuality(a) == "High" and visual.Parent == nil)
	set:SetQuality("Low", "near")
	set:SetQuality("Medium", a)
	drain()
	assert(set:GetQuality(a) == "Medium" and set:GetQuality(anchors[2]) == "Low" and set:GetQuality(anchors[10]) == "High")
	local function sample(frames, dt)
		for _ = 1, frames do set:_step(dt) end
		drain()
	end
	sample(160, 1/20)
	assert(set:GetQuality() == "High" and set:GetQuality(a) == "Medium")
	set:SetQuality("Auto")
	set:SetQuality(nil, "near")
	set:SetQuality(nil, a)
	drain()
	assert(set:GetQuality(a) == "Low", "slow")
	sample(50, 1/10)
	sample(980, 1/60)
	assert(set:GetQuality(a) == "Medium", "recovery")
	sample(10, 1)
	assert(set:GetQuality(a) == "Medium", "hitches")
	for i = 1, 12 do
		set:SetQuality(if i % 2 == 0 then "High" else "Medium")
		drain()
		assert(#set.visuals:GetDescendants() == 200)
	end
	set:SetQuality("Medium", a)
	drain()
	local incomplete = set.byAnchor[a].visual
	local unaffected = set.byAnchor[anchors[2]].visual
	local late = Instance.new("MeshPart")
	late.Name = "LatePart"
	late.Parent = m:FindFirstChild("M")
	task.wait()
	drain()
	assert(incomplete.Parent == nil and set.byAnchor[a].visual:FindFirstChild("LatePart"), "late part")
	assert(set.byAnchor[anchors[2]].visual == unaffected, "unrelated template")
	late:Destroy()
	task.wait()
	drain()
	assert(not set.byAnchor[a].visual:FindFirstChild("LatePart"), "removed part")
	assert(set.byAnchor[anchors[2]].visual == unaffected, "unrelated removal")
	local medium = m.M
	medium.Name = "OldMedium"
	task.wait()
	drain()
	assert(set:GetQuality(a) == "Low", "renamed template")
	medium.Name = "M"
	task.wait()
	drain()
	assert(set:GetQuality(a) == "Medium", "restored name")
	set:SetQuality(nil, a)
	drain()
	local hi = m:FindFirstChild(names[3])
	hi.Parent = nil
	task.wait()
	set:SetQuality("High")
	drain()
	local now, want = set:GetQuality(a)
	assert(now == "Medium" and want == "High", "fallback")
	hi:Destroy()
	local low = m:FindFirstChild(names[1])
	low:Destroy()
	task.wait()
	set:SetQuality("Low")
	drain()
	assert(set:GetQuality(a) == nil and #set.visuals:GetChildren() == 0, "no upgrade")
	set:SetQuality("Medium")
	drain()
	a.CFrame = CFrame.new(8, -20, 4)
	task.wait()
	assert(set.byAnchor[a].visual:GetPivot():FuzzyEq(a.CFrame, 0.0001), "follow")
	a:RemoveTag("BRCProp")
	task.wait()
	assert(set:GetQuality(a) == nil and #set.visuals:GetChildren() == 99, "removed")
	drain()
	-- Replace the last entry after the scan has already passed it.
	set.items[#set.items].anchor:RemoveTag("BRCProp")
	task.wait()
	assert(#set.items == 98)
	a:AddTag("BRCProp")
	task.wait()
	drain()
	assert(set:GetQuality(a) == "Medium" and #set.visuals:GetChildren() == 99, "replacement")
	set:Destroy()
	set:Destroy()
	assert(set.visuals.Parent == nil and #set.items == 0)
	return out
end)
if set then set:Destroy() end
m:Destroy()
test:Destroy()
assert(ok, tostring(result))
return result
