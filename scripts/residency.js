// Evaluate as an expression in the Studio MCP adapter, as in docs/studio.md.
(async function measure({studio_id, session, run, start=0, end, group="raw", goal}) {
    if (!/^[a-zA-Z0-9_-]+$/.test(run) || !/^[a-zA-Z0-9_-]+$/.test(group)
        || !/^[a-f0-9]{32}$/.test(session)) throw Error("unsafe run")
    if (goal!==undefined && (!Number.isSafeInteger(goal) || goal<1e12)) throw Error("invalid start time")
    const directory = "runs/"+run
    const list = JSON.parse((await tools.mcp__Roblox_Studio__list_roblox_studios({})).content[0].text)
    if (!list.studios.some(s=>s.id===studio_id && s.mode==="Edit" && !s.persistedToCloud &&
        s.file==="Benchmark-"+session+".rbxlx")) throw Error("wrong Studio")
    const read = async file=>{
        const result = await tools.exec_command({cmd:"Get-Content -Raw -LiteralPath '"+file+"'",max_output_tokens:50000})
        if (result.exit_code) throw Error(result.output)
        return result.output
    }
    const source = await read("scripts/residency.luau")
    const {place,token} = JSON.parse(await read(directory+"/inputs.json"))
    if (![place,token].every(s=>/^[a-f0-9]{64}$/.test(s))) throw Error("invalid input digest")
    const status = await tools.exec_command({cmd:"$ErrorActionPreference='Stop'; "+
        "$s = & ./scripts/studio-session.ps1 Status -RunId "+session+
        "; if ($s.Source -ne (Resolve-Path '"+directory+"/Benchmark.rbxlx').Path "+
        "-or !$s.ProcessIds.Count -or $s.BuildHash -ne (Get-FileHash $s.Source).Hash "+
        "-or $s.ExpiresUtc -le [datetime]::UtcNow) {throw 'unregistered or expired run'}; $s | ConvertTo-Json"})
    if (status.exit_code !== 0) throw Error(status.output)
    const state = JSON.parse(status.output)
    if (state.Owner!=="compiler" || state.RunId!==session || state.BuildHash.toLowerCase()!==place ||
        state.Place!=="Benchmark-"+session+".rbxlx") throw Error("unowned Studio session")
    const plan = JSON.parse(await read(directory+"/plan.json"))
    if (goal!==undefined) {
        const row = plan[start]
        const mode = "ABBABAAB"[start]==="A" ? "Optimized" : "Auto"
        if (plan.length!==8 || end!==start+1 || row?.index!==start || row.block!==Math.floor(start/2) ||
            row.mode!==mode || row.count!==1000 || row.distinct!==3 || row.source!=="High" ||
            row.fidelity!=="Automatic") throw Error("wrong paired plan")
    }
    const call = async code=>{
        const result = await tools.mcp__Roblox_Studio__execute_luau({studio_id,datamodel_type:"Edit",code,timeout:100})
        if (result.isError) throw Error(result.content[0].text)
        return result.content[0].text
    }
    for (const spec of plan.slice(start,end)) {
        const path = directory+"/"+group+"/"+spec.index+".json"
        if (!Number.isInteger(spec.index)) throw Error("invalid index")
        const guard = await tools.exec_command({cmd:"if(Test-Path '"+path+"'){throw 'already measured'}; if(Get-Process rustc,blender,link -ErrorAction SilentlyContinue){throw 'busy host'}; exit 0"})
        if (guard.exit_code) throw Error(guard.output)
        if (!/^[a-zA-Z0-9":,{}]+$/.test(JSON.stringify(spec))) throw Error("invalid trial spec")
        const code = "assert(require(game.ReplicatedStorage.ResidencyInput)=='"+token+"')\n"+
            "local trial=(function()\n"+source+"\nend)()\n"+
            "local json=game:GetService('HttpService')\n"+
            "local result=trial(json:JSONDecode([=["+JSON.stringify(spec)+"]=]),"+(goal??"nil")+")\n"+
            "result.session='"+session+"' result.place='"+place+"'\n"+
            "local raw=json:JSONEncode(result)\n"+
            "if #raw>80000 then local f=Instance.new('Folder') f.Name='ResidencyData' f.Parent=game.ReplicatedStorage\n"+
            "for i=80001,#raw,80000 do local v=Instance.new('StringValue') v.Name=tostring(i) v.Value=raw:sub(i,i+79999) v.Parent=f end end\n"+
            "return tostring(#raw)..':'..raw:sub(1,80000)"
        const response = await call(code)
        const separator = response.indexOf(":")
        const length = Number(response.slice(0,separator))
        if (!Number.isInteger(length) || length<1 || length>2000000) throw Error(response)
        let raw=response.slice(separator+1)
        for(let i=80001;i<=length;i+=80000) raw+=await call("return game.ReplicatedStorage.ResidencyData['"+i+"'].Value")
        if(raw.length!==length) throw Error("truncated trial")
        const saved = await tools.apply_patch("*** Begin Patch\n*** Add File: "+path+"\n+"+raw.replaceAll("\n","\n+")+"\n*** End Patch")
        if (saved?.error || typeof saved==="string" && saved.includes("Failed")) throw Error(String(saved))
        const result = JSON.parse(raw)
        if (length>80000) await call("game.ReplicatedStorage.ResidencyData:Destroy() return true")
        if (!result.complete || result.spec.index!==spec.index) throw Error(result.failure || "incomplete trial")
        if (typeof notify==="function") notify([spec.index,spec.mode,result.frames.length])
    }
    return plan.slice(start,end).length
})
