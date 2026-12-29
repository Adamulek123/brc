-- BRC prefixes this module with the generated catalog of approved GLBs.
local RunService = game:GetService("RunService")
local CollectionService = game:GetService("CollectionService")
local tiers = {"Low", "Medium", "High"}
local active
local Quality = {}
Quality.__index = Quality

local function checkMode(mode)
	assert(mode == "Auto" or table.find(tiers, mode), "Expected Auto, Low, Medium or High")
end

local function drop(item)
	if item.visual then
		item.visual:Destroy()
	end
	item.visual, item.model, item.tier, item.revision = nil, nil, nil, nil
end

local function disconnect(list)
	for _, connection in list do
		connection:Disconnect()
	end
	table.clear(list)
end

function Quality:_remove(anchor)
	local item = self.byAnchor[anchor]
	if not item then return end
	disconnect(item.connections)
	drop(item)
	local last = table.remove(self.items)
	if last ~= item then
		self.items[item.index] = last
		last.index = item.index
		self.cursor = math.min(self.cursor, last.index)
	end
	self.byAnchor[anchor] = nil
end

function Quality:_add(anchor)
	if self.closed or not anchor:IsA("BasePart") or self.byAnchor[anchor] then return end
	local item = {anchor = anchor, index = #self.items + 1}
	self.items[item.index] = item
	self.byAnchor[anchor] = item
	self.cursor = math.min(self.cursor, item.index)
	local function refresh()
		if self.closed then return end
		if not anchor:IsDescendantOf(workspace) then drop(item) end
		self.cursor = math.min(self.cursor, item.index)
	end
	item.connections = {
		anchor.AncestryChanged:Connect(refresh),
		anchor:GetAttributeChangedSignal("BRCAsset"):Connect(refresh),
		anchor:GetAttributeChangedSignal("BRCGroup"):Connect(refresh),
		anchor:GetPropertyChangedSignal("CFrame"):Connect(function()
			if item.visual and item.visual.Parent then item.visual:PivotTo(anchor.CFrame) end
		end),
	}
end

-- nil clears a local override. Auto explicitly follows the performance estimate.
function Quality:SetQuality(mode, target)
	assert(not self.closed, "Quality controller destroyed")
	if mode ~= nil then checkMode(mode) end
	if target == nil then
		assert(mode, "Expected a scene quality")
		if self.mode == mode then return end
		self.mode = mode
	elseif type(target) == "string" then
		if self.groups[target] == mode then return end
		self.groups[target] = mode
	else
		assert(self.byAnchor[target], "Expected a tagged BRCProp anchor")
		if self.byAnchor[target].mode == mode then return end
		self.byAnchor[target].mode = mode
	end
	self.cursor = 1
	if target == nil then self.changed:Fire(self:GetQuality()) end
end

function Quality:_requested(target)
	local mode
	if type(target) == "string" then
		mode = self.groups[target]
	elseif target then
		local item = self.byAnchor[target]
		if not item then return nil end
		mode = item.mode or self.groups[target:GetAttribute("BRCGroup")]
	end
	mode = mode or self.mode
	return if mode == "Auto" then tiers[self.auto] else mode
end

function Quality:GetQuality(target)
	if self.closed then return nil end
	local requested = self:_requested(target)
	if target and type(target) ~= "string" then
		local item = self.byAnchor[target]
		return item and item.tier, requested
	end
	return requested
end

-- Downshift after two slow 2s windows. Recovery needs four good windows.
function Quality:_sample(dt)
	if dt <= 0 or dt > 0.5 then return end
	if self.cooldown > 0 then
		self.cooldown -= dt
		return
	end
	self.elapsed += dt
	self.frames += 1
	if self.elapsed < 2 then return end
	local fps = self.frames / self.elapsed
	self.elapsed, self.frames = 0, 0
	if fps < 27 then
		self.streak = math.min(0, self.streak) - 1
	elseif fps > 48 then
		self.streak = math.max(0, self.streak) + 1
	else
		self.streak = 0
	end
	if self.streak <= -2 or self.streak >= 4 then
		local tier = math.clamp(self.auto + math.sign(self.streak), 1, 3)
		self.streak = 0
		if tier ~= self.auto then
			self.auto, self.cursor, self.cooldown = tier, 1, 6
			if self.mode == "Auto" then self.changed:Fire(tiers[tier]) end
		end
	end
end

function Quality:_warn(key, message)
	if self.warnings[key] then return end
	self.warnings[key] = true
	warn("BRCQuality: " .. message)
end

function Quality:_apply(item)
	local anchor = item.anchor
	if not anchor:IsDescendantOf(workspace) then return false end
	local id = anchor:GetAttribute("BRCAsset")
	local variants = catalog[id]
	local requested = self:_requested(anchor)
	if variants then
		for i = table.find(tiers, requested), 1, -1 do
			local tier = tiers[i]
			local name = variants[tier]
			local model = name and self.templates[name]
			if model and model:IsA("Model") and model.Archivable and model:FindFirstChildWhichIsA("BasePart", true) then
				local revision = self.revisions[model]
				if item.model == model and item.revision == revision and item.visual.Parent then
					item.tier = tier
					return false
				end
				local visual = model:Clone()
				for _, child in visual:GetDescendants() do
					if child:HasTag("BRCProp") then child:RemoveTag("BRCProp") end
					if child:IsA("BasePart") then
						child.Anchored = true
						child.CanCollide = false
						child.CanTouch = false
						child.CanQuery = false
					elseif child:IsA("LuaSourceContainer") or child:IsA("Constraint") or child:IsA("JointInstance") then
						child:Destroy()
					end
				end
				visual:PivotTo(anchor.CFrame)
				drop(item)
				item.visual, item.model, item.tier = visual, model, tier
				item.revision = revision
				visual.Parent = self.visuals
				return true
			elseif name then
				self:_warn(name, "Check the imported Model named " .. name .. " under BRCQuality")
			end
		end
	end
	self:_warn(tostring(id) .. "/" .. requested, "No approved " .. requested .. " or lower model for BRCAsset " .. tostring(id))
	local changed = item.visual ~= nil
	drop(item)
	return changed
end

function Quality:_step(dt)
	if self.closed then return end
	if self.dirty then self:_index() end
	self:_sample(dt)
	local start = os.clock()
	local swaps = 0
	while self.cursor <= #self.items do
		local item = self.items[self.cursor]
		self.cursor += 1
		if self:_apply(item) then swaps += 1 end
		if swaps >= 4 or os.clock() - start >= 0.001 then break end
	end
end

function Quality:_index()
	if self.closed then return end
	self.dirty = false
	table.clear(self.templates)
	disconnect(self.templateConnections)
	for _, model in self.folder:GetChildren() do
		-- With deferred signals a removed part may already have lost its parent.
		-- Observe the template directly so we can invalidate just its copies.
		local function revise()
			self.revisions[model] = (self.revisions[model] or 0) + 1
			self.cursor = 1
		end
		table.insert(self.templateConnections, model.DescendantAdded:Connect(revise))
		table.insert(self.templateConnections, model.DescendantRemoving:Connect(revise))
		table.insert(self.templateConnections, model:GetPropertyChangedSignal("Name"):Connect(function()
			self.dirty = true
		end))
		if self.templates[model.Name] ~= nil then
			self.templates[model.Name] = false
			self:_warn(model.Name, "Duplicate template " .. model.Name .. ". Replace the old model.")
		else
			self.templates[model.Name] = model
		end
	end
	self.cursor = 1
end

function Quality:Destroy()
	if self.closed then return end
	self.closed = true
	active = nil
	disconnect(self.connections)
	disconnect(self.templateConnections)
	while #self.items > 0 do self:_remove(self.items[#self.items].anchor) end
	self.changed:Destroy()
	self.visuals:Destroy()
	table.clear(self.templates)
end

function Quality.start(mode)
	assert(RunService:IsClient() or RunService:IsEdit(), "Start BRCQuality from a LocalScript")
	assert(not active, "Use one BRCQuality controller per client")
	mode = mode or "Auto"
	checkMode(mode)
	local self = setmetatable({
		folder = script, visuals = Instance.new("Folder"), mode = mode,
		auto = 2, elapsed = 0, frames = 0, cooldown = 3, streak = 0,
		templateConnections = {}, items = {}, byAnchor = {}, groups = {}, templates = {}, warnings = {},
		revisions = setmetatable({}, {__mode = "k"}),
	}, Quality)
	self.changed = Instance.new("BindableEvent")
	self.Changed = self.changed.Event
	self.visuals.Name = "BRCVisuals"
	self.visuals.Parent = workspace
	self:_index()
	self.connections = {
		script.ChildAdded:Connect(function(model)
			-- A removed template may have been edited and reattached in one frame.
			self.revisions[model] = (self.revisions[model] or 0) + 1
			self.dirty = true
		end),
		script.ChildRemoved:Connect(function() self.dirty = true end),
		script.Destroying:Connect(function() self:Destroy() end),
		CollectionService:GetInstanceAddedSignal("BRCProp"):Connect(function(anchor) self:_add(anchor) end),
		CollectionService:GetInstanceRemovedSignal("BRCProp"):Connect(function(anchor) self:_remove(anchor) end),
		RunService.Heartbeat:Connect(function(dt) self:_step(dt) end),
	}
	for _, anchor in CollectionService:GetTagged("BRCProp") do self:_add(anchor) end
	active = self
	return self
end

return Quality
