const assert = require("node:assert/strict")
const fs = require("node:fs")
const commands = []
let owner = "compiler"
let failStop = false
const tools = {exec_command: async ({cmd})=>{
    commands.push(cmd)
    if (failStop && cmd.includes(" Stop ")) throw Error("failed stop")
    const output = cmd.includes(" Status ") ? JSON.stringify({StudioVersion:"1.0",Owner:owner,RunId:"a".repeat(32)}) : '["case/1"]'
    return {exit_code:0,output}
}}
const managed = eval(fs.readFileSync(__dirname+"/managed-capture.js","utf8"))
async function test(){
    const args = {run:"next",profile:"high",session:"a".repeat(32)}
    const result = await managed({...args,capture:async ({hits})=>{
        assert.deepEqual(hits,["case/1"])
        return 2
    }})
    assert.deepEqual(result,{captured:2,reused:1})
    assert.match(commands.at(-2),/finish/)
    assert.match(commands.at(-1),/Stop/)
    commands.length=0
    await assert.rejects(managed({...args,capture:async ()=>{throw Error("failed capture")}}),/failed capture/)
    assert.ok(!commands.some(c=>c.includes("finish")))
    assert.match(commands.at(-1),/Stop/)
    commands.length=0
    owner="another operator"
    await assert.rejects(managed(args),/unowned/)
    owner="compiler"
    await assert.rejects(managed({...args,session:"b".repeat(32)}),/unowned/)
    await assert.rejects(managed({...args,run:"../unsafe"}),/simple run/)
    assert.ok(commands.every(c=>c.includes(" Status ")))
    failStop=true
    await assert.rejects(managed({...args,capture:async ()=>{throw Error("capture error")}}),
        e=>e instanceof AggregateError && e.errors[0].message==="capture error" && e.errors[1].message==="failed stop")
    console.log("Managed capture tests passed")
}
test().catch(error=>{console.error(error);process.exitCode=1})
