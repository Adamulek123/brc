-- Disposable, local Edit-mode harness. One mount for the entire sweep.
local function mount(label,key,pivot,rig,scale)
    assert(game.PlaceId==0 and not workspace:FindFirstChild("BrcLights"))
    game.Lighting.LightingStyle=Enum.LightingStyle.Realistic
    game.Lighting.PrioritizeLightingQuality=true
    assert(game.Lighting.LightingStyle==Enum.LightingStyle.Realistic and game.Lighting.PrioritizeLightingQuality)
    local module=game.ReplicatedStorage[label]
    assert(module:FindFirstChild(key))
    local camera=workspace.CurrentCamera
    camera.CameraType=Enum.CameraType.Scriptable
    camera.FieldOfViewMode=Enum.FieldOfViewMode.Vertical
    camera.FieldOfView=36
    camera.CFrame=CFrame.new(0,0,8*scale)
    camera.Focus=CFrame.identity
    local folder=Instance.new("Folder",workspace)
    folder.Name="BrcLights"
    -- Zero environment radiance must still preserve the metallic BRDF.
    -- Disabling specular entirely also suppresses direct metal highlights.
    local sky=Instance.new("Sky")
    sky.CelestialBodiesShown=false
    sky.StarCount=0
    for _,face in {"Bk","Dn","Ft","Lf","Rt","Up"} do
        sky["Skybox"..face]="rbxasset://textures/blackBkg_square.png"
    end
    local function part(name,size,position)
        local wall=Instance.new("Part")
        wall.Name=name
        wall.Anchored=true
        wall.Material=Enum.Material.SmoothPlastic
        wall.Color=Color3.new()
        wall.Size=size
        wall.Position=position
        wall.Parent=folder
        return wall
    end
    local wall=part("Matte",Vector3.new(100,100,.1),Vector3.new(0,0,-30))
    wall.CastShadow=false
    local handle=require(module)("new",{parent=folder,pivot=pivot,lightShadows=true})
    if rig then
        local first=handle
        handle=require(module)("new",{parent=folder,pivot=pivot,lightShadows=true})
        first("clear")
    end
    local lights=handle("lights")
    local model=handle("model")
    if rig then
        assert(lights.Spot:IsA("SpotLight") and lights.Key:IsA("PointLight") and lights.Panel:IsA("SurfaceLight"))
        local sun=handle("suns").Day
        assert(sun.daylight and math.abs(sun.brightness-4/math.pi)<.001)
        game.Lighting.ClockTime=sun.clockTime
        game.Lighting.GeographicLatitude=sun.geographicLatitude
        assert(game.Lighting:GetSunDirection():Dot(sun.direction)>.999,"sun transform")
        handle("seek",.5)
        assert(math.abs(lights.Key.Parent.Position.X)<.01)
        assert(math.abs(lights.Spot.Angle-65)<.01)
        assert(math.abs(lights.Panel.Parent.Size.X-2*scale)<.01)
    end
    local callback=Instance.new("BindableFunction",folder)
    callback.Name="Change"
    callback.OnInvoke=function(step,hour,latitude,power)
        if step=="clear" then
            sky:Destroy()
            handle("clear")
            task.defer(function() folder:Destroy() end)
            return "ok"
        end
        assert(model==handle("model") and model.Parent==folder)
        local l=game.Lighting
        local tilt=step=="tiltdark" or step=="tiltlight" or step=="oblique" or step=="cross"
        local pose=tilt and CFrame.lookAt(Vector3.new(.45,.38,1).Unit*8*scale,Vector3.zero) or CFrame.new(0,0,8*scale)
        camera.CameraType=Enum.CameraType.Scriptable
        camera.CFrame=pose
        camera.Focus=CFrame.identity
        assert(camera.CFrame.LookVector:Dot(pose.LookVector)>.99999,"camera mismatch")
        wall.CFrame=camera.CFrame*CFrame.new(0,0,-38)
        local mask=step=="light" or step=="dark" or step=="tiltlight" or step=="tiltdark"
        local keyOnly=step=="warm" or step=="moved" or step=="cool" or step=="dim"
        local localOnly=keyOnly or step=="spot" or step=="area"
        local shadow=step=="mixed" or step=="occluded"
        l.ClockTime=shadow and 7 or hour
        l.GeographicLatitude=shadow and 23.5 or latitude
        l.GlobalShadows=not mask
        l.Ambient=mask and Color3.new(1,1,1) or Color3.new()
        l.OutdoorAmbient=l.Ambient
        l.Brightness=(mask or localOnly) and 0 or power
        l.ExposureCompensation=step=="exposure" and 1 or 0
        if step=="environment" then sky.Parent=nil else sky.Parent=l end
        l.EnvironmentSpecularScale=mask and 0 or 1
        l.EnvironmentDiffuseScale=step=="environment" and .65 or 0
        wall.Color=(step=="light" or step=="tiltlight") and Color3.new(1,1,1) or Color3.new()
        local old=folder:FindFirstChild("Blocker")
        if old then old:Destroy() end
        if step=="occluded" then part("Blocker",Vector3.new(.1,2.4,2),Vector3.new(3.3,1,0)) end
        handle("seek",step=="moved" and 1 or 0)
        for name,light in lights do
            if name=="Key" and (step=="cool" or step=="dim") then
                light.Color=Color3.new(.313304,.601243,1)
                if step=="dim" then light.Brightness*=.2 end
            end
            light.Enabled=(name=="Key" and (keyOnly or shadow))
                or (name=="Spot" and (step=="spot" or shadow)) or (name=="Panel" and step=="area")
        end
        return "ok"
    end
    return "ok"
end
