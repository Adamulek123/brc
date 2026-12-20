-- ModuleScript. Pass the compiled Scene module (or its exported function).
-- No uploads. Totals include the whole client and other scene activity.
return function(module,opts,count)
    local Run=game:GetService("RunService")
    local Stats=game:GetService("Stats")
    local Input=game:GetService("UserInputService")
    local running=Run:IsRunning()
    assert(not running or Run:IsClient(),"Run on the client")
    count=count or 120
    assert(count>=30 and count<=1800 and count%1==0)
    local scene=typeof(module)=="Instance" and require(module) or module
    local h
    local function distribution(t)
        table.sort(t)
        return {p50=t[math.ceil(#t*.50)],p95=t[math.ceil(#t*.95)],max=t[#t]}
    end
    local memory=Stats:GetTotalMemoryUsageMb()
    local ok,result=pcall(function()
        local start=os.clock()
        h=scene("new",opts or {live=true})
        local loadMs=(os.clock()-start)*1000
        local times,frames={},{}
        for i=1,30+count do
            local dt=Run.Heartbeat:Wait()
            debug.profilebegin("BRC cloth step")
            local t=os.clock()
            h("step",1/60)
            local elapsed=(os.clock()-t)*1000
            debug.profileend()
            if i>30 then
                table.insert(times,elapsed)
                table.insert(frames,dt*1000)
            end
        end
        local stats=h("stats")
        assert(stats.steps==30+count and stats.pinDrift<.001,"Invalid cloth run")
        local size=workspace.CurrentCamera.ViewportSize
        local steps=distribution(times)
        return {studio=Run:IsStudio(),running=running,touch=Input.TouchEnabled,
            viewport={size.X,size.Y},samples=count,loadMs=loadMs,stepMs=steps,
            heartbeatMs=distribution(frames),points=stats.points,stepBudget60=steps.p95<=1000/60,
            totalBeforeMB=memory,totalMountedMB=Stats:GetTotalMemoryUsageMb()}
    end)
    if h then h("clear") end
    if not ok then error(result) end
    result.totalAfterMB=Stats:GetTotalMemoryUsageMb()
    return result
end
