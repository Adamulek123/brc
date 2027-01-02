local Audit = require(script.Audit)
local Findings = require(script.Findings)
local Shadows = require(script.Shadows)
local selection = game:GetService("Selection")
local history = game:GetService("ChangeHistoryService")
local run = game:GetService("RunService")
local studio = game:GetService("StudioService")
local json = game:GetService("HttpService")

local toggle = plugin:CreateToolbar("BRC Audit"):CreateButton("BRCAudit", "Inspect local asset costs", "", "Audit")
toggle.ClickableWhenViewportHidden = true
local widget = plugin:CreateDockWidgetPluginGuiAsync("BRCAudit1",
	DockWidgetPluginGuiInfo.new(Enum.InitialDockState.Right, false, false, 460, 750, 380, 540))
widget.Title = "BRC Audit · Local review"

local rgb = Color3.fromRGB
local base, panel, ink, muted = rgb(24, 28, 36), rgb(44, 51, 64), rgb(242, 245, 249), rgb(183, 199, 215)
local accent, warning = rgb(18, 106, 98), rgb(255, 202, 120)
local function control(parent, class, name, text, y, height, column, columns)
	local item = Instance.new(class)
	item.Name = name
	item.BorderSizePixel = 0
	item.BackgroundColor3 = panel
	local n = columns or 1
	item.Position = UDim2.new(((column or 1) - 1) / n, 5, 0, y)
	item.Size = UDim2.new(1 / n, -10, 0, height)
	if text then
		item.Text, item.TextSize, item.TextColor3 = text, 15, ink
		item.Font = Enum.Font.SourceSans
		item.TextWrapped = true
		if class == "TextLabel" then
			item.BackgroundTransparency = 1
			item.TextColor3 = muted
		elseif class == "TextBox" then
			item.ClearTextOnFocus = false
		elseif class == "TextButton" then
			item.Active = true
		end
	end
	item.Parent = parent
	return item
end

local frame = control(widget, "Frame", "Review", nil, 0, 0)
frame.Position, frame.Size, frame.BackgroundColor3 = UDim2.new(), UDim2.fromScale(1, 1), base
local function button(name, text, y, column, count)
	return control(frame, "TextButton", name, text, y, 30, column, count)
end
local all = button("Workspace", "Workspace", 6, 1, 3)
local selected = button("Selection", "Selection", 6, 2, 3)
local load = button("Load", "Open project", 6, 3, 3)
all.BackgroundColor3, selected.BackgroundColor3 = accent, accent
control(frame, "TextLabel", "TriangleLimit", "Triangle limit", 39, 19, 1, 2)
control(frame, "TextLabel", "TextureLimit", "RGBA8 limit · MiB", 39, 19, 2, 2)
local triangles = control(frame, "TextBox", "Triangles", "16000", 60, 26, 1, 2)
local mib = control(frame, "TextBox", "MiB", "16", 60, 26, 2, 2)
local summary = control(frame, "TextLabel", "Summary", "", 88, 98)
summary.TextSize = 14
local filter = button("Filter", "All findings ▸", 188, 1, 4)
local raw = button("Raw", "Raw JSON", 188, 2, 4)
local export = button("Handoff", "CLI handoff", 188, 3, 4)
local replace = button("Replacement", "Replacement", 188, 4, 4)

local function scroll(name, y, offset, height)
	local view = control(frame, "ScrollingFrame", name, nil, 0, 0)
	view.Position = UDim2.new(0, 5, y, offset)
	view.Size = height
	view.BackgroundColor3 = base
	view.ScrollBarThickness = 6
	view.CanvasSize = UDim2.new()
	view.AutomaticCanvasSize = Enum.AutomaticSize.Y
	return view
end
local list = scroll("Findings", 0, 224, UDim2.new(1, -10, 1, -406))
local bottom = scroll("Details", 1, -140, UDim2.new(1, -10, 0, 98))
local detail = control(bottom, "TextBox", "Message", "Edit mode only. No asset downloads or uploads.", 0, 92)
detail.TextXAlignment, detail.TextYAlignment = Enum.TextXAlignment.Left, Enum.TextYAlignment.Top
detail.AutomaticSize, detail.TextEditable, detail.MultiLine = Enum.AutomaticSize.Y, false, true
detail.BackgroundTransparency = 1
local previous = button("Back", "Previous", 0, 1, 3)
local pages = button("Page", "0 / 0", 0, 2, 3)
local nextPage = button("Next", "Next", 0, 3, 3)
local preview = button("Preview", "Preview shadows", 0, 1, 2)
local apply = button("Apply", "Apply preview", 0, 2, 2)
for _, item in {previous, pages, nextPage, preview, apply} do
	local pos = item.Position
	item.Position = UDim2.new(pos.X.Scale, pos.X.Offset, 1, if item == preview or item == apply then -36 else -177)
