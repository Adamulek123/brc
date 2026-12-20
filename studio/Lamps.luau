-- Local lights belong to the instance. Directional lighting belongs to the
-- whole place, so return sampled sun data without writing Lighting.
local function mountLamps(active,opts)
    active.lamps={}
    active.lights={}
    active.suns={}
    if opts.lights==false then return end
    for _,track in active.scene.rig or {} do
        local item={track=track}
        table.insert(active.lamps,item)
        if track.kind=="SUN" then
            item.sun={}
            active.suns[track.name]=item.sun
        else
            local part=Instance.new("Part")
            part.Name=track.name
            part.Anchored,part.Transparency,part.CastShadow=true,1,false
            part.CanCollide,part.CanQuery,part.CanTouch=false,false,false
            part.Size=Vector3.one*.01
            part.Parent=active.model
            local light
            if track.kind=="POINT" then
                light=Instance.new("PointLight")
            elseif track.kind=="SPOT" then
                light=Instance.new("SpotLight")
            else
                light=Instance.new("SurfaceLight")
            end
            if track.kind~="POINT" then light.Face=Enum.NormalId.Front end
            light.Name=track.name
            light.Shadows=track.shadows and (opts.lightShadows==true or
                (opts.lightShadows==nil and not active.scene.mobile))
            light.Parent=part
            item.part,item.light=part,light
            active.lights[track.name]=light
        end
    end
end

local function seekLamps(active,a,b,t)
    for _,item in active.lamps do
        local keys=item.track.keys
        local p,q=keys[a],keys[b]
        local function lerp(x,y) return x+(y-x)*t end
        local pose=active.pivot*frameOf(active.scene,p.frame):Lerp(frameOf(active.scene,q.frame),t)
        local power=lerp(p.brightness,q.brightness)
        local color=Color3.new(unpack(p.color)):Lerp(Color3.new(unpack(q.color)),t)
        if item.sun then
            local direction=-pose.LookVector
            item.sun.direction=direction
            -- Invert the daytime sun path. Expose out-of-range directions
            -- instead of silently pointing a global sun the wrong way.
            item.sun.clockTime=12-math.atan2(direction.X,direction.Y)*12/math.pi
            item.sun.geographicLatitude=23.5+math.deg(math.asin(math.clamp(direction.Z,-1,1)))
            item.sun.daylight=direction.Y>0 and item.sun.geographicLatitude<=90
            item.sun.color=color
            item.sun.brightness=power
        else
            local light=item.light
            item.part.CFrame=pose
            if item.track.kind=="AREA" then
                item.part.Size=Vector3.new(lerp(p.size[1],q.size[1]),lerp(p.size[2],q.size[2]),.01)
            end
            light.Color=color
            light.Brightness=power
            light.Enabled=power>0
            light.Range=lerp(p.range,q.range)
            if item.track.kind~="POINT" then light.Angle=lerp(p.angle,q.angle) end
        end
    end
end
