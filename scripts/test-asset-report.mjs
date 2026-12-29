import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { describe, parseReport } from "./asset_report/report.js";

function fixture(selected, fields = {}) {
    return {reply:{exit:0,result:{selected,gate_passed:true,resource_passed:true,...fields}}};
}

test("GLB file, equivalent packet and decoded texture counts stay separate", () => {
    const model = fixture({glb:"Scene.glb",glb_bytes:500,actual:{packet_bytes:1600,texture_rgba_bytes:800}});
    const view = describe(model);
    assert.equal(view.format,"GLB");
    assert.equal(view.bytes,500);
    assert.equal(view.costs[3].used,1600);
    assert.equal(view.costs[2].used,800);
    assert.equal(view.costs[3].label,"Equivalent packet");
});

test("module fallback, visual risks and brief issue counts survive", () => {
    const model = fixture({module:"a.rbxmx",actual:{packet_bytes:520},
        issue_counts:{ignored_lights:3},decisions:{visual_risks:[{check:"Compare glass."}]}},
        {format_reason:"Emissive material"});
    const v = describe(model);
    assert.equal(v.format,"Module");
    assert.equal(v.bytes,undefined);
    assert.equal(v.issues.get("ignored_lights"),3);
    assert.deepEqual(v.notices,["Emissive material","Compare glass."]);
});

test("worst silhouette, worst color and failed direction can differ", () => {
    const row = {metrics:{iou:0.99,color:0.025},visual_passed:false,multi_angle:{views:[
        {direction:[1,0,0],iou:0.952,color:0.05,passed:true},
        {direction:[1,1,1],iou:0.99,color:0.08,passed:false}
    ]}};
    const v = describe({trial:1,reply:{exit:1,result:{selected:null,candidates:[{},row]}}});
    assert.equal(v.views[0].passed,true);
    assert.equal(v.silhouette,v.views[1]);
    assert.equal(v.color,v.views[2]);
    assert.equal(v.focus,v.views[2]);
    assert.equal(v.status,"No fit");
});

test("rejection never combines trials, promotes probes or fills missing costs", () => {
    const trial = {budget:1500,actual:{triangles:1601,packet_bytes:null}};
    const v = describe({trial:0,reply:{exit:1,result:{
        optimization:{triangle_steps:[1500,6000]},limits:{triangles:6000},
        candidates:[trial,{actual:{triangles:1200,packet_bytes:999}}],
        recovery:{trials:[{module:"probe.rbxmx"}]}}}});
    assert.equal(v.costs[0].cap,1500);
    assert.equal(v.costs[0].capText,"1,500");
    assert.equal(v.costs[0].excess,true);
    assert.equal(v.costs[3].used,null);
    assert.equal(v.file,undefined);
    assert.deepEqual(v.views,[]);
});

test("the diagnosed fan trial shows its own packet cost and action without a visual claim", () => {
    const candidates = Array.from({length:24}, () => ({actual:{packet_bytes:12000}}));
    candidates[0].metrics = {iou:0.8,color:0.02};
    candidates[23] = {actual:{packet_bytes:8091},violations:["packet_bytes"]};
    const result = {candidates,limits:{packet_bytes:8000},next:"Other checks",
        diagnosis:{scope:"candidate",candidate:23,action:"Simplify dense surfaces."}};
    const view = describe({trial:23,images:[],reply:{exit:1,result}});
    assert.ok(view.diagnosed);
    assert.equal(view.action,result.diagnosis.action);
    assert.equal(view.costs[3].used,8091);
    assert.equal(view.costs[3].cap,8000);
    assert.equal(view.views.length,0);
    assert.equal(view.status,"No fit");
});

test("draft never presents a visual pass and advisories stay separate", () => {
    const v = describe(fixture({module:"m",metrics:null},{gate_passed:null,visual:"disabled"}));
    assert.equal(v.views.length,0);
    assert.match(v.status,/unchecked/);
    const scored = describe(fixture({module:"m",brightness:{passed:false}},{visual:"coverage_control"}));
    assert.equal(scored.status,"Fit passed");
    assert.match(scored.notices[0],/brightness/);
});

