// Offline adapter fixtures only. No Studio or process calls.
const assert = require("node:assert/strict")
const fs = require("node:fs")
const path = require("node:path")
const session = "a".repeat(32)
const place = "b".repeat(64)
const file = "Benchmark-"+session+".rbxlx"
const options = {session, studio_id:1, run:"example"}
const response = text=>({content:[{text}]})

async function test() {
    const state = {Owner:"compiler", RunId:session, Place:file, BuildHash:place, ProcessIds:[123]}
    const studio = {id:1,mode:"Edit",file,persistedToCloud:false}
    const commands = []
    let rows = []
    let output = ""
    let truncated = false
    let pauseError = false
    let launch = 1700000000000
    const tools = {
        exec_command:async ({cmd})=>{
            commands.push(cmd)
            if (pauseError && cmd.endsWith("-Completed 1")) {
                return {exit_code:1,output:"No completed autosave in gap"}
            }
            const value = cmd.endsWith("/launch.txt") ? launch :
                cmd.includes(" Status ") ? state :
                cmd.includes("inputs.json") ? {token:place,place} :
                cmd.includes("plan.json") ? [{index:0}] : ""
            return {exit_code:0,output:JSON.stringify(value)}
        },
        mcp__Roblox_Studio__list_roblox_studios:async ()=>response(JSON.stringify({studios:[studio]})),
        mcp__Roblox_Studio__execute_luau:async ({code})=>{
            if (code.includes("local trial")) return response(output.length+":"+output.slice(0,80000))
            const chunk = code.match(/ResidencyData\['(\d+)'\]/)
            if (chunk) {
                const start = Number(chunk[1])-1
                return response(truncated ? "" : output.slice(start,start+80000))
            }
            return response(code.includes("Lineup:Destroy") ? "18" : "18018")
        },
        mcp__Roblox_Studio__screen_capture:async ()=>({content:[{type:"image",mimeType:"image/jpeg",data:"test"}]}),
        apply_patch:async patch=>{rows.push(patch)}
    }
    const adapter = name=>eval(fs.readFileSync(path.join(__dirname,name+".js"),"utf8"))
    const measure = adapter("residency")
    for (const n of [10,79990,170000]) {
        output = JSON.stringify({spec:{index:0},complete:true,data:"x".repeat(n)})
        assert.equal(await measure(options),1)
        assert.ok(rows.pop().includes("+"+output+"\n"))
    }
    truncated = true
    await assert.rejects(measure(options),/truncated/)
    const batch = adapter("residency_batch")
    const stops = ()=>commands.filter(c=>c.includes(" Stop ")).length
    const blocks = []
    const run = measure=>batch({...options,measure})
    state.Owner = "other"
    await assert.rejects(run(measure),/unowned/)
    assert.equal(stops(),0)
    state.Owner = "compiler"
    await run(async ({start,end})=>{blocks.push([start,end]);return end-start})
    assert.deepEqual(blocks,[[0,25],[25,27],[27,40],[40,54],[54,60],[60,81]])
    assert.deepEqual(commands.filter(c=>c.includes("residency_pause.ps1 -RunId")).map(c=>c.slice(-1)),["1","2","3","4"])
    assert.equal(rows.length,4)
    assert.equal(stops(),1)
    await assert.rejects(run(measure),/truncated/)
    assert.equal(stops(),2)
    pauseError = true
    await assert.rejects(run(async ()=>25),/No completed autosave/)
    assert.equal(stops(),3)
    studio.persistedToCloud = true
    await assert.rejects(run(measure),/wrong Studio/)
    assert.equal(stops(),4)
    studio.persistedToCloud = false
    commands.length = 0
    rows.length = 0
    const paired = index=>batch({...options,index,measure:async args=>{
        assert.deepEqual([args.start,args.end,args.goal],[3,4,launch+40000])
        assert.equal(rows.length,0)
        return 1
    }})
    await assert.rejects(paired(-1),/invalid pair index/)
    await paired(3)
    assert.equal(rows.length,2)
    assert.ok(rows.every(p=>p.includes("trial3/checkpoint")))
    assert.equal(stops(),1)
    assert.ok(commands.at(-1).endsWith("-Closed "+session))
    await assert.rejects(measure({...options,goal:"invalid"}),/invalid start time/)
    await assert.rejects(measure({...options,goal:launch+40000,start:0,end:1}),/wrong paired plan/)
}
test().catch(error=>{console.error(error);process.exitCode=1})
