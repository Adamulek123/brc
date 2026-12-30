local Hierarchy = require(script.Hierarchy)
local Pivots = require(script.Pivots)
local selection = game:GetService("Selection")
local run = game:GetService("RunService")
local studio = game:GetService("StudioService")
local history = game:GetService("ChangeHistoryService")
local json = game:GetService("HttpService")
local encoding = game:GetService("EncodingService")
local toolbar = plugin:CreateToolbar("BRC Pivots")
local preview = toolbar:CreateButton("BRCPreviewPivots", "Read the verified local GLB and preview changes in Output", "", "Preview pivots")
local apply = toolbar:CreateButton("BRCApplyPivots", "Apply the last pivot preview", "", "Apply pivots")
local pending, busy

local function selected()
	assert(run:IsEdit(), "Stop the playtest first")
	local items = selection:Get()
	assert(#items == 1 and items[1]:IsDescendantOf(workspace), "Select one outer import Model in Workspace")
	return items[1]
end

local function discard()
	pending = nil
	apply.Enabled = false
end

local function action(button, handler)
	button.Click:Connect(function()
		if busy then return end
		busy = true
		local plan = pending
		discard()
		local ok, issue = pcall(handler, plan)
		if not ok then warn("BRC Pivots blocked: " .. tostring(issue)) end
		busy = false
	end)
end

action(preview, function()
	local root = selected()
	local file = studio:PromptImportFileAsync({"glb"})
	if not file then return end
	assert(file.Size <= Hierarchy.maxBytes, "GLB exceeds 16 MiB")
	assert(root == selected(), "Selection changed")
	local bytes = file:GetBinaryContents()
	local tree = Hierarchy.read(bytes, json)
	local filename = assert(file.Name:match("^(.+)%.[gG][lL][bB]$"), "Choose the original GLB")
	local plan = Pivots.preview(tree, root, filename)
	local digest = encoding:ComputeStringHash(bytes, Enum.HashAlgorithm.Sha256)
	print("BRC Pivots · GLB SHA-256 " .. digest:gsub(".", function(b) return ("%02x"):format(string.byte(b)) end))
	print(("BRC Pivots · %s · %d parts · %d pivot changes"):format(root:GetFullName(), #plan.parts, #plan.changes))
	for _, row in plan.changes do
		print(row.model:GetFullName(), row.before.Position, "→", row.target.Position)
	end
	for _, group in plan.groups do
		if group.count > 1 then
			local report = if group.distinct > 1 then warn else print
			report(("%s: %d placements, %d distinct mesh references. References unchanged.")
				:format(group.name, group.count, group.distinct))
		end
	end
	if #plan.changes > 0 then
		print("Check these changes before choosing Apply pivots. Only Model.WorldPivot will change.")
		pending = plan
		apply.Enabled = true
	end
end)

action(apply, function(plan)
	assert(plan, "Preview the selection first")
	local count = Pivots.apply(plan, selected, history)
	print(("Restored %d model pivots. Use Studio Undo to revert."):format(count))
end)

discard()
selection.SelectionChanged:Connect(discard)
