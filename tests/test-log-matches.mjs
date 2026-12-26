import assert from "node:assert/strict"
import { appendFileSync, mkdirSync, mkdtempSync, rmSync, truncateSync, writeFileSync } from "node:fs"
import { join } from "node:path"
import { test } from "node:test"
import { logMatches } from "../scripts/log-matches.mjs"

function log(t) {
    mkdirSync("runs", { recursive: true })
    const dir = mkdtempSync(join("runs", "log-test-"))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
    return join(dir, "test.log")
}

test("counts all matches and keeps context around the most recent ones", async t => {
    const file = log(t)
    writeFileSync(file, "error A\r\nstart\r\nerror B\r\nend\r\nerror C")
    assert.deepEqual(await logMatches(file, /^error/, { last: 2, context: 1 }), {
        count: 3,
        hits: [
            { line: 3, text: "error B", before: ["start"], after: ["end"] },
            { line: 5, text: "error C", before: ["end"], after: [] },
        ],
    })
    appendFileSync(file, "…\n")
    assert.equal((await logMatches(file, /error C/)).hits[0].text, "error C…")
    writeFileSync(file, "")
    assert.deepEqual(await logMatches(file, /^$/), { count: 0, hits: [] })
})

test("reports missing, malformed, oversized and overbroad reads", async t => {
    const file = log(t)
    await assert.rejects(logMatches(file, /error/), /ENOENT/)
    await assert.rejects(logMatches(file, /error/g), TypeError)
    await assert.rejects(logMatches(file, /error/, { last: 0 }), RangeError)
    writeFileSync(file, new Uint8Array([255]))
    await assert.rejects(logMatches(file, /./), TypeError)
    writeFileSync(file, "a".repeat(32769))
    await assert.rejects(logMatches(file, /a/), RangeError)
    truncateSync(file, 8 * 1024 * 1024 + 1)
    await assert.rejects(logMatches(file, /a/), RangeError)
})