test("automatic CLI report with a generated triangle GLB", t => {
    const exe = path.resolve(process.env.BRC_BIN ?? "target/release/" + (process.platform === "win32" ? "brc.exe" : "brc"));
    const cwd = fs.mkdtempSync(path.resolve("asset-report-test-"));
    t.after(() => fs.rmSync(cwd,{recursive:true,force:true}));
    const input = "sample.glb";
    const binary = Buffer.alloc(72);
    [0,0,0, 1,0,0, 0,1,0, 0,0,1, 0,0,1, 0,0,1].forEach((x,i) => binary.writeFloatLE(x,i*4));
    const scene = {
        asset:{version:"2.0"}, scenes:[{nodes:[0]}], nodes:[{mesh:0}],
        meshes:[{primitives:[{attributes:{POSITION:0,NORMAL:1}}]}],
        buffers:[{byteLength:72}],
        bufferViews:[{buffer:0,byteLength:36},{buffer:0,byteOffset:36,byteLength:36}],
        accessors:[{bufferView:0,componentType:5126,count:3,type:"VEC3",min:[0,0,0],max:[1,1,0]},
            {bufferView:1,componentType:5126,count:3,type:"VEC3"}]
    };
    function words(...values) {
        const bytes = Buffer.alloc(values.length*4);
        values.forEach((value,i) => bytes.writeUInt32LE(value,4*i));
        return bytes;
    }
    function write() {
        const text = JSON.stringify(scene);
        const data = Buffer.from(text.padEnd(Math.ceil(text.length/4)*4));
        fs.writeFileSync(path.join(cwd,input), Buffer.concat([
            words(0x46546c67,2,28+data.length+binary.length,data.length,0x4e4f534a),
            data,words(binary.length,0x004e4942),binary
        ]));
    }
    write();
    function invoke(expected, ...args) {
        const run = spawnSync(exe,[...args,"--json"],{cwd,encoding:"utf8"});
        assert.equal(run.status,expected,run.stderr + run.stdout);
        const reply = JSON.parse(run.stdout);
        assert.equal(reply.exit,expected);
        return reply.result;
    }
    invoke(2,"optimize","missing.glb");
    assert.equal(invoke(0,"optimize",input,"--plan").asset_report,undefined);
    assert.equal(fs.existsSync(path.join(cwd,"runs")),false);
    const reports = new Set();
    function readReport(result) {
        assert.ok(!reports.has(result.asset_report));
        reports.add(result.asset_report);
        const page = fs.readFileSync(path.join(cwd,result.asset_report),"utf8");
        const script = page.match(/<script>(.*)<\/script>/s)[1];
        const hash = createHash("sha256").update(script).digest("base64");
        assert.ok(page.includes("default-src 'none'; script-src 'sha256-" + hash + "'"));
        const model = parseReport(page.match(/id="data">(.+?)<\/script>/s)[1]);
        const {asset_report, ...original} = result;
        assert.deepEqual(model.reply.result,original);
        for (const [i, pair] of model.images.entries()) {
            assert.equal(pair.length,2);
            for (const png of pair) {
                const bytes = Buffer.from(png,"base64");
                assert.equal(bytes.toString("ascii",1,4),"PNG");
                assert.equal(bytes.readUInt32BE(16),i ? 512 : 256);
            }
        }
        return model;
    }
    let reference;
    for (const [mode,exit,pairs] of [["glb",0,6],["module",0,1],["fast",0,0],["reject",1,0]]) {
        const opts = mode === "glb" ? ["--format","glb","--multi-angle"] : mode === "fast" ? ["--fast"] : ["--format","module"];
        if (mode === "reject") fs.writeFileSync(path.join(cwd,"brc.json"),JSON.stringify({
            version:1,profiles:{standard:{triangles:16,parts:1,texture_bytes:65536,packet_bytes:1}}
        }));
        const result = invoke(exit,"optimize",input,...opts);
        const model = readReport(result);
        if (mode === "module") reference = result.control.reference;
        assert.equal(model.images.length,pairs);
        assert.equal(model.reply.exit,exit);
        assert.deepEqual(model.reply.result.selected,result.selected);
        if (exit) {
            assert.equal(result.selected,null);
            assert.ok(describe(model).costs.some(c => c.excess));
        } else {
            const s = result.selected;
            if (mode === "glb") assert.ok(s.glb);
            if (mode === "module") assert.ok(s.module);
            invoke(0,"verify",s.glb||s.module,...(s.glb ? ["--sha256",s.glb_sha256] : []));
        }
    }
    fs.writeFileSync(path.join(cwd,"brc.json"),
        '{"version":1,"profiles":{"standard":{"triangles":16,"parts":18446744073709551615,"texture_bytes":65536,"packet_bytes":9007199254740993}}}');
    const large = readReport(invoke(0,"optimize",input,"--fast"));
    assert.match(large.original,/"packet_bytes": 9007199254740993\b/);
    const costs = describe(large).costs;
    assert.equal(costs[1].capText,"18,446,744,073,709,551,615");
    assert.equal(costs[3].capText,"9,007,199,254,740,993 B");
    fs.unlinkSync(path.join(cwd,"brc.json"));
    scene.materials = [{pbrMetallicRoughness:{baseColorFactor:[1,0,0,1]}}];
    scene.meshes[0].primitives[0].material = 0;
    write();
    const refused = invoke(1,"optimize",input,"--reference",reference,"--brief");
    const model = readReport(refused);
    assert.equal(model.images.length,1);
    assert.equal(describe(model).focus.before,"Supplied reference");
    assert.equal(describe(model).focus.passed,false);
    assert.equal(refused.selected,null);
    assert.notEqual(model.images[0][0],model.images[0][1]);
    const plain = spawnSync(exe,["optimize",input,"--brief"],{cwd,encoding:"utf8"});
    assert.equal(plain.status,0,plain.stderr);
    readReport(JSON.parse(plain.stdout));
    const job = JSON.stringify({op:"optimize",input,target:"roblox-mobile"});
    const worker = spawnSync(exe,["--worker"],{cwd,input:job+"\n",encoding:"utf8"});
    assert.equal(worker.status,0);
    assert.equal(JSON.parse(worker.stdout).result.asset_report,undefined);
    // Rust stdout can treat EBADF as a closed stream on Unix. Linux's
    // /dev/full reliably returns ENOSPC. Windows rejects a read-only handle.
    if (process.platform === "linux" || process.platform === "win32") {
        const fd = process.platform === "linux" ? fs.openSync("/dev/full","w") : fs.openSync(path.join(cwd,input),"r");
        try {
            for (const options of [["--json"],["--reference",reference]]) {
                const failed = spawnSync(exe,["optimize",input,...options],{cwd,stdio:["ignore",fd,"pipe"]});
                assert.equal(failed.status,2,failed.stderr?.toString());
            }
        } finally {
            fs.closeSync(fd);
        }
    }
    for (const previous of reports) assert.ok(fs.existsSync(path.join(cwd,previous)));
    assert.equal(fs.readdirSync(path.join(cwd,"runs"),{recursive:true})
        .filter(p=>p.endsWith("asset-report.html")).length,reports.size);
});
