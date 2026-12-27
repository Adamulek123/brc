import assert from "node:assert/strict"
import childProcess from "node:child_process"
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { join, resolve } from "node:path"
import { test } from "node:test"
import { startWorker } from "./worker.mjs"

const binary = process.env.BRC_BIN ?? "target/release/" + (process.platform === "win32" ? "brc.exe" : "brc")

// Use real pipes, including EOF and process exit, with controlled worker output.
function brokenWorker(t, output, code = 0, afterEnd = "") {
    const { spawn } = childProcess
    const script = `process.stdin.once("data", () => {
        process.stdout.write(Buffer.from(${JSON.stringify([...Buffer.from(output)])}))
        const extra = ${JSON.stringify(afterEnd)}
        if (extra) process.stdin.once("end", () => process.stdout.write(extra))
        else process.stdin.destroy()
        process.exitCode = ${code}
    })`
    const stub = t.mock.method(childProcess, "spawn", (_, __, options) =>
        spawn(process.execPath, ["-e", script], options))
    try {
        return startWorker("stub")
    } finally {
        stub.mock.restore()
    }
}

for (const [name, output, reason = /Invalid BRC reply/] of [
    ["missing newline", '{"exit":0,"result":{}}', /stopped before replying/],
    ["truncated JSON at EOF", '{"exit":0,"result":', /stopped before replying/],
    ["malformed JSON line", '{"exit":0,"result":\n', SyntaxError],
    ["missing result", '{"exit":0}\n'],
    ["error on measured miss", '{"exit":1,"error":"bad"}\n'],
    ["result and error", '{"exit":0,"result":{},"error":"bad"}\n'],
    ["missing error", '{"exit":2,"result":{}}\n'],
    ["contradictory project exit", '{"exit":0,"result":{"project":true,"project_exit":2,"status":"blocked","assets":[{"status":"failed","error":"bad"}]}}\n'],
    ["missing asset error", '{"exit":2,"result":{"project":true,"project_exit":2,"status":"blocked","assets":[{"status":"failed"}]}}\n'],
    ["contradictory batch exit", '{"exit":0,"result":{"fits":[{"exit":2,"error":"bad"}]}}\n'],
    ["invalid UTF-8", Buffer.concat([Buffer.from('{"exit":2,"error":"'), Buffer.of(255), Buffer.from('"}\n')]), /encoded data/],
]) {
    test(`broken transport ends the session (${name})`, async t => {
        const worker = brokenWorker(t, output)
        await assert.rejects(worker.request({ list: true }), reason)
        await assert.rejects(worker.request({ list: true }), reason)
        await assert.rejects(worker.close(), reason)
    })
}

test("extra replies in one write break the session", async t => {
    const worker = brokenWorker(t, '{"exit":0,"result":{}}\n{"exit":1,"result":{}}\n')
    // The first reply can complete if the second arrives in a later chunk.
    const [request, shutdown] = await Promise.allSettled([worker.request({ list: true }), worker.close()])
    assert.equal(shutdown.status, "rejected")
    if (request.status === "fulfilled") {
        assert.deepEqual(request.value, { exit: 0, result: {} })
        assert.match(shutdown.reason.message, /Unexpected BRC reply/)
    } else {
        assert.match(request.reason.message, /Extra data after BRC reply/)
        assert.match(shutdown.reason.message, /Extra data after BRC reply/)
    }
})

test("extra replies in a later read break shutdown", async t => {
    // The child cannot send the second line until close() ends stdin.
    const worker = brokenWorker(t, '{"exit":0,"result":{}}\n', 0, '{"exit":1,"result":{}}\n')
    const reply = await worker.request({ list: true })
    await assert.rejects(worker.close(), /Unexpected BRC reply/)
    assert.deepEqual(reply, { exit: 0, result: {} })
})

