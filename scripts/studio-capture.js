// Agent-side Studio MCP adapter. Read docs/studio.md before using this expression.
(async function capture({studio_id, root, run, only="", session="", hits=[], renew}) {
    if (!/^[a-zA-Z0-9_-]+$/.test(run) || !/^[a-zA-Z0-9_./-]*$/.test(root)
        || root.includes("..") || root.startsWith("/")) throw Error("unsafe path")
    const dir = (root ? root+"/" : "")+"runs/"+run
    const list = JSON.parse((await tools.mcp__Roblox_Studio__list_roblox_studios({})).content[0].text)
    if (!list.studios.some(s=>s.id===studio_id && s.mode==="Edit" && s.file===(session ? "Benchmark-"+session+".rbxlx" : "Benchmark.rbxlx")
        && s.persistedToCloud===false)) throw Error("need the local Benchmark.rbxlx in Edit mode")
    const scores = JSON.parse((await tools.exec_command({cmd:"Get-Content -Raw -LiteralPath '"+dir+"/scores.json'",max_output_tokens:100000})).output)
    if (scores.backend!=="preview") throw Error("expected packet producer")
    let count=0
    for (const [key,record] of Object.entries(scores.frames)) {
        if (only && !key.startsWith(only+"/")) continue
        if (hits.includes(key)) continue
        if (renew && count%10===0) await renew()
        const tag = key+"-"+record.packet
        if (!/^[a-zA-Z0-9_-]+\/[0-9]+-[a-f0-9]{64}$/.test(tag)) throw Error("invalid frame key")
        const result = await tools.mcp__Roblox_Studio__execute_luau({studio_id,datamodel_type:"Edit",
            code:'return require(game.ReplicatedStorage.Benchmark)("'+tag+'")'})
        if (result.isError || result.content[0].text!==tag) throw Error(key+" "+result.content[0].text)
        await new Promise(resolve=>setTimeout(resolve,240))
        const response = await tools.mcp__Roblox_Studio__screen_capture({studio_id,datamodel_type:"Edit",capture_id:"brc_"+key.replace("/","_")})
        const image = response.content.find(c=>c.type==="image")
        if (!image || !/^image\/(jpeg|png)$/.test(image.mimeType)) throw Error("missing "+key)
        const file = dir+"/captures/"+tag+".b64"
        const saved = await tools.apply_patch("*** Begin Patch\n*** Add File: "+file+"\n+"+image.data+"\n*** End Patch")
        if (saved?.error || typeof saved==="string" && saved.includes("Failed")) throw Error(String(saved))
        count++
    }
    if (!count && !hits.length) throw Error("no matching frames")
    return count
})
