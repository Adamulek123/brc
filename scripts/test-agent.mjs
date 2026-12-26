import assert from "node:assert/strict"
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { join } from "node:path"
import { test } from "node:test"
import { pathToFileURL } from "node:url"

function checkout(t) {
    mkdirSync("runs", { recursive: true })
    const dir = mkdtempSync(join("runs", "agent tools-"))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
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
    writeFileSync(file, "edited")
    assert.equal(brc.lines(file, 1, 1), "edited")
    assert.deepEqual(brc.files(dir, ".txt"), ["sample.txt"])
    assert.equal(brc.fingerprint(file).bytes, 6)
    assert.throws(() => brc.lines(file, 0, 3), RangeError)
    await brc.close()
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
