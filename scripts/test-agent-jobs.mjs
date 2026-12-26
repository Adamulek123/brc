import assert from "node:assert/strict"
import { mkdirSync, readFileSync, rmSync } from "node:fs"
import { join } from "node:path"
import { test } from "node:test"
import { run } from "./agent-jobs.mjs"

function start(t, ...args) {
    const job = run(...args)
    t.after(() => rmSync(job.directory, { recursive: true, force: true }))
    return job
}

test("nonblocking progress, literal arguments, logs and a durable final result", async t => {
    const job = start(t, process.execPath, ["-e",
        "console.log(process.argv[1]); setTimeout(() => console.error('done'), 100)", "a & b"])
    assert.equal(job.status().status, "running")
    const answer = await job.done
    assert.equal(answer.status, "passed")
    assert.equal(answer.code, 0)
    assert.match(readFileSync(job.log, "utf8"), /a & b\r?\ndone/)
    assert.deepEqual(JSON.parse(readFileSync(join(job.directory, "result.json"))), answer)
    answer.status = "modified"
    assert.equal(job.status().status, "passed")
})

test("independent jobs retain a nonzero exit and startup errors", async t => {
    const miss = start(t, process.execPath, ["-e", "process.exitCode = 1"])
    const missing = start(t, "no-such-brc-command-12345")
    assert.notEqual(miss.directory, missing.directory)
    const [a, b] = await Promise.all([miss.done, missing.done])
    assert.equal(a.status, "failed")
    assert.equal(a.code, 1)
    assert.equal(b.status, "failed")
    assert.match(b.error, /ENOENT/)
    assert.throws(() => run("cargo", "build"), TypeError)
})

test("a failed result write cannot turn into a pass", async t => {
    const job = start(t, process.execPath, ["-e", "process.exitCode = 0"])
    mkdirSync(join(job.directory, "result.json.tmp"))
    const result = await job.done
    assert.equal(result.code, 0)
    assert.equal(result.status, "failed")
    assert.ok(result.publicationError)
})
