// Evaluate alongside residency.js in the Studio MCP adapter. Own the full lease.
(async function batch({measure, studio_id, session, run}) {
    if (!/^[a-f0-9]{32}$/.test(session) || !/^[a-zA-Z0-9_-]+$/.test(run)) throw Error("unsafe run")
    const dir = "runs/"+run
    async function shell(cmd) {
        let r = await tools.exec_command({cmd:"$ErrorActionPreference='Stop'; "+cmd})
        let output = r.output
        while (r.session_id) {
            r = await tools.write_stdin({session_id:r.session_id, chars:""})
            output += r.output
        }
        if (r.exit_code!==0) throw Error(output)
        return output.trim()
    }
    const control = action => "& ./scripts/studio-session.ps1 "+action+" -RunId "+session
    const state = JSON.parse(await shell("$s = "+control("Status")+
        "; if ($s.Source -ne (Resolve-Path '"+dir+"/Benchmark.rbxlx').Path -or "+
        "$s.BuildHash -ne (Get-FileHash $s.Source).Hash) {throw 'source mismatch'}; $s | ConvertTo-Json"))
    if (state.Owner!=="compiler" || state.RunId!==session || state.ProcessIds.length!==1 ||
        state.Place!=="Benchmark-"+session+".rbxlx") throw Error("unowned Studio session")
    async function match() {
        const list = JSON.parse((await tools.mcp__Roblox_Studio__list_roblox_studios({})).content[0].text)
        if (!list.studios.some(s=>s.id===studio_id && s.mode==="Edit" &&
            s.file===state.Place && s.persistedToCloud===false)) throw Error("wrong Studio")
    }
    const call = async code=>{
        const result = await tools.mcp__Roblox_Studio__execute_luau({studio_id,datamodel_type:"Edit",code})
        if (result.isError) throw Error(result.content[0].text)
        return result.content[0].text
    }
    async function checkpoint(i, token) {
        await match()
        const code = await shell("Get-Content -Raw scripts/residency_checkpoint.luau")
        const count = await call("assert(require(game.ReplicatedStorage.ResidencyInput)=='"+token+"')\n"+
            "local z="+(i%2===0 ? 23 : -23)+"\n"+code)
        const name = "checkpoint"+i
        const response = await tools.mcp__Roblox_Studio__screen_capture({studio_id,datamodel_type:"Edit",capture_id:name})
        const image = response.content.find(c=>c.type==="image")
        if (!image || !/^image\/(jpeg|png)$/.test(image.mimeType)) throw Error("missing "+name)
        const file = dir+"/"+name
        const saved = await tools.apply_patch("*** Begin Patch\n*** Add File: "+file+".b64\n+"+image.data+"\n*** End Patch")
        if (saved?.error || typeof saved==="string" && saved.includes("Failed")) throw Error("cannot save "+name)
        const ext = image.mimeType==="image/png" ? ".png" : ".jpg"
        await shell("$p='"+file+"'; $bytes=[Convert]::FromBase64String((Get-Content -Raw ($p+'.b64'))); "+
            "if (!$bytes.Length) {throw 'empty capture'}; [IO.File]::WriteAllBytes($p+'"+ext+"',$bytes); "+
            "Remove-Item -LiteralPath ($p+'.b64')")
        const empty = await call("workspace.Lineup:Destroy() task.wait(0.7) return game.Stats.SceneTriangleCount")
        if (!(Number(count)>=18000 && Number(empty)<256)) throw Error("stale render at "+name)
    }
    try {
        await match()
        const {token,place} = JSON.parse(await shell("Get-Content -Raw "+dir+"/inputs.json"))
        if (!/^[a-f0-9]{64}$/.test(token) || state.BuildHash.toLowerCase()!==place) throw Error("wrong inputs")
        await shell(control("Renew")+"; if ((Test-Path "+dir+"/session.json) -or (Test-Path "+dir+"/raw) -or "+
            "(Test-Path "+dir+"/checkpoint*)) {throw 'use a fresh run'}; "+
            control("Status")+" | ConvertTo-Json | Set-Content "+dir+"/session.json; "+
            "$drivers=Get-FileHash scripts/residency.js,scripts/residency.luau,scripts/residency_host.ps1,"+
            "scripts/residency_batch.js,scripts/residency_checkpoint.luau,scripts/residency_pause.ps1; "+
            "$drivers | ConvertTo-Json | Set-Content "+dir+"/scripts.json; "+
            "$driverDir=New-Item -ItemType Directory "+dir+"/driver; Copy-Item -LiteralPath $drivers.Path -Destination $driverDir; "+
            "Start-Process -FilePath \"$PSHOME/pwsh.exe\" -WindowStyle Hidden -ArgumentList "+
            "'-NoProfile','-File','scripts/residency_host.ps1','-RunId','"+session+"' "+
            "-RedirectStandardError "+dir+"/host-"+session+".err; "+
            "$deadline=[datetime]::UtcNow.AddSeconds(25); foreach ($prefix in 'host','builds') { "+
            "$csv='"+dir+"/' + $prefix + '-"+session+".csv'; "+
            "while (!(Test-Path $csv) -or @(Get-Content $csv -TotalCount 3).Count -lt 3) { "+
            "if ([datetime]::UtcNow -gt $deadline) {throw 'no process samples'}; Start-Sleep -Milliseconds 250 } }")
        await checkpoint(0, token)
        // Keep the 27-trial image checkpoints. Shorter timed segments leave
        // headroom before the next save, even for the longest controller rows.
        const segments = [25,40,60,81]
        let start = 0
        const boundaries = [...segments,27,54].sort((a,b)=>a-b)
        for (const end of boundaries) {
            await shell(control("Renew"))
            const count = await measure({studio_id,session,run,start,end})
            if (count!==end-start) throw Error("incomplete segment")
            if (end%27===0) await checkpoint(end/27, token)
            if (segments.includes(end))
                await shell("& ./scripts/residency_pause.ps1 -RunId "+session+" -Completed "+(segments.indexOf(end)+1))
            start = end
        }
    } finally {
        await shell(control("Stop")+"; if (& ./scripts/studio-session.ps1 Status | "+
            "Where-Object RunId -eq "+session+") {throw 'session remains'}")
    }
})
