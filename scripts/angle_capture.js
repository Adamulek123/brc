// Use inside the managed wrapper before its normal verification frame.
(async function angles({studio_id, session, root, run, renew}) {
    const dir=(root ? root+"/" : "")+"runs/"+run
    const studios=JSON.parse((await tools.mcp__Roblox_Studio__list_roblox_studios({})).content[0].text).studios
    if(!studios.some(s=>s.id===studio_id && s.mode==="Edit" && s.persistedToCloud===false && s.file==="Benchmark-"+session+".rbxlx")) throw Error("wrong session")
    const views=JSON.parse((await tools.exec_command({cmd:"Get-Content -Raw -LiteralPath '"+dir+"/views.json'",max_output_tokens:50000})).output)
    const exec=async code=>{
        const res=await tools.mcp__Roblox_Studio__execute_luau({studio_id,datamodel_type:"Edit",code})
        if(res.isError || res.content[0].text!=="ok") throw Error(res.content[0].text)
    }
    const clean='local old=workspace:FindFirstChild("BrcOrbit"); if old then old:Destroy() end;'
    let mounted
    for(const v of views){
        if(!/^[A-Za-z0-9_-]+$/.test(v.name)|| !/^[A-Za-z0-9]+$/.test(v.module)|| !/^model\/1-[a-f0-9]{64}$/.test(v.key)||v.pose.length!==12||!v.pose.every(Number.isFinite)) throw Error("invalid camera")
        if(v.pivot.length!==9||!v.pivot.every(Number.isFinite)) throw Error("invalid pivot")
        await renew()
        const keep=mounted && mounted.key===v.key && mounted.module===v.module && mounted.pivot.join()===v.pivot.join()
        await exec((keep?'workspace.BrcOrbit.Matte:Destroy();':clean)+`
            local folder=workspace:FindFirstChild("BrcOrbit") or Instance.new("Folder",workspace)
            folder.Name="BrcOrbit"
            ${v.lighting==="neutral" ? `local light=game:GetService("Lighting")
            light.Ambient=Color3.new(1,1,1)
            light.OutdoorAmbient=light.Ambient
            light.Brightness=0
            light.GlobalShadows=false
            light.EnvironmentDiffuseScale=0
            light.EnvironmentSpecularScale=0
            light.ExposureCompensation=0` : ""}
            local camera=workspace.CurrentCamera
            camera.CameraType=Enum.CameraType.Scriptable
            camera.FieldOfViewMode=Enum.FieldOfViewMode.Vertical
            camera.FieldOfView=40
            camera.CFrame=CFrame.new(${v.pose.join(",")})
            camera.Focus=CFrame.identity
            local module=game.ReplicatedStorage.${v.module}
            assert(module:FindFirstChild("${v.key}"))
            if ${keep?"true":"false"} then
                assert(folder:FindFirstChild("CompiledScene"),"lost model during orbit")
            else
                require(module)("new",{parent=folder,pivot=CFrame.new(0,0,0,${v.pivot.join(",")})})
            end
            assert(camera.CFrame.UpVector:Dot(CFrame.new(${v.pose.join(",")}).UpVector)>.99999,"camera roll changed")
            local wall=Instance.new("Part")
            wall.Name="Matte"
            wall.Anchored=true
            wall.CastShadow=false
            wall.Material=Enum.Material.SmoothPlastic
            wall.Color=Color3.new()
            wall.Size=Vector3.new(100,100,.1)
            wall.CFrame=camera.CFrame*CFrame.new(0,0,-30)
            wall.Parent=folder
            return "ok"`)
        mounted=v
        for(const pass of ["dark","light"]){
            if(pass==="light") await exec('workspace.BrcOrbit.Matte.Color=Color3.new(1,1,1);return "ok"')
            await new Promise(resolve=>setTimeout(resolve,pass==="dark"?650:350))
            const id=v.name+"-"+pass
            const r=await tools.mcp__Roblox_Studio__screen_capture({studio_id,datamodel_type:"Edit",capture_id:"brc_"+id})
            const image=r.content.find(c=>c.type==="image" && c.mimeType==="image/jpeg")
            if(!image) throw Error("missing JPEG for "+id)
            const file=dir+"/"+id
            const saved=await tools.apply_patch("*** Begin Patch\n*** Add File: "+file+".b64\n+"+image.data+"\n*** End Patch")
            if(saved?.error || typeof saved==="string" && saved.includes("Failed")) throw Error("cannot save "+id)
            const decoded=await tools.exec_command({cmd:"[IO.File]::WriteAllBytes('"+file+".jpg',[Convert]::FromBase64String((Get-Content -Raw '"+file+".b64')))"})
            if(decoded.exit_code!==0) throw Error(decoded.output)
        }
    }
    await exec(clean+'return "ok"')
})