test("after termination a fresh worker drains a pending fit batch on close", async t => {
    const failed = brokenWorker(t, "", 17)
    await assert.rejects(failed.request({ list: true }), /stopped/)
    await assert.rejects(failed.close(), /stopped/)
    await assert.rejects(failed.request({ list: true }))

    const worker = startWorker(resolve(binary))
    const job = {
        input: "cases.json/missing.glb", triangles: 3000, texture_bytes: 524288, packet_bytes: 1600000, parts: 12,
    }
    const [reply] = await Promise.all([worker.request([job]), worker.close(), worker.close()])
    assert.equal(reply.exit, 2)
    assert.equal(reply.result.fits[0].exit, 2)
    assert.ok(reply.result.fits[0].error)
    await assert.rejects(worker.request({ list: true }), /closed/)
})

test("a directory input error preserves the other rows and the worker", async t => {
    mkdirSync("runs", { recursive: true })
    const dir = mkdtempSync(join("runs", "worker-project-"))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
    writeFileSync(join(dir, "bad.glb"), "invalid")
    writeFileSync(join(dir, "scene.blend"), "")
    const worker = startWorker(resolve(binary), dir)
    try {
        const reply = await worker.request({ op: "optimize", input: ".", target: "roblox-mobile", plan: true })
        assert.equal(reply.exit, 2)
        const [bad, scene] = reply.result.assets
        assert.equal(bad.path, "bad.glb")
        assert.ok(bad.error)
        assert.equal(scene.status, "manual_review")
        assert.equal((await worker.request({ capabilities: true })).exit, 0)
    } finally {
        await worker.close()
    }
})

test("a missing executable rejects the request and shutdown", async () => {
    const worker = startWorker(resolve("runs/no-such-worker/brc"))
    await assert.rejects(worker.request({ list: true }), /ENOENT/)
    await assert.rejects(worker.close(), /ENOENT/)
})

test("one release worker preserves exits, reads edits and rejects concurrent requests", async t => {
    mkdirSync("runs", { recursive: true })
    const dir = mkdtempSync(join("runs", "worker-test-"))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
    cpSync("fixtures/burst", join(dir, "fixtures/burst"), { recursive: true })
    const json = file => JSON.parse(readFileSync(file, "utf8"))
    const cases = json("cases.json").filter(row => row.id === "burst")
    writeFileSync(join(dir, "cases.json"), JSON.stringify(cases))
    const worker = startWorker(resolve(binary), dir)
    const job = { focus: ["burst/6"], scores_only: true, brief: true, against: "baseline.json" }
    try {
        const first = worker.request(job)
        await assert.rejects(worker.request(job), /busy/)
        const bad = await first
        assert.equal(bad.exit, 2)
        assert.ok(bad.error)

        // Generate current fixture IDs so the temporary baseline remains valid after edits.
        const seed = await worker.request({ scores_only: true, brief: true })
        assert.equal(seed.exit, 0, seed.error)
        const baseline = json(join(dir, seed.result.evidence, "scores.json"))
        const path = join(dir, job.against)
        writeFileSync(path, JSON.stringify(baseline))
        const ok = await worker.request(job)
        assert.equal(ok.exit, 0)
        assert.equal(ok.result.gate_passed, true)
        const scores = json(join(dir, ok.result.evidence, "scores.json"))
        assert.equal(scores.frames["burst/6"].fixture, baseline.frames["burst/6"].fixture)
        assert.ok(scores.frames["burst/6"].metrics.motion > 0)

        baseline.frames["burst/6"].metrics.motion = 0
        writeFileSync(path, JSON.stringify(baseline))
        const miss = await worker.request(job)
        assert.equal(miss.exit, 1)
        assert.equal(miss.result.gate_passed, false)
        assert.notEqual(miss.result.evidence, ok.result.evidence)
        assert.equal((await worker.request({ list: true })).exit, 0)
    } finally {
        await worker.close()
    }
    await assert.rejects(worker.request(job), /closed/)
})