end

local result, index, active, plan, chunks, busy, menu
local epoch, page, tab = 0, 1, 1
local rows, buttons, watched, options = {}, {}, {}, {}
local filters = {"All", "Areas", "Cost", "Sources", "Physics", "Reuse", "Unknown", "Shadows"}
local pageSize = 10

local function message(text, failed)
	detail.Text = text
	detail.TextColor3 = if failed then warning else ink
	bottom.CanvasPosition = Vector2.zero
end

local function enable(item, on)
	item.Active, item.AutoButtonColor = on, on
	item.BackgroundColor3 = if on then accent else panel
	item.TextColor3 = if on then ink else muted
end

local function discard()
	for _, connection in watched do connection:Disconnect() end
	table.clear(watched)
	plan, active = nil, nil
	enable(preview, false)
	enable(apply, false)
	apply.Text = "Apply preview"
end

local function invalidate()
	if active then
		discard()
		message("Selection or target changed. Choose the finding again.", true)
	end
end

local function edit()
	assert(run:IsEdit() and widget.Enabled, "Return to Edit mode and reopen Audit")
end

local function action(item, fn)
	item.Activated:Connect(function()
		if busy or not item.Active then return end
		busy = true
		local ok, err = pcall(function()
			edit()
			fn()
		end)
		if not ok then
			discard()
			message(tostring(err), true)
		end
		busy = false
	end)
end

