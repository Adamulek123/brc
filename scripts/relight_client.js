// Run on a registered, disposable ClientProbe. No Benchmark or game sessions.
(async function profile({studio_id, session, root="", run, presets, phone=false}) {
    if (!/^[0-9a-f]{32}$/.test(session) || !/^[a-zA-Z0-9_./-]*$/.test(root)
        || root.includes("..") || root.startsWith("/") || !/^[a-zA-Z0-9_-]+$/.test(run)
        || !presets.length || !presets.every(x=>/^[a-zA-Z0-9_]+$/.test(x))) throw Error("unsafe probe options")
    const dir=(root ? root+"/" : "")+"runs/"+run
    const pause=()=>new Promise(resolve=>setTimeout(resolve,1000))
    async function mode() {
        const studios=JSON.parse((await tools.mcp__Roblox_Studio__list_roblox_studios({})).content[0].text).studios
        return studios.find(s=>s.id===studio_id && s.file==="ClientProbe-"+session+".rbxlx" && s.persistedToCloud===false)?.mode
    }
    const lua=async (datamodel_type,code)=>{
        const result=await tools.mcp__Roblox_Studio__execute_luau({studio_id,datamodel_type,code:"assert(game.PlaceId==0);"+code})
        if(result.isError)throw Error(result.content[0].text)
        return result.content[0].text
    }
    async function device(id) {
        if(await mode()!=="Edit")throw Error("wrong ClientProbe session")
        const value=await lua("Edit",'local s=game:GetService("StudioDeviceSimulatorService");'+
            'game.Lighting.LightingStyle=Enum.LightingStyle.Realistic;game.Lighting.PrioritizeLightingQuality=true;'+
            (id==="default"?'s:StopSimulationAsync()':'s:SetDeviceAsync("'+id+'")')+' task.wait(0.2) return s:GetDeviceAsync()')
        if(value!==id)throw Error("unexpected device "+value)
    }
    const play=async is_start=>{
        const result=await tools.mcp__Roblox_Studio__start_stop_play({studio_id,is_start})
        if(result.isError)throw Error(result.content[0].text)
    }
    const profiles={}
    for(const preset of presets){
        const path=dir+"/"+preset+".json"
        const check=await tools.exec_command({cmd:`
            $ErrorActionPreference='Stop'
            Set-Location -LiteralPath '${root||"."}'
            $s=& ./scripts/client-session.ps1 Status -RunId ${session}
            if ($s.Source -ne (Resolve-Path 'runs/${run}/ClientProbe.rbxlx').Path -or !$s.ProcessIds.Count -or
                $s.BuildHash -ne (Get-FileHash $s.Source).Hash -or (Test-Path 'runs/${run}/${preset}.json')) {
                throw 'invalid or repeated client run'
            }
            $manifest='runs/${run}/probe.json'
            if (${phone ? "$false" : "$true"} -and (Test-Path -LiteralPath $manifest)) {
                $probe=Get-Content -Raw -LiteralPath $manifest | ConvertFrom-Json
                # Mount probes identify the instrumented run by its ordered suite.
                if (!$probe.phone -and ($probe.order -or $probe.capture_format -cin 'edge-v1','relight-v1')) {
                    if ($probe.place_sha256 -ne $s.BuildHash) { throw 'client probe hash mismatch' }
                    $s.BuildHash.ToLowerInvariant()
                }
            }`})
        if(check.exit_code!==0)throw Error(check.output)
        const place_sha256=check.output.trim()
        if(place_sha256 && !/^[a-f0-9]{64}$/.test(place_sha256))throw Error("unexpected probe digest")
        if(await mode()!=="Edit" || await lua("Edit",'return game:GetService("StudioDeviceSimulatorService"):GetDeviceAsync()')!=="default")throw Error("expected idle default device")
        let started=false
        try {
            if(preset!=="default")await device(preset)
            await play(true)
            started=true
            for(let attempt=0;attempt<(phone?600:60);attempt++){
                await pause()
                if(await mode()!=="Play")continue
                const record=await lua("Client",phone ? `local s=game.ReplicatedStorage
                    if not s:GetAttribute("Finished") then return "pending" end
                    local report=s:GetAttribute("BRCPhoneReport")
                    assert(report and game.Players.LocalPlayer.PlayerGui.BRCMeasurements:FindFirstChildOfClass("TextBox").Text==report)
                    return report` : `local s=game.ReplicatedStorage
                    if not s:GetAttribute("Finished") then return "pending" end
                    local t={}
                    for _,m in s:GetChildren() do
                        if m:IsA("ModuleScript") and m.Name~="Profile" then
                            table.insert(t,game.HttpService:JSONDecode(s:GetAttribute(m.Name)))
                        end
                    end
                    assert(#t>0 and #t==s:GetAttribute("Finished"))
                    return game.HttpService:JSONEncode(t)`)
                if(record==="pending")continue
                const data=JSON.parse(record)
                const capture=place_sha256 ? {preset,place_sha256,trials:data} : data
                const saved=await tools.apply_patch("*** Begin Patch\n*** Add File: "+path+"\n+"+
                    JSON.stringify(capture,null,2).split("\n").join("\n+")+"\n*** End Patch")
                if(saved?.error || typeof saved==="string" && saved.includes("Failed"))throw Error("cannot save "+preset)
                profiles[preset]=(phone ? data.trials : data).map(row=>row.ok ?
                    [row.scene,row.result.viewport,row.result.stepMs.p95,row.result.frameMs.p95,row.result.shadows] : row)
                break
            }
            if(!profiles[preset])throw Error("client timed out")
        } finally {
            if(started && await mode()==="Play")await play(false)
            for(let i=0;await mode()!=="Edit";i++){
                if(i===15)throw Error("ClientProbe did not return to Edit")
                await pause()
            }
            if(preset!=="default")await device("default")
        }
    }
    return profiles
})
