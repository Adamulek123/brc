// No Studio calls. Exercise the adapter's ownership gate with an empty plan.
const assert = require("node:assert/strict")
const fs = require("node:fs")
const run = "example", session = "1".repeat(32), place = "a".repeat(64)
const state = {RunId:session, Owner:"compiler", Place:"Benchmark-"+session+".rbxlx", BuildHash:place}
let changes = {}
const tools = {
    mcp__Roblox_Studio__list_roblox_studios:async()=>({content:[{text:JSON.stringify({
        studios:[{id:"owned",mode:"Edit",file:state.Place,persistedToCloud:false}]
    })}]}),
    exec_command:async ({cmd})=>{
        if (cmd.includes("Status -RunId")) {
            for (const check of ["ProcessIds.Count","Get-FileHash","Resolve-Path","ExpiresUtc"]) assert(cmd.includes(check))
            return {exit_code:0,output:JSON.stringify({...state,...changes})}
        }
        return {exit_code:0,output:cmd.includes("inputs.json")?JSON.stringify({place,token:place}):"[]"}
    }
}
const measure = eval(fs.readFileSync("scripts/residency.js","utf8"))
async function test(){
    const args = {studio_id:"owned",session,run}
    assert.equal(await measure(args),0)
    for (changes of [{Owner:"other"},{BuildHash:"b".repeat(64)},{RunId:"wrong"},{Place:"wrong"}]) {
        await assert.rejects(measure(args),/unowned/)
    }
}
test().catch(error=>{console.error(error);process.exitCode=1})