local function choose(row)
	discard()
	local targets = {}
	for i = 1, math.min(100, #row.nodes) do
		local node = row.nodes[i]
		assert(node:IsDescendantOf(workspace), "Object moved. Scan again.")
		table.insert(targets, node)
	end
	selection:Set(targets)
	message(row.title .. "\n" .. row.detail .. (if #row.nodes > 100 then "\nShowing first 100. Narrow the scope." else ""))
	if row.category == "Shadows" then
		active = targets
		enable(preview, true)
	end
end

for i = 1, pageSize do
	local item = control(list, "TextButton", "Finding" .. i, "", (i - 1) * 55, 50)
	item.Size = UDim2.new(1, -18, 0, 50)
	item.TextTruncate = Enum.TextTruncate.AtEnd
	buttons[i] = item
	action(item, function()
		local row = rows[(page - 1) * pageSize + i]
		if row and not chunks and not menu then choose(row) end
	end)
end

local function draw(number)
	discard()
	menu = false
	for _, option in options do option.Visible = false end
	local count = if chunks then #chunks else math.ceil(#rows / pageSize)
	page = math.clamp(number, 1, math.max(1, count))
	pages.Text = if chunks then "Close · " .. page .. " / " .. count else (if count == 0 then 0 else page) .. " / " .. count
	pages.Active, pages.AutoButtonColor = chunks ~= nil, chunks ~= nil
	previous.Active, nextPage.Active = page > 1, page < count
	previous.TextColor3 = if previous.Active then ink else muted
	nextPage.TextColor3 = if nextPage.Active then ink else muted
	filter.Text = filters[tab] .. " · " .. #rows .. " ▸"
	list.Visible = not chunks
	if chunks then
		summary.Text = ("Copy JSON · %d of %d\nSelect all text below and copy. Join each chunk in order without separators. Click Close when finished."):format(page, count)
		bottom.Position, bottom.Size = UDim2.new(0, 5, 0, 224), UDim2.new(1, -10, 1, -406)
	elseif result then
		summary.Text = result.summary
	end
	if not chunks then
		bottom.Position, bottom.Size = UDim2.new(0, 5, 1, -140), UDim2.new(1, -10, 0, 98)
	end
	list.CanvasPosition = Vector2.zero
	for i, item in buttons do
		local row = rows[(page - 1) * pageSize + i]
		item.Visible = row ~= nil
		if row then
			item.Text = (if row.rank == 1 then "OVER   " else "") .. row.category .. "    /    " .. row.title
			item.TextColor3 = if row.rank <= 2 then warning else ink
		end
	end
	if chunks then
		message(chunks[page])
		assert(detail.Text == chunks[page], "Text truncated. Narrow the scope.")
	else
		message(if #rows > 0 then "Click a finding to select its objects and read the recommendation."
			else "No findings here. Use the filter to change categories.")
	end
end

local function refresh()
	rows, chunks = {}, nil
	if result then
		for _, row in result.entries do
			if tab == 1 or row.category == filters[tab] then table.insert(rows, row) end
		end
	end
	draw(1)
end

local function clear()
	epoch += 1
	result, tab = nil, 1
	summary.Text = if index then "Project loaded · Scan to match sources"
		else "Scan Workspace or selected roots. Choose Areas to drill down.\nOptional project JSON matches BRCAsset attributes."
	refresh()
end

local function scan(picked)
	clear()
	local start = epoch
	local function limit(field)
		local n = tonumber(field.Text)
		assert(n and n % 1 == 0 and n >= 1 and n <= 1000000000, "Enter whole limits from 1 to 1,000,000,000")
		return n
	end
	local caps = {triangles = limit(triangles), bytes = limit(mib) * 1048576}
	local last = os.clock()
	local function tick(count)
		if os.clock() - last >= 0.005 then
			message(("Scanning %d nodes · Close panel to cancel"):format(count))
			task.wait()
			last = os.clock()
		end
		assert(epoch == start, "Scan cancelled")
		edit()
	end
	local snapshot = Findings.scan(Audit, Shadows, workspace, picked, index, caps, tick)
	tick(snapshot.raw.visited)
	result = snapshot
	summary.Text = result.summary
	refresh()
end

action(all, function() scan(nil) end)
action(selected, function() scan(selection:Get()) end)
action(load, function()
	index = nil
	clear()
	local start = epoch
	local file = studio:PromptImportFileAsync({"json"})
	edit()
	assert(start == epoch, "Open cancelled")
	if not file then message("Project cleared.") return end
	assert(file.Size <= 4 * 1024 * 1024, "Project exceeds 4 MiB")
	local count
	index, count = Findings.index(json:JSONDecode(file:GetBinaryContents()))
	summary.Text = count .. " local sources · Scan to match BRCAsset"
	message("Project loaded. Select an area or scan Workspace.")
end)
for i, category in filters do
	local option = control(list, "TextButton", "Show" .. category, category,
		math.floor((i - 1) / 2) * 41, 36, (i - 1) % 2 + 1, 2)
	options[i] = option
	action(option, function()
		if not menu then return end
		tab = i
		refresh()
	end)
end
action(filter, function()
	if menu then draw(page) return end
	if chunks then refresh() end
	discard()
	menu = true
	list.CanvasPosition = Vector2.zero
	filter.Text = "Close filter"
	previous.Active, nextPage.Active = false, false
	for _, item in buttons do item.Visible = false end
	local counts = {}
	for _, row in if result then result.entries else {} do
		counts[row.category] = (counts[row.category] or 0) + 1
	end
	for i, option in options do
		local n = if i == 1 and result then #result.entries else counts[filters[i]] or 0
		option.Text = filters[i] .. " · " .. n
		option.BackgroundColor3 = if tab == i then accent else panel
		option.Visible = true
	end
	message("Choose a category. Areas selects a Model or Folder for a closer scan.")
end)
action(previous, function() draw(page - 1) end)
action(nextPage, function() draw(page + 1) end)
action(pages, refresh)
local function copy(data)
	chunks = Findings.chunks(json:JSONEncode(data))
	draw(1)
end
action(raw, function() assert(result, "Scan first") copy(result.raw) end)
action(export, function() assert(result, "Scan first") copy(result.handoff) end)
action(replace, function()
	assert(index, "Open the project audit first")
	local picked = selection:Get()
	scan(picked)
	copy(Findings.replacement(result, index, picked, workspace))
end)

action(preview, function()
	assert(active and not plan, "Choose a shadow finding")
	local text
	plan, text = Shadows.preview(active, workspace, selection)
	assert(#text <= 12000, "Preview too long. Select a smaller area.")
	for _, node in active do
		table.insert(watched, node.Changed:Connect(invalidate))
		table.insert(watched, node.AncestryChanged:Connect(invalidate))
	end
	message(text)
	assert(detail.Text == text, "Preview truncated. Select a smaller area.")
	enable(preview, false)
	enable(apply, true)
	apply.Text = "Apply · " .. #active .. " shadows off"
end)
action(apply, function()
	local current = assert(plan, "Preview first")
	clear()
	local start = epoch
	local count = Shadows.apply(current, workspace, selection, history, function()
		edit()
		assert(epoch == start, "Cancelled")
	end)
	message(("Disabled %d shadows locally. Inspect lighting. Studio Undo restores the batch. Scan again."):format(count))
end)

clear()
message("Edit mode · Scan, select a finding and inspect the recommendation. Costs exclude unknowns.")
for _, field in {triangles, mib} do field:GetPropertyChangedSignal("Text"):Connect(clear) end
selection.SelectionChanged:Connect(function()
	if not active then return end
	-- Selection:Set may deliver its own notification after the click returns.
	local picked = selection:Get()
	if #picked ~= #active then invalidate() return end
	for i, node in active do
		if picked[i] ~= node then invalidate() return end
	end
end)
toggle.Click:Connect(function() widget.Enabled = not widget.Enabled end)
widget:GetPropertyChangedSignal("Enabled"):Connect(function()
	toggle:SetActive(widget.Enabled)
	if not widget.Enabled then clear() end
end)
toggle:SetActive(widget.Enabled)
plugin.Unloading:Connect(clear)
