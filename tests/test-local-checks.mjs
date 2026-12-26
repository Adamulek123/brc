import assert from "node:assert/strict"
import { spawnSync } from "node:child_process"
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { join } from "node:path"
import test from "node:test"
import { fileURLToPath, pathToFileURL } from "node:url"

// Use Node as both tools in a disposable checkout. Each subcommand names a
// script, so the tests exercise real process and file handling without Cargo.
function fixture(t) {
    const runs = fileURLToPath(new URL("../runs/", import.meta.url))
    mkdirSync(runs, { recursive: true })
    const root = mkdtempSync(join(runs, "check test "))
    t.after(() => rmSync(root, { recursive: true }))
    mkdirSync(join(root, "scripts"))
    copyFileSync(new URL("../scripts/run-state.mjs", import.meta.url), join(root, "scripts", "run-state.mjs"))
    const module = join(root, "scripts", "local-checks.mjs")
    copyFileSync(new URL("../scripts/local-checks.mjs", import.meta.url), module)
    for (const file of ["fmt", "clippy", "test", "build", "run",
                        "scripts/test_mobile_suite.py", "scripts/test_production.py"]) {
        writeFileSync(join(root, file), 'console.log(JSON.stringify(process.argv.slice(2)))')
    }
    return { root, module: pathToFileURL(module) }
}

const commands = { cargo: process.execPath, python: process.execPath }
const read = path => JSON.parse(readFileSync(path, "utf8"))

test("reports live progress and preserves both preview gates", async t => {
    const { module } = fixture(t)
    const { startChecks, readRun } = await import(module)
    const job = startChecks(commands)
    assert.equal(job.status().status, "running")
    const result = await job.done
    assert.equal(result.status, "passed")
    assert.equal(result.code, 0)
    assert.deepEqual(read(join(job.directory, "result.json")), result)
    assert.deepEqual(readRun(job.directory), result)
    assert.deepEqual(job.status(), result)
    for (const step of ["focus", "full"]) {
        const flags = read(join(job.directory, step + ".log"))
        assert.ok(flags.includes(step === "focus" ? "burst/6" : "--all"))
        assert.ok(flags.includes("--release"))
        assert.equal(flags[flags.indexOf("--against") + 1], "baselines/preview.json")
    }
})

test("stops at a failed check and retains stderr and exit code", async t => {
    const { root, module } = fixture(t)
    writeFileSync(join(root, "clippy"), 'console.error("lint failed"); process.exitCode = 7')
    const { startChecks } = await import(module)
    const job = startChecks(commands)
    const result = await job.done
    assert.equal(result.status, "failed")
    assert.equal(result.step, "clippy")
    assert.equal(result.code, 7)
    assert.match(readFileSync(result.log, "utf8"), /lint failed/)
    assert.equal(existsSync(join(job.directory, "tests.log")), false)
})

test("missing commands produce distinct failed runs", async t => {
    const { root, module } = fixture(t)
    const { startChecks } = await import(module)
    const missing = { cargo: join(root, "missing") }
    const a = startChecks(missing)
    const b = startChecks(missing)
    assert.notEqual(a.directory, b.directory)
    for (const result of await Promise.all([a.done, b.done])) {
        assert.equal(result.status, "failed")
        assert.match(result.error, /ENOENT/)
    }
})

test("an interrupted child stops the sequence", async t => {
    const { root, module } = fixture(t)
    writeFileSync(join(root, "fmt"), 'process.kill(process.pid, "SIGTERM")')
    const { startChecks } = await import(module)
    const job = startChecks(commands)
    const result = await job.done
    assert.equal(result.status, "failed")
    assert.equal(result.step, "format")
    // Windows can report termination as a nonzero exit instead of a signal.
    if (process.platform === "win32") assert.ok(result.code || result.signal === "SIGTERM")
    else assert.equal(result.signal, "SIGTERM")
    assert.equal(existsSync(join(job.directory, "clippy.log")), false)
    assert.deepEqual(read(join(job.directory, "result.json")), result)
})

test("a lost session leaves a recoverable, non-passing record", async t => {
    const { module } = fixture(t)
    const { readRun } = await import(module)
    // End the owner before it can handle the child's close event.
    const parent = spawnSync(process.execPath, ["--input-type=module", "-e", `
        import { startChecks } from ${JSON.stringify(module.href)}
        import { writeSync } from "node:fs"
        const job = startChecks({ cargo: process.execPath, python: process.execPath })
        writeSync(1, job.directory)
        process.exit(0)
    `], { encoding: "utf8", timeout: 10000 })
    assert.equal(parent.status, 0, parent.stderr)
    const directory = parent.stdout
    assert.equal(existsSync(join(directory, "clippy.log")), false)
    const state = readRun(directory)
    assert.equal(state.status, "interrupted")
    assert.equal(state.log, join(directory, "format.log"))
    assert.equal(state.step, "format")
    writeFileSync(join(directory, "result.json.tmp"), '{"status":"passed","code":0}')
    assert.equal(readRun(directory).status, "interrupted")
    writeFileSync(join(directory, "result.json"), "{")
    assert.equal(readRun(directory).status, "incomplete")
    const retry = (await import(module)).startChecks(commands)
    assert.notEqual(retry.directory, directory)
    assert.equal((await retry.done).status, "passed")
    assert.equal(readRun(directory).status, "incomplete")
})

test("result publication failures fail the run and preserve startup errors", async t => {
    const { root, module } = fixture(t)
    const { startChecks } = await import(module)
    const missing = { cargo: join(root, "missing") }
    for (const [options, step] of [[commands, "full"], [missing, "format"]]) {
        const job = startChecks(options)
        const path = join(job.directory, "result.json")
        writeFileSync(path, "reserved")
        const result = await job.done
        assert.equal(result.status, "failed")
        assert.deepEqual(job.status(), result)
        assert.equal(readFileSync(path, "utf8"), "reserved")
        assert.match(result.error, /EEXIST/)
        assert.equal(result.step, step)
        if (step === "format") assert.match(result.error, /ENOENT/)
    }
})

test("the optional launcher handles only release builds and preserves the chosen Cargo", async t => {
    const { root, module } = fixture(t)
    writeFileSync(join(root, "scripts", "agent-cargo.mjs"),
        "console.log(JSON.stringify(process.argv.slice(2)))")
    const { startChecks } = await import(module)
    const job = startChecks(commands)
    assert.equal((await job.done).status, "passed")
    for (const [step, subcommand] of [["tests", "test"], ["build", "build"], ["focus", "run"], ["full", "run"]]) {
        const args = read(join(job.directory, step + ".log"))
        assert.deepEqual(args.slice(0, 3), ["--cargo", commands.cargo, subcommand])
        assert.ok(args.includes("--release") && args.includes("--locked"))
        if (subcommand === "run") assert.ok(args.includes("baselines/preview.json"))
    }
    assert.deepEqual(read(join(job.directory, "format.log")), ["--check"])
    assert.equal(read(join(job.directory, "clippy.log"))[0], "--release")
    assert.deepEqual(read(join(job.directory, "mobile.log")), [])
    assert.deepEqual(read(join(job.directory, "production.log")), [])
})
