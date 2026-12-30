-- BRC prefixes this module with the generated catalog of approved GLBs.
local RunService = game:GetService("RunService")
local CollectionService = game:GetService("CollectionService")
local tiers = {"Low", "Medium", "High"}
local MAX_DESCENDANTS = 256
local MAX_VISITS = 64
local active
local Quality = {}
Quality.__index = Quality

local function checkMode(mode)
	assert(mode == "Auto" or table.find(tiers, mode), "Expected Auto, Low, Medium or High")
end

local function drop(item)
	local visual = item.visual
	item.visual, item.model, item.tier, item.revision = nil, nil, nil, nil
	if visual then visual:Destroy() end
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
	self.byAnchor[anchor] = nil
	disconnect(item.connections)
	local last = table.remove(self.items)
	if last ~= item then
		self.items[item.index] = last
		last.index = item.index
	end
	self.pending = #self.items
	if self.pending == 0 then self:TrimCache() end
	drop(item)
end

function Quality:_add(anchor)
	if self.closed or not anchor:IsA("BasePart") or self.byAnchor[anchor] then return end
	local item = {anchor = anchor, index = #self.items + 1}
	self.items[item.index] = item
	self.byAnchor[anchor] = item
	self.pending = #self.items
	local function refresh()
		if self.byAnchor[anchor] ~= item then return end
		if not anchor:IsDescendantOf(workspace) then drop(item) end
		self.pending = #self.items
	end
	item.connections = {
		anchor.AncestryChanged:Connect(refresh),
		anchor:GetAttributeChangedSignal("BRCAsset"):Connect(refresh),
		anchor:GetAttributeChangedSignal("BRCGroup"):Connect(refresh),
		anchor:GetPropertyChangedSignal("CFrame"):Connect(function()
			if item.visual and item.visual.Parent then item.visual:PivotTo(anchor.CFrame) end
			if self.distance then self.pending = #self.items end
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
	self.pending = #self.items
	if target == nil then self.changed:Fire(self:GetQuality()) end
end

-- The previous distance band is independent of performance and fallback.
-- Cross a boundary moving out, then come back inside it by the deadband.
function Quality:_distanceTier(item)
	if not self.camera then return 3 end
	local d = (item.anchor.Position - self.camera).Magnitude
	local config = self.distance
	local previous = item.band or 3
	if d >= config.low - (if previous == 1 then config.hysteresis else 0) then return 1 end
	if d >= config.medium - (if previous <= 2 then config.hysteresis else 0) then return 2 end
	return 3
end

function Quality:_requested(target)
	local mode
	local cap = 3
	if type(target) == "string" then
		mode = self.groups[target]
	elseif target then
		local item = self.byAnchor[target]
		if not item then return nil end
		mode = item.mode or self.groups[target:GetAttribute("BRCGroup")]
		cap = item.band or 3
	end
	mode = mode or self.mode
	return if mode == "Auto" then tiers[math.min(self.auto, cap)] else mode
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
			self.auto, self.pending, self.cooldown = tier, #self.items, 6
			if self.mode == "Auto" then self.changed:Fire(tiers[tier]) end
		end
	end
end

function Quality:_warn(key, message)
	if self.warnings[key] then return end
	self.warnings[key] = true
	warn("BRCQuality: " .. message)
end

-- Only detached, sanitized copies are owned by this cache. Imported Models
-- stay in ReplicatedStorage. Live visuals never double as clone sources.
function Quality:_evict(entry)
	if not entry.prototype then return end
	table.remove(self.cache, table.find(self.cache, entry))
	self.cachedDescendants -= entry.size
	entry.prototype:Destroy()
	entry.prototype = nil
	self.evictions += 1
end

function Quality:TrimCache()
	while #self.cache > 0 do self:_evict(self.cache[1]) end
end

function Quality:GetStats()
	return {
		anchors = #self.items, pending = self.pending, switches = self.switches,
		preparations = self.preparations, hits = self.hits, evictions = self.evictions,
		cachedTemplates = #self.cache, cachedDescendants = self.cachedDescendants,
	}
end

-- Maintain name buckets incrementally. A duplicate makes a name unavailable
-- until the ambiguity clears. Only requested Models need descendant listeners.
function Quality:_untrack(model)
	local entry = self.entries[model]
	if not entry then return end
	self.entries[model] = nil
	disconnect(entry.connections)
	self:_evict(entry)
	local bucket = self.templates[entry.name]
	bucket[entry] = nil
	if not next(bucket) then self.templates[entry.name] = nil end
	self.pending = #self.items
end

function Quality:_track(model)
	if self.closed or model.Parent ~= self.folder then return end
	self:_untrack(model)
	local name = model.Name
	local bucket = self.templates[name] or {}
	local existing = next(bucket)
	if existing then self:_evict(existing) end
	local entry = {model = model, name = name, revision = 0}
	self.entries[model] = entry
	self.templates[name] = bucket
	bucket[entry] = true
	entry.connections = {
		model:GetPropertyChangedSignal("Name"):Connect(function()
			if self.entries[model] == entry then self:_track(model) end
		end),
	}
	self.pending = #self.items
end

function Quality:_observe(entry)
	local function revise()
		if self.entries[entry.model] ~= entry then return end
		self:_evict(entry)
		entry.invalid = false
		entry.revision += 1
		self.pending = #self.items
	end
	local model = entry.model
	table.insert(entry.connections, model.DescendantAdded:Connect(revise))
	table.insert(entry.connections, model.DescendantRemoving:Connect(revise))
	table.insert(entry.connections, model:GetPropertyChangedSignal("Archivable"):Connect(revise))
	entry.observed = true
end

local function sanitize(visual)
	if visual:HasTag("BRCProp") then visual:RemoveTag("BRCProp") end
	local children = visual:GetDescendants()
	for _, child in children do
		if child:HasTag("BRCProp") then child:RemoveTag("BRCProp") end
		if child:IsA("BasePart") then
			child.Anchored = true
			child.CanCollide = false
			child.CanTouch = false
			child.CanQuery = false
		elseif child:IsA("LuaSourceContainer") or child:IsA("Constraint") or child:IsA("JointInstance")
			or child:IsA("WeldConstraint") or child:IsA("NoCollisionConstraint") then
			child:Destroy()
		end
	end
	-- Non-archivable descendants can disappear from a clone, including every part.
	assert(visual:FindFirstChildWhichIsA("BasePart", true), "Empty visual")
	return #children
end

function Quality:_clone(entry)
	if entry.prototype then
		local copy = entry.prototype:Clone()
		table.remove(self.cache, table.find(self.cache, entry))
		table.insert(self.cache, entry)
		self.hits += 1
		return copy
	end
	self.preparations += 1
	local visual = entry.model:Clone()
	if not visual then return nil end
	local ok, size = pcall(sanitize, visual)
	if not ok then
		visual:Destroy()
		return nil
	end
	if self.cacheLimit == 0 or size > MAX_DESCENDANTS then return visual end
	while #self.cache >= self.cacheLimit or self.cachedDescendants + size > MAX_DESCENDANTS do
		self:_evict(self.cache[1])
	end
	entry.prototype, entry.size = visual, size
	table.insert(self.cache, entry)
	self.cachedDescendants += size
	return visual:Clone()
end

function Quality:_apply(item)
	local anchor = item.anchor
	if not anchor:IsDescendantOf(workspace) then return false end
	if self.distance then item.band = self:_distanceTier(item) end
	local id = anchor:GetAttribute("BRCAsset")
	local variants = catalog[id]
	local requested = self:_requested(anchor)
	if variants then
		for i = table.find(tiers, requested), 1, -1 do
			local tier = tiers[i]
			local name = variants[tier]
			local bucket = self.templates[name]
			local entry = bucket and next(bucket)
			if entry and not next(bucket, entry) and entry.model:IsA("Model")
				and entry.model.Parent == self.folder and entry.model.Name == name then
				if not entry.observed then self:_observe(entry) end
				if not entry.invalid and entry.model.Archivable then
					if item.model == entry and item.revision == entry.revision and item.visual.Parent == self.visuals then
						item.tier = tier
						return false
					end
					local ok, visual = pcall(self._clone, self, entry)
					if ok and visual then
						visual:PivotTo(anchor.CFrame)
						drop(item)
						if self.byAnchor[anchor] ~= item then
							visual:Destroy()
							return false
						end
						item.visual, item.model, item.tier = visual, entry, tier
						item.revision = entry.revision
						visual.Parent = self.visuals
						return true
					end
					self:_evict(entry)
					entry.invalid = true
				end
			end
			if name then
				self:_warn(name, "Check for one cloneable Model named " .. name .. " under BRCQuality")
			end
		end
	end
	self:_warn("missing", "No approved " .. requested .. " or lower model for BRCAsset " .. tostring(id))
	local changed = item.visual ~= nil
	drop(item)
	return changed
end

function Quality:_step(dt)
	if self.closed then return end
	local start = os.clock()
	self:_sample(dt)
	if self.closed then return end -- A Changed listener may destroy the controller.
	if self.distance then
		self.cameraElapsed += dt
		if self.cameraElapsed >= 0.2 then
			self.cameraElapsed = 0
			local camera = workspace.CurrentCamera
			local position = camera and camera.CFrame.Position
			if position ~= self.camera then
				self.camera = position
				self.pending = #self.items
			end
		end
	end
	-- Invalidation extends a circular scan without rewinding it. Even constant
	-- camera motion or repeated edits to the first anchor cannot starve the last.
	local swaps = 0
	for _ = 1, math.min(self.pending, MAX_VISITS) do
		if self.pending == 0 then break end
		if self.cursor > #self.items then self.cursor = 1 end
		local item = self.items[self.cursor]
		self.cursor += 1
		self.pending -= 1
		if self:_apply(item) then swaps += 1 end
		if swaps >= self.swapLimit or os.clock() - start >= 0.001 then break end
	end
	self.switches += swaps
end

function Quality:Destroy()
	if self.closed then return end
	self.closed = true
	disconnect(self.connections)
	while #self.items > 0 do self:_remove(self.items[#self.items].anchor) end
	for model in self.entries do self:_untrack(model) end
	self.changed:Destroy()
	self.visuals:Destroy()
	table.clear(self.groups)
	table.clear(self.warnings)
	self.folder = nil
	active = nil
end

local function limit(value, default, min, max)
	if value == nil then return default end
	assert(type(value) == "number" and value >= min and value <= max and value % 1 == 0, "Invalid quality limit")
	return value
end

function Quality.start(mode, options)
	-- IsEdit requires plugin permissions. The Edit fixture drives steps itself.
	local running = RunService:IsRunning()
	assert(RunService:IsClient() or (not running and RunService:IsStudio()), "Start BRCQuality from a LocalScript")
	assert(not active, "Use one BRCQuality controller per client")
	if mode == nil then mode = "Auto" end
	checkMode(mode)
	if options == nil then options = {} end
	assert(type(options) == "table", "Expected quality options")
	for key in options do
		assert(key == "distance" or key == "maxSwaps" or key == "maxCachedTemplates", "Unknown quality option")
	end
	local distance = options.distance
	if distance ~= nil then
		assert(type(distance) == "table", "Expected distance settings")
		local m, l, h = distance.medium, distance.low, distance.hysteresis
		assert(type(m) == "number" and type(l) == "number" and type(h) == "number"
			and h > 0 and h < m and m + h < l and l < math.huge, "Invalid distance thresholds or hysteresis")
		distance = {medium = m, low = l, hysteresis = h}
	end
	local self = setmetatable({
		swapLimit = limit(options.maxSwaps, 4, 1, 4),
		cacheLimit = limit(options.maxCachedTemplates, 4, 0, 16),
		distance = distance, cameraElapsed = 0.2,
		folder = script, mode = mode, cursor = 1, pending = 0,
		auto = 2, elapsed = 0, frames = 0, cooldown = 3, streak = 0,
		items = {}, byAnchor = {}, groups = {}, templates = {}, warnings = {},
		entries = {}, cache = {}, cachedDescendants = 0,
		preparations = 0, hits = 0, evictions = 0, switches = 0,
	}, Quality)
	self.changed = Instance.new("BindableEvent")
	self.Changed = self.changed.Event
	self.visuals = Instance.new("Folder")
	self.visuals.Name = "BRCVisuals"
	active = self
	self.connections = {
		script.ChildAdded:Connect(function(model) self:_track(model) end),
		script.ChildRemoved:Connect(function(model) self:_untrack(model) end),
		script.Destroying:Connect(function() self:Destroy() end),
		CollectionService:GetInstanceAddedSignal("BRCProp"):Connect(function(anchor) self:_add(anchor) end),
		CollectionService:GetInstanceRemovedSignal("BRCProp"):Connect(function(anchor) self:_remove(anchor) end),
	}
	if running then
		table.insert(self.connections, RunService.Heartbeat:Connect(function(dt) self:_step(dt) end))
	end
	for _, model in script:GetChildren() do self:_track(model) end
	for _, anchor in CollectionService:GetTagged("BRCProp") do self:_add(anchor) end
	self.visuals.Parent = workspace
	return self
end

return Quality
