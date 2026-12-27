import assert from "node:assert/strict"
import { spawnSync } from "node:child_process"
import childProcess from "node:child_process"
import { EventEmitter } from "node:events"
import { copyFileSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { syncBuiltinESMExports } from "node:module"
import { join } from "node:path"
import { pathToFileURL } from "node:url"
import { test } from "node:test"
import { readRun, run } from "../scripts/agent-jobs.mjs"
import { scratch } from "./scratch.mjs"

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
    assert.deepEqual(readRun(job.directory), answer)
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

async function withLauncher(t) {
    const dir = scratch(t, "job fixture-")
    copyFileSync(new URL("../scripts/run-state.mjs", import.meta.url), join(dir, "run-state.mjs"))
    const script = join(dir, "agent-jobs.mjs")
    copyFileSync(new URL("../scripts/agent-jobs.mjs", import.meta.url), script)
    writeFileSync(join(dir, "agent-cargo.mjs"),
        "console.log(JSON.stringify(process.argv.slice(2))); process.exitCode = 7")
    return import(pathToFileURL(script).href)
}

test("release Cargo jobs discover a sibling launcher and keep literal arguments", async t => {
    const fixture = await withLauncher(t)
    const args = ["run", "--release", "--", "a & b"]
    const job = fixture.run("cargo", args)
    t.after(() => rmSync(job.directory, { recursive: true, force: true }))
    const result = await job.done
    assert.equal(result.status, "failed")
    assert.equal(result.code, 7)
    assert.deepEqual(JSON.parse(readFileSync(job.log, "utf8")), args)
})

test("Cargo retries preserve the original arguments and ignore program flags for launcher selection", async t => {
    const fixture = await withLauncher(t)
    const calls = []
    t.mock.method(childProcess, "spawn", (file, args) => {
        calls.push([file, ...args])
        const child = new EventEmitter()
        queueMicrotask(() => {
            if (file === "cargo") child.emit("error", Object.assign(new Error(), { code: "ENOENT", path: file }))
            else child.emit("close", 0, null)
        })
        return child
    })
    syncBuiltinESMExports()
    t.after(() => {
        t.mock.restoreAll()
        syncBuiltinESMExports()
    })
    const args = ["run", "--", "--release"]
    const home = join(process.cwd(), "custom cargo")
    const previous = process.env.CARGO_HOME
    process.env.CARGO_HOME = home
    t.after(() => {
        if (previous === undefined) delete process.env.CARGO_HOME
        else process.env.CARGO_HOME = previous
    })
    const job = fixture.run("cargo", args)
    t.after(() => rmSync(job.directory, { recursive: true, force: true }))
    args[0] = "test"
    assert.equal((await job.done).status, "passed")
    assert.deepEqual(calls[0], ["cargo", "run", "--", "--release"])
    assert.equal(calls[1][0], join(home, "bin", process.platform === "win32" ? "cargo.exe" : "cargo"))
    assert.deepEqual(calls[1].slice(1), calls[0].slice(1))
})

test("a lost session leaves a recoverable, non-passing record", async t => {
    const module = new URL("../scripts/agent-jobs.mjs", import.meta.url)
    // End the owner before it can handle the child's close event.
    const parent = spawnSync(process.execPath, ["--input-type=module", "-e", `
        import { run } from ${JSON.stringify(module.href)}
        import { writeSync } from "node:fs"
        const job = run(process.execPath, ["-e", "void 0"])
        writeSync(1, job.directory)
        process.exit(0)
    `], { encoding: "utf8", timeout: 10000 })
    assert.equal(parent.status, 0, parent.stderr)
    const directory = parent.stdout
    t.after(() => rmSync(directory, { recursive: true, force: true, maxRetries: 5 }))
    const state = readRun(directory)
    assert.equal(state.status, "interrupted")
    assert.equal(state.log, join(directory, "output.log"))
    assert.equal(state.owner, parent.pid)
    writeFileSync(join(directory, "result.json.tmp"), '{"status":"passed","code":0}')
    assert.equal(readRun(directory).status, "interrupted")
    writeFileSync(join(directory, "result.json"), "{")
    assert.equal(readRun(directory).status, "incomplete")
    const retry = start(t, process.execPath, ["-e", "void 0"])
    assert.notEqual(retry.directory, directory)
    assert.equal((await retry.done).status, "passed")
    assert.equal(readRun(directory).status, "incomplete")
})

test("a result published during the owner probe takes precedence", t => {
    const directory = scratch(t, "recovery-")
    writeFileSync(join(directory, "pending.json"), JSON.stringify({ owner: process.pid }))
    const result = { status: "passed", code: 0, log: join(directory, "output.log") }
    t.mock.method(process, "kill", (pid, signal) => {
        assert.equal(pid, process.pid)
        assert.equal(signal, 0)
        writeFileSync(join(directory, "result.json"), JSON.stringify(result))
        throw Object.assign(new Error(), { code: "ESRCH" })
    })
    assert.deepEqual(readRun(directory), result)
})
