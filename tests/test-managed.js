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
const script = name => fs.readFileSync(require("node:path").join(__dirname, "../scripts", name + ".js"), "utf8")
const managed = eval(script("managed-capture"))
function adapter(name, tools) {
    const setTimeout = callback => callback()
    return eval(script(name))
}
async function testAdapters(args) {
    const digest = "a".repeat(64)
    let packet = digest
    let saved
    const mock = {
        mcp__Roblox_Studio__list_roblox_studios: async () => ({content:[{text:JSON.stringify({studios:[
            {id:1,mode:"Edit",file:"Benchmark-"+args.session+".rbxlx",persistedToCloud:false},
            {id:2,mode:playing?"Play":"Edit",file:"ClientProbe-"+args.session+".rbxlx",persistedToCloud:false}
        ]})}]}),
        exec_command:async ()=>({output:JSON.stringify({backend:"preview",frames:{"Foo/1":{packet}}})}),
        mcp__Roblox_Studio__execute_luau:async ()=>({content:[{text:"Foo/1-"+digest}]}),
        mcp__Roblox_Studio__screen_capture:async ()=>({content:[{type:"image",mimeType:"image/png",data:"image"}]}),
        apply_patch:async patch=>{saved=patch}
    }
    let playing = false
    const capture = adapter("studio-capture",mock)
    const options = {...args,root:"",studio_id:1}
    assert.equal(await capture(options),1)
    assert.ok(saved.includes("captures/Foo/1-"+digest+".b64"))
    packet = digest.toUpperCase()
    await assert.rejects(capture(options),/invalid frame key/)

    const profile = adapter("relight_client",mock)
    const trials = [{ok:false,scene:"demo",result:"load failed"}]
    mock.mcp__Roblox_Studio__start_stop_play = async ({is_start})=>{playing=is_start; return {}}
    for (const [hash,phone] of [[digest,false],["",false],["",true]]) {
        const data = phone ? {trials,device:"test"} : trials
        mock.exec_command = async ()=>({exit_code:0,output:hash+"\n"})
        mock.mcp__Roblox_Studio__execute_luau = async ()=>({content:[{text:playing?JSON.stringify(data):"default"}]})
        const result = await profile({...args,studio_id:2,presets:["default"],phone})
        assert.deepEqual(result.default,trials)
        const json = saved.split("\n").slice(2,-1).map(line=>line.slice(1)).join("\n")
        assert.deepEqual(JSON.parse(json),hash ? {preset:"default",place_sha256:digest,trials} : data)
        assert.equal(playing,false)
    }
}
async function test(){
    const args = {run:"next",profile:"high",session:"a".repeat(32)}
    await testAdapters(args)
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
