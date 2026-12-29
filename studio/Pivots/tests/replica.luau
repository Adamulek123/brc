-- Unparented, session-only replica. No asset references, import or service writes.
return function(Pivots, tree, capture)
	local root = Instance.new("Model")
	local ok, result = pcall(function()
		local nodes, tokens = {}, {}
		for i, r in capture do
			local item = if i == 1 then root else Instance.new(if r[6] then "MeshPart" else "Model")
			nodes[i] = item
			item.Name = r[2]
			item.Parent = nodes[r[1]]
			local at = CFrame.new(r[3], r[4], r[5])
			if r[6] then
				item.Size = Vector3.new(r[6], r[7], r[8])
				item.CFrame = at
				tokens[item] = tostring(r[9])
			else
				item.WorldPivot = at
			end
		end
		-- Empty MeshParts cannot expose the captured read-only asset properties.
		function Pivots.geometry(part) return part.Size, tokens[part] end
		local history = {}
		function history:TryBeginRecording() return "replica" end
		function history:FinishRecording(_, op) assert(op == Enum.FinishRecordingOperation.Commit) end
		local plan = Pivots.preview(tree, root, capture[1][2])
		assert(#plan.changes == 7 and plan.groups[1].distinct == 1 and plan.groups[2].distinct == 2)
		assert(Pivots.apply(plan, function() return root end, history) == 7)
		local left, right = nodes[3], nodes[8]
		local origin = root:GetPivot()
		assert(left:GetPivot() == origin * CFrame.new(1, 0, 0) and right:GetPivot() == origin * CFrame.new(-1, 0, 0))
		local leaf, grip, other = nodes[5], nodes[7], nodes[10]
		local before, relative = other.CFrame, leaf.CFrame:ToObjectSpace(grip.CFrame)
		local pivot = left:GetPivot()
		local edge = leaf.CFrame:PointToObjectSpace(pivot.Position)
		left:PivotTo(pivot * CFrame.Angles(0, math.rad(90), 0))
		local drift = (leaf.CFrame:PointToWorldSpace(edge) - pivot.Position).Magnitude
		local slip = (leaf.CFrame:ToObjectSpace(grip.CFrame).Position - relative.Position).Magnitude
		assert(drift < 0.0005 and slip < 0.0005 and other.CFrame == before and root:GetPivot() == origin)
		assert(math.abs(leaf.Position.Z - origin.Position.Z) > 0.49)
		return {pivots = 7, drift = drift, slip = slip, otherMoved = false}
	end)
	root:Destroy()
	assert(ok, result)
	return result
end
