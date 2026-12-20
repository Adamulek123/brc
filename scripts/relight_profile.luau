-- LocalScript-callable native material stress test. Leaves global Lighting alone.
return function(module, opts, count)
    local Run=game:GetService("RunService")
    assert(Run:IsClient() and Run:IsRunning(),"Run on a live client")
    local Stats=game:GetService("Stats")
    local Input=game:GetService("UserInputService")
    local scene=typeof(module)=="Instance" and require(module) or module
    count=count or 120
    assert(count>=30 and count<=1800 and count%1==0)
    local camera=workspace.CurrentCamera
    local oldPose,oldMode,oldFocus=camera.CFrame,camera.CameraType,camera.Focus
    local a,b
    local function distribution(t)
        table.sort(t)
        return {p50=t[math.ceil(#t*.50)],p95=t[math.ceil(#t*.95)],max=t[#t]}
    end
    local function clock() return os.clock()*1000 end
    local function memory() return Stats:GetTotalMemoryUsageMb() end
    local before=memory()
    local ok,result=pcall(function()
        local options={pivot=(opts and opts.pivot) or CFrame.identity,
            freezeStatic=script:FindFirstChild("FreezeStatic")~=nil}
        camera.CameraType=Enum.CameraType.Scriptable
        camera.Focus=CFrame.identity
        local start=clock()
        a=scene("new",options)
        local load=clock()-start
        start=clock()
        b=scene("new",options)
        local repeatLoad=clock()-start
        local peak=memory()
        local first=a("model")
        a("clear")
        a=nil
        assert(not first.Parent and b("model").Parent,"bad shared resource ownership")
        local meshes,opaque=0,0
        for _,part in b("model"):GetDescendants() do
            if part:IsA("MeshPart") then
                meshes+=1
                if part.MeshContent.SourceType==Enum.ContentSourceType.Opaque then opaque+=1 end
            end
        end
        if options.freezeStatic then
            assert(meshes>0 and opaque==meshes,"Expected opaque static test geometry")
        end
        local lamps,shadows=0,0
        for _,light in b("lights") do
            lamps+=1
            if light.Shadows then shadows+=1 end
        end
        local steps,frames={},{}
        for i=1,count+30 do
            local dt=Run.PreRender:Wait()
            debug.profilebegin("BRC native lights and orbit")
            local t=clock()
            local phase=(i-30)/count
            camera.CFrame=CFrame.Angles(0,phase*math.pi*2,0)*CFrame.new(0,0,8)
            b("seek",.5-.5*math.cos(phase*math.pi*2))
            local elapsed=clock()-t
            debug.profileend()
            if i>30 then
                table.insert(steps,elapsed)
                table.insert(frames,dt*1000)
            end
        end
        local size=camera.ViewportSize
        assert(size.X>=128 and size.Y>=128,"invalid viewport")
        local step,frame=distribution(steps),distribution(frames)
        return {studio=Run:IsStudio(),running=true,touch=Input.TouchEnabled,
            meshes=meshes,opaqueMeshes=opaque,freezeStatic=options.freezeStatic,
            viewport={size.X,size.Y},samples=count,loadMs=load,repeatLoadMs=repeatLoad,
            stepMs=step,frameMs=frame,frameBudget30=frame.p95<=1000/30,
            lamps=lamps,shadows=shadows,totalBeforeMB=before,totalTwoMB=peak,totalMountedMB=memory()}
    end)
    if a then a("clear") end
    if b then b("clear") end
    camera.CFrame=oldPose
    camera.Focus=oldFocus
    camera.CameraType=oldMode
    if not ok then error(result) end
    result.totalAfterMB=memory()
    return result
end
