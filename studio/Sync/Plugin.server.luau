local Sync = require(script.Sync)
local selection = game:GetService("Selection")
local storage = game:GetService("ServerStorage")
local run = game:GetService("RunService")
local history = game:GetService("ChangeHistoryService")
local studio = game:GetService("StudioService")
local json = game:GetService("HttpService")

local toolbar = plugin:CreateToolbar("BRC Sync")
local toggle = toolbar:CreateButton("BRCSync", "Preview and sync local GLB templates", "", "Sync")
toggle.ClickableWhenViewportHidden = true
local widget = plugin:CreateDockWidgetPluginGuiAsync("BRCLocalSync1",
	DockWidgetPluginGuiInfo.new(Enum.InitialDockState.Right, false, false, 440, 540, 340, 350))
widget.Title = "BRC Sync · Local preview"

local function control(class, parent, x, y, width, height, text)
	local ui = Instance.new(class)
	ui.Position = UDim2.fromOffset(x, y)
	ui.Size = UDim2.new(1, width, 0, height)
	ui.BorderSizePixel = 0
	ui.BackgroundColor3 = Color3.fromRGB(43, 48, 57)
	if text then
		ui.Text = text
		ui.TextColor3 = Color3.fromRGB(244, 246, 250)
		ui.Font = Enum.Font.SourceSans
		ui.TextSize = 17
		ui.TextWrapped = true
	end
	ui.Parent = parent
	return ui
end

local frame = control("Frame", widget, 0, 0, 0, 0)
frame.Size = UDim2.fromScale(1, 1)
frame.BackgroundColor3 = Color3.fromRGB(26, 30, 36)
local note = control("TextLabel", frame, 10, 4, -20, 52, "Existing templates only · Studio import may upload meshes and textures even with Upload to Roblox off.")
note.BackgroundTransparency = 1
note.TextSize = 15
local load = control("TextButton", frame, 10, 60, -20, 34, "1   Open sync.json or replacement.json")
local bind = control("TextBox", frame, 10, 102, -20, 34, "")
bind.ClearTextOnFocus = false
bind.PlaceholderText = "Optional asset ID for new placements"
bind.TextSize = 14
local preview = control("TextButton", frame, 10, 144, -20, 34, "2   Preview selection")
local apply = control("TextButton", frame, 10, 186, -20, 34, "3   Apply preview")
local scroll = control("ScrollingFrame", frame, 10, 230, -20, 0)
scroll.Size = UDim2.new(1, -20, 1, -280)
local back = control("TextButton", frame, 10, 0, 0, 30, "Previous")
local forward = control("TextButton", frame, 10, 0, 0, 30, "Next")
back.Size = UDim2.new(0.5, -15, 0, 30)
forward.Size = back.Size
back.Position = UDim2.new(0, 10, 1, -40)
forward.Position = UDim2.new(0.5, 5, 1, -40)
scroll.CanvasSize = UDim2.new()
scroll.AutomaticCanvasSize = Enum.AutomaticSize.Y
scroll.ScrollBarThickness = 6
local output = control("TextBox", scroll, 8, 6, -24, 0, "Open a prepared index, then select anchored placements in Workspace.")
output.TextXAlignment = Enum.TextXAlignment.Left
output.TextYAlignment = Enum.TextYAlignment.Top
output.AutomaticSize = Enum.AutomaticSize.Y
output.TextSize = 15
output.TextEditable = false
output.ClearTextOnFocus = false
output.MultiLine = true

local index, pending, busy
local connections = {}

local pages, page = {}, 1

