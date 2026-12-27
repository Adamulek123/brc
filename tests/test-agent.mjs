import assert from "node:assert/strict"
import { spawnSync } from "node:child_process"
import { copyFileSync, mkdirSync, writeFileSync } from "node:fs"
import { join } from "node:path"
import { test } from "node:test"
import { pathToFileURL } from "node:url"
import { scratch } from "./scratch.mjs"

function checkout(t) {
    const dir = scratch(t, "agent tools-")
    for (const file of ["agent.mjs", "artifacts.mjs", "report-status.mjs"]) {
        copyFileSync(join("scripts", file), join(dir, file))
    }
    return dir
}

test("base tools read current files without any optional modules", async t => {
    const dir = checkout(t)
    const { default: brc } = await import(pathToFileURL(join(dir, "agent.mjs")))
    assert.equal(brc.request, undefined)
    const file = join(dir, "sample.txt")
    writeFileSync(file, "hello\r\nworld")
    assert.equal(brc.lines(file, 2, 2), "world")
    writeFileSync(file, "hello\r\nworld\r\n")
    assert.equal(brc.lines(file, 1, 10), "hello\nworld")
    writeFileSync(file, "hello\n\n")
    assert.equal(brc.lines(file, 1, 10), "hello\n")
    writeFileSync(file, "edited")
    assert.equal(brc.lines(file, 1, 1), "edited")
    assert.deepEqual(brc.files(dir, ".txt"), ["sample.txt"])
    assert.equal(brc.fingerprint(file).bytes, 6)
    assert.throws(() => brc.lines(file, 0, 3), RangeError)
    await brc.close()
})

test("a missing dependency in an installed helper surfaces at import", async t => {
    const dir = checkout(t)
    writeFileSync(join(dir, "inspect.mjs"), 'import "./missing-dependency.mjs"')
    await assert.rejects(import(pathToFileURL(join(dir, "agent.mjs"))), /missing-dependency/)
})

test("checks respect CARGO_HOME when Cargo is missing from PATH and no launcher is installed", t => {
    const dir = checkout(t)
    const home = join(dir, "custom cargo")
    mkdirSync(join(home, "bin"), { recursive: true })
    const cargo = join(home, "bin", process.platform === "win32" ? "cargo.exe" : "cargo")
    writeFileSync(cargo, "")
    writeFileSync(join(dir, "local-checks.mjs"), "export const startChecks = options => options?.cargo")
    const child = spawnSync(process.execPath, ["--input-type=module", "-e", `
        import brc from "./agent.mjs"
        console.log(await brc.checks())
        console.log(await brc.checks({ cargo: "chosen" }))
    `], { cwd: dir, env: { ...process.env, PATH: dir, CARGO_HOME: home }, encoding: "utf8", windowsHide: true })
    assert.equal(child.status, 0, child.stderr)
    assert.deepEqual(child.stdout.trim().split(/\r?\n/), [cargo, "chosen"])
})

test("a worker shutdown failure waits for the reader, blocks checks and allows restart", async t => {
    const dir = checkout(t)
    writeFileSync(join(dir, "worker.mjs"), `
        let starts = 0
        export function startWorker() {
            const id = ++starts
            return {
                request: () => id,
                close() { if (id === 1) throw new Error("worker close failed") },
            }
        }
    `)
    writeFileSync(join(dir, "revision-reader.mjs"), `
        import { setImmediate } from "node:timers/promises"
        export let active = 0
        export function revisionReader() {
            active++
            return {
                lines: () => active,
                async close() {
                    await setImmediate()
                    active--
                },
            }
        }
    `)
    writeFileSync(join(dir, "local-checks.mjs"), `
        export let starts = 0
        export const startChecks = () => ++starts
    `)
    const { default: brc } = await import(pathToFileURL(join(dir, "agent.mjs")))
    const reader = await import(pathToFileURL(join(dir, "revision-reader.mjs")))
    assert.equal(await brc.request({}), 1)
    assert.equal(await brc.at(), 1)
    await assert.rejects(brc.checks(), /worker close failed/)
    assert.equal(reader.active, 0)
    assert.equal(await brc.request({}), 2)
    assert.equal(await brc.at(), 1)
    assert.equal(await brc.checks({ cargo: "custom" }), 1)
})

test("discovers helpers, reuses both processes and closes them before checks", async t => {
    const dir = checkout(t)
    for (const [file, name, method] of [
        ["worker", "startWorker", "request"], ["revision-reader", "revisionReader", "lines"],
    ]) {
        writeFileSync(join(dir, file + ".mjs"), `
            export let active = 0
            export function ${name}() {
                active++
                let calls = 0
                return { ${method}: () => ++calls, close: () => { active-- } }
            }
        `)
    }
    writeFileSync(join(dir, "local-checks.mjs"), `
        import { active as workers } from "./worker.mjs"
        import { active as readers } from "./revision-reader.mjs"
        export const startChecks = () => workers + readers
    `)
    const { default: brc } = await import(pathToFileURL(join(dir, "agent.mjs")))
    assert.equal(await brc.request({}), 1)
    assert.equal(await brc.request({}), 2)
    assert.equal(await brc.at(), 1)
    assert.equal(await brc.at(), 2)
    assert.equal(await brc.checks(), 0)
    assert.equal(await brc.request({}), 1)
    await brc.close()
})
