// Run only as the first callback of managed-capture.js in a fresh local place.
(async function relight({studio_id, session, root, run, renew}) {
    const dir=(root ? root+"/" : "")+"runs/"+run
    const studios=JSON.parse((await tools.mcp__Roblox_Studio__list_roblox_studios({})).content[0].text).studios
    if(!studios.some(s=>s.id===studio_id && s.mode==="Edit" && s.persistedToCloud===false && s.file==="Benchmark-"+session+".rbxlx")) throw Error("wrong session")
    const read=async f=>(await tools.exec_command({cmd:"Get-Content -Raw -LiteralPath '"+dir+"/"+f+"'",max_output_tokens:50000})).output
    const plan=JSON.parse(await read("relight.json"))
    const adapter=await read("../../scripts/relight_view.luau")
    const exec=async code=>{
        const res=await tools.mcp__Roblox_Studio__execute_luau({studio_id,datamodel_type:"Edit",code})
        if(res.isError || res.content[0].text!=="ok") throw Error(res.content[0].text)
    }
    for(const job of plan.jobs){
        await renew()
        if(!/^R[0-9]+(mobile|desktop)$/.test(job.module)||!/^model\/1-[a-f0-9]{64}$/.test(job.key)||job.pivot.length!==9||!job.pivot.every(Number.isFinite)) throw Error("bad job")
        if(!Number.isFinite(job.scale)||job.scale<=0) throw Error("bad scale")
        await exec(adapter+'\nreturn mount("'+job.module+'","'+job.key+'",CFrame.new(0,0,0,'+job.pivot.join(",")+'),'+Boolean(job.rig)+','+job.scale+')')
        for(const step of job.steps){
            if(!/^[a-z]+$/.test(step)) throw Error("bad step")
            const light=plan.sun[step]||plan.sun.day
            if(light.length!==3||!light.every(Number.isFinite)) throw Error("bad sun")
            await exec('return workspace.BrcLights.Change:Invoke("'+step+'",'+light.join(",")+')')
            await new Promise(resolve=>setTimeout(resolve,["dark","environment","return"].includes(step)?1000:450))
            const id=job.module+"-"+step
            const res=await tools.mcp__Roblox_Studio__screen_capture({studio_id,datamodel_type:"Edit",capture_id:"brc_"+id})
            const image=res.content.find(c=>c.type==="image"&&c.mimeType==="image/jpeg")
            if(!image)throw Error("missing "+id)
            const saved=await tools.apply_patch("*** Begin Patch\n*** Add File: "+dir+"/"+id+".b64\n+"+image.data+"\n*** End Patch")
            if(saved?.error || typeof saved==="string" && saved.includes("Failed"))throw Error("cannot save "+id)
        }
        await exec('workspace.BrcLights.Change:Invoke("clear");return "ok"')
    }
})
