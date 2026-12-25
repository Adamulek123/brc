import assert from "node:assert/strict"
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { join, resolve } from "node:path"
import { test } from "node:test"
import { startWorker } from "./worker.mjs"

const binary = process.env.BRC_BIN ?? "target/release/" + (process.platform === "win32" ? "brc.exe" : "brc")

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

        const baseline = json("baselines/preview.json")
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