local function turn(n)
	page = math.clamp(n, 1, #pages)
	output.Text = pages[page]
	scroll.CanvasPosition = Vector2.zero
	back.Visible = page > 1
	forward.Visible = page < #pages
end

local function show(message)
	pages = {message}
	turn(1)
end

local function report(header, rows)
	local count = math.ceil(#rows / 25)
	pages = {}
	for i = 1, count do
		pages[i] = ("%s\nPage %d of %d\n%s"):format(header, i, count,
			table.concat(rows, "\n", 1 + (i - 1) * 25, math.min(i * 25, #rows)))
	end
	turn(1)
end

show(output.Text)
back.Activated:Connect(function() turn(page - 1) end)
forward.Activated:Connect(function() turn(page + 1) end)

local function discard()
	for _, connection in connections do connection:Disconnect() end
	table.clear(connections)
	pending = nil
	apply.Active = false
	apply.AutoButtonColor = false
	apply.BackgroundColor3 = Color3.fromRGB(52, 58, 65)
	apply.Text = "3   Apply preview"
end

local function invalidate()
	if pending then
		discard()
		show("Selection or scene changed. Preview again.")
	end
end

local function action(button, handler)
	button.Activated:Connect(function()
		if busy then return end
		busy = true
		local ok, err = pcall(function()
			assert(run:IsEdit(), "Stop the playtest and return to Edit mode")
			handler()
		end)
		if not ok then
			discard()
			show("Blocked\n" .. tostring(err))
		end
		busy = false
	end)
end

action(load, function()
	discard()
	index = nil
	show("Choose sync.json or replacement.json")
	local file = studio:PromptImportFileAsync({"json"})
	if not file then show("No file loaded.") return end
	assert(file.Size <= 1024 * 1024, "Index exceeds 1 MiB")
	index = Sync.index(json:JSONDecode(file:GetBinaryContents()))
	local names = {}
	for id in index.ids do table.insert(names, id) end
	table.sort(names)
	bind.Text = if #names == 1 and not index.hosts then names[1] else ""
	if index.hosts then
		for i, id in names do
			local source = index.sources[id]
			names[i] = ("%s\nSource → GLB · %d → %d triangles\n%s"):format(id, source.triangles,
				source.output_triangles, source.sha256)
		end
		report(("Select the %d audited hosts · Leave binding blank"):format(index.count), names)
	else
		report("Loaded GLB IDs\nLeave the field blank for existing bindings. Enter one ID to bind new placements.", names)
	end
end)

action(preview, function()
	discard()
	assert(index, "Open sync.json or replacement.json first")
	local plan = Sync.preview(index, storage, workspace, selection:Get(), bind.Text)
	local lines = {}
	local header = ("%d changes · %d unchanged\nOnly BRCVisual is disposable. New bindings set BRCAsset.")
		:format(plan.changes, #plan.rows - plan.changes)
	if index.hosts then
		header = ("Audited hosts · %d replacements · %d unchanged\nCheck BRCPlacement, pivot and template hashes.")
			:format(plan.changes, #plan.rows - plan.changes)
	end
	for i, row in plan.rows do
		local file = row.file
		local size = (file.hi - file.lo) * row.scale
		table.insert(lines, ("\n%d  %s  %s\n%s  ×%g  at %s\n%s → %s  ·  %d meshes  ·  %.3g × %.3g × %.3g studs")
			:format(i, row.action, if row.key then row.key .. " · " .. row.path else row.path, row.id, row.scale, tostring(row.pivot.Position),
				if row.from then row.from else "new", file.sha, file.count, size.X, size.Y, size.Z))
	end
	report(header, lines)
	if plan.changes == 0 then return end
	pending = plan
	for _, entry in plan.watched do
		local node = entry.node
		table.insert(connections, node.Changed:Connect(invalidate))
		table.insert(connections, node.AttributeChanged:Connect(invalidate))
	end
	apply.Active = true
	apply.AutoButtonColor = true
	apply.BackgroundColor3 = Color3.fromRGB(19, 110, 93)
	apply.Text = ("3   Apply %d changes"):format(plan.changes)
end)

action(apply, function()
	local plan = pending
	if not plan then return end
	discard()
	local count = Sync.apply(plan, storage, workspace, selection:Get(), history)
	show(("Placements updated locally · %d. Use Studio Undo to revert this batch.\nCheck the visuals before saving."):format(count))
end)

discard()
selection.SelectionChanged:Connect(invalidate)
bind:GetPropertyChangedSignal("Text"):Connect(invalidate)
toggle.Click:Connect(function() widget.Enabled = not widget.Enabled end)
widget:GetPropertyChangedSignal("Enabled"):Connect(function()
	toggle:SetActive(widget.Enabled)
	if not widget.Enabled then invalidate() end
end)
toggle:SetActive(widget.Enabled)
plugin.Unloading:Connect(discard)
