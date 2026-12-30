-- Run only against the prepared disposable Edit place. Sample real frames, including yields.
local Run = game:GetService("RunService")
local Storage = game:GetService("ReplicatedStorage")
local Stats = game:GetService("Stats")
local Tags = game:GetService("CollectionService")
local Render = settings().Rendering
local camera = workspace.CurrentCamera
local old = Render.EditQualityLevel
local keys = {"Vase", "Stove", "Cat"}
local tierModes = {Low=true, Medium=true, High=true, Auto=true}
local function normalize(model)
	local size = model:GetExtentsSize()
	local scale = 10 / math.max(size.X, size.Y, size.Z)
	model:ScaleTo(model:GetScale() * scale)
	model.PrimaryPart = nil
	model.WorldPivot = CFrame.new(model:GetBoundingBox().Position)
end

local function trial(spec, goal)
	if goal then
		local delay=goal-DateTime.now().UnixTimestampMillis
		assert(delay>0 and delay<45000,"missed idle control")
		task.wait(delay/1000)
	end
	local n, distinct, mode = spec.count, spec.distinct, spec.mode
	local quality = Storage.Quality
	local build = require(Storage.BuildMesh)
	local resources = {}
	local controller, root, sample
	local handles, templates, anchors = {}, {}, {}
	local profile = {frames={}, events={}, spec=spec, version=version(), viewport=tostring(camera.ViewportSize),
		startMs=DateTime.now().UnixTimestampMillis, graphics=old.Name, memory={}}
	-- Edit can charge allocations to CoreMemory while the place tags read zero.
	-- Keep the component readings separate. They include editor allocations.
	local core = Stats.PerformanceStats.Memory.CoreMemory
	local function memory()
		return {core["dynamic/mesh"]:GetValue(), core["dynamic/texture"]:GetValue(),
			core["render/texture/local"]:GetValue(), core["render/instanceglob"]:GetValue(),
			Stats.InstanceCount, Stats.FrameRateManager.AverageQualityLevel:GetValue()}
	end
	local rows = profile.frames
	local width = math.ceil(math.sqrt(n))
	local function pose(i)
		return CFrame.new(((i-1)%width - (width-1)/2)*11, (math.floor((i-1)/width) - (width-1)/2)*11, 0)
	end
	local function route(t)
		local a = math.sin(math.pi*t)
		local pos = Vector3.new(0.35*math.sin(2*math.pi*t), 0.25, 1 + a*a) * (13*width)
		camera.CFrame = CFrame.lookAt(pos,Vector3.zero)
		camera.Focus = CFrame.identity
	end
	local function clear()
		if controller then controller:Destroy() controller=nil end
		for _, handle in handles do handle("clear") end
		table.clear(handles)
		table.clear(anchors)
		if root then root:Destroy() root=nil end
	end
	local phase, started, previous
	local function mark(name)
		phase = name
		profile.events[name] = os.clock()-started
	end
	local function waitFrames(count, move)
		for i=1,count do
			if move then route(i/count) end
			Run.PreRender:Wait()
		end
	end
	local function drained()
		return not controller.dirty and controller.cursor > #controller.items and #controller.items == n
	end
	local function check()
		local folder = if controller then controller.visuals else root
		assert(#folder:GetChildren()==n,"missing placements")
		if controller then
			assert(drained() and not next(controller.warnings),"controller incomplete")
			for i, anchor in anchors do
				local actual, wanted = controller:GetQuality(anchor)
				local item = controller.byAnchor[anchor]
				assert(actual==wanted and actual==controller:GetQuality() and item.visual.Parent==folder)
				assert(item.model==templates[anchor:GetAttribute("BRCAsset")..actual])
				assert((item.visual:GetPivot().Position - pose(i).Position).Magnitude < 0.01)
			end
		end
		local count = 0
		for _, part in folder:GetDescendants() do
			if part:IsA("MeshPart") then
				assert(part.Transparency<1 and part.Size.Magnitude>0)
				count+=1
			end
		end
		assert(count==n,"wrong MeshPart count")
		profile[phase.."Count"]=count
		profile[phase.."Tier"]=controller and controller:GetQuality() or mode
	end
	local function drain()
		local deadline=os.clock()+25
		while controller and not drained() do
			assert(os.clock()<deadline,"controller timeout")
			Run.PreRender:Wait()
		end
		waitFrames(2)
	end
	local function mount()
		root=Instance.new("Folder")
		root.Name="Residency"
		root.Parent=workspace
		for i=1,n do
			local key=keys[(i-1)%distinct+1]
			if tierModes[mode] then
				local anchor=Instance.new("Part")
				anchor.Anchored=true
				anchor.CanCollide=false
				anchor.CanQuery=false
				anchor.CanTouch=false
				anchor.Transparency=1
				anchor.CFrame=pose(i)
				anchor:SetAttribute("BRCAsset",key)
				anchor:AddTag("BRCProp")
				anchor.Parent=root
				anchors[i]=anchor
			elseif mode=="Runtime" then
				local handle=require(Storage[key.."Runtime"])("new",{parent=root, shareStatic=true})
				handles[i]=handle
				local model=handle("model")
				normalize(model)
				model:PivotTo(pose(i))
			else
				local clone=templates[key..spec.source]:Clone()
				clone:PivotTo(pose(i))
				clone.Parent=root
			end
		end
		if tierModes[mode] then controller=require(quality).start(mode) end
		drain()
	end
	local function run()
		assert(Run:IsEdit() and game.PlaceId==0 and Stats.MemoryTrackingEnabled)
		assert(#Tags:GetTagged("BRCProp")==0 and #quality:GetChildren()==0)
		assert(not workspace:FindFirstChild("Residency") and not workspace:FindFirstChild("BRCVisuals"))
		assert(old==Enum.QualityLevel.Level10 or old==Enum.QualityLevel.Automatic,"unexpected Edit graphics")
		camera.CameraType=Enum.CameraType.Scriptable
		camera.FieldOfView=55
		route(0)
		waitFrames(15)
		started=os.clock()
		profile.sampleMs=DateTime.now().UnixTimestampMillis
		previous=started
		mark("base")
		sample=Run.PreRender:Connect(function(dt)
			local now=os.clock()
			if camera.ViewportSize.X<100 or camera.ViewportSize.Y<100 or Render.EditQualityLevel~=old
				or tostring(camera.ViewportSize)~=profile.viewport then profile.changed=true end
			local tag=Enum.DeveloperMemoryTag
			table.insert(rows,{phase,now-started,dt*1000,(now-previous)*1000,
				Stats:GetTotalMemoryUsageMb(),Stats:GetMemoryUsageMbForTag(tag.GraphicsMeshParts),
				Stats:GetMemoryUsageMbForTag(tag.GraphicsTexture),Stats:GetMemoryUsageMbForTag(tag.Instances),
				Stats.SceneTriangleCount,Stats.SceneDrawcallCount,Stats.RenderCPUFrameTime*1000,
				Stats.RenderGPUFrameTime*1000,controller and controller:GetQuality() or "-",controller and controller.cursor or 0})
			previous=now
			table.insert(profile.memory,memory())
		end)
		waitFrames(if goal then 360 else 20,true)
		assert(Stats.SceneTriangleCount<256,"stale empty baseline")
		mark("build")
		for i=1,distinct do
			if mode=="Runtime" then continue end
			for _,tier in (if tierModes[mode] then {"Low","Medium","High"} else {spec.source}) do
				local name=keys[i]..tier
				local model=build(Storage[name],spec.fidelity,resources)
				normalize(model)
				templates[name]=model
				local part=model:FindFirstChildWhichIsA("MeshPart",true)
				assert(part.RenderFidelity.Name==spec.fidelity)
				model.Parent=quality
			end
		end
		mark("templates")
		waitFrames(if goal then 120 else 24)
		mark("first")
		mount()
		mark("settle")
		check()
		waitFrames(15)
		mark("route")
		waitFrames(90,true)
		assert(Stats.SceneTriangleCount>256,"missing render")
		if mode=="Auto" or goal then
			mark("adaptive")
			waitFrames(if goal then 960 else 720,true)
			drain()
			check()
		elseif tierModes[mode] then
			mark("swap")
			controller:SetQuality(if mode=="High" then "Low" else "High")
			drain()
			mark("after")
			check()
			waitFrames(20)
		end
		mark("unmount")
		clear()
		waitFrames(15,true)
		assert(Stats.SceneTriangleCount<256,"stale unmount")
		mark("warm")
		mount()
		mark("repeatRoute")
		waitFrames(60,true)
		check()
		mark("cleanup")
		clear()
		for _,resource in resources do resource:Destroy() end
		table.clear(resources)
		table.clear(templates)
		waitFrames(if goal then 240 else 30,true)
		assert(Stats.SceneTriangleCount<256,"stale cleanup")
		assert(not workspace:FindFirstChild("Residency") and not workspace:FindFirstChild("BRCVisuals"))
		assert(#Tags:GetTagged("BRCProp")==0 and #quality:GetChildren()==0)
		assert(not profile.changed and profile.viewport==tostring(camera.ViewportSize) and Render.EditQualityLevel==old)
		assert(#profile.memory==#rows,"missing memory samples")
		profile.complete=true
	end
	local ok,err=xpcall(run,debug.traceback)
	if sample then sample:Disconnect() end
	profile.endMs=DateTime.now().UnixTimestampMillis
	if not ok then
		profile.failure=tostring(err)
		clear()
		for _,resource in resources do resource:Destroy() end
	end
	return profile
end
return trial
