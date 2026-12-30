-- Only edit explicitly previewed shadow casters. Physics stays untouched.
local Shadows = {}

function Shadows.eligible(part)
	return (part.ClassName == "Part" or part.ClassName == "MeshPart")
		and part.Anchored and not part.Locked and part.CastShadow
		and not part.CanCollide and not part.CanTouch and not part.CanQuery
		and part.Transparency < 1
end

local stale = "Preview expired. Scan and preview again."

local function snapshot(part, world)
	local chain = {}
	local node = part
	while node ~= world do
		assert(node and not node:FindFirstChildOfClass("PackageLink"), "Outside Workspace or linked package")
		table.insert(chain, {node, node.Name})
		node = node.Parent
	end
	return {part = part, chain = chain, cf = part.CFrame, size = part.Size, alpha = part.Transparency}
end

local function check(row, world, value)
	local part = row.part
	assert(part.CastShadow == value and part.CFrame == row.cf and part.Size == row.size
		and part.Transparency == row.alpha, stale)
	local current = snapshot(part, world)
	assert(#current.chain == #row.chain, stale)
	for i, entry in current.chain do
		assert(entry[1] == row.chain[i][1] and entry[2] == row.chain[i][2], stale)
	end
	assert(part.Anchored and not part.Locked and not part.CanCollide and not part.CanTouch
		and not part.CanQuery, stale)
end

local function selected(plan, selection)
	local picked = selection:Get()
	assert(#picked == #plan.rows, stale)
	for i, row in plan.rows do assert(row.part == picked[i], stale) end
end

function Shadows.preview(parts, world, selection)
	assert(#parts >= 1 and #parts <= 20, "Choose one shadow batch")
	local plan = {rows = {}}
	local lines = {"CastShadow   true → false", "Check lost shading in a local copy. Undo restores shadows."}
	for _, part in parts do
		assert(Shadows.eligible(part), stale)
		table.insert(plan.rows, snapshot(part, world))
		table.insert(lines, part:GetFullName())
	end
	selected(plan, selection)
	return plan, table.concat(lines, "\n")
end

function Shadows.apply(plan, world, selection, history, guard)
	assert(not plan.used, stale)
	plan.used = true
	guard()
	selected(plan, selection)
	for _, row in plan.rows do check(row, world, true) end
	local ticket = assert(history:TryBeginRecording("BRCAudit", "Disable decorative shadows"), "Undo unavailable")
	local started = 0
	local ok, problem = pcall(function()
		for i, row in plan.rows do
			guard()
			selected(plan, selection)
			check(row, world, true)
			started = i
			row.part.CastShadow = false
		end
		guard()
		selected(plan, selection)
		for _, row in plan.rows do check(row, world, false) end
		history:FinishRecording(ticket, Enum.FinishRecordingOperation.Commit)
	end)
	if not ok then
		local errors = {tostring(problem)}
		local function recover(fn)
			local restored, message = pcall(fn)
			if not restored then table.insert(errors, tostring(message)) end
		end
		recover(function() history:FinishRecording(ticket, Enum.FinishRecordingOperation.Cancel) end)
		for i = started, 1, -1 do
			recover(function()
				local part = plan.rows[i].part
				if not part.CastShadow then part.CastShadow = true end
			end)
		end
		-- A restore callback can change a part restored earlier in the batch.
		for i = 1, started do
			recover(function()
				assert(plan.rows[i].part.CastShadow, "Shadow was not restored")
			end)
		end
		if #errors > 1 then
			table.insert(errors, 1, "Rollback failed. Discard the local copy.")
		end
		error(table.concat(errors, "\n"), 0)
	end
	return started
end

return Shadows
