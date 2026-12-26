import assert from "node:assert/strict"
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { join } from "node:path"
import { test } from "node:test"
import { statusChanges } from "../scripts/report-status.mjs"

function reports(t) {
    mkdirSync("runs", { recursive: true })
    const dir = mkdtempSync(join("runs", "status-test-"))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
    return [join(dir, "before.json"), join(dir, "after.json")]
}

test("includes added and missing keys, preserves failures and reads edits", t => {
    const [a, b] = reports(t)
    const pass = { status: "passed" }
    const miss = { status: "budget" }
    writeFileSync(a, JSON.stringify({ rows: { z: miss, x: pass, y: pass } }))
    writeFileSync(b, JSON.stringify({ rows: { x: miss, w: pass, y: pass } }))
    assert.deepEqual(statusChanges(a, b), [
        { key: "w", before: null, after: "passed" },
        { key: "x", before: "passed", after: "budget" },
        { key: "z", before: "budget", after: null },
    ])
    writeFileSync(b, JSON.stringify({ rows: { z: miss, x: pass, y: pass } }))
    assert.deepEqual(statusChanges(a, b), [])
})

test("keeps retries separate and rejects malformed evidence", t => {
    const [a, b] = reports(t)
    writeFileSync(a, JSON.stringify({ rows: {}, standard_retry: {} }))
    writeFileSync(b, JSON.stringify({ rows: {}, standard_retry: { k: { status: "lighting" } } }))
    assert.deepEqual(statusChanges(a, b), [])
    assert.deepEqual(statusChanges(a, b, "standard_retry"), [
        { key: "k", before: null, after: "lighting" },
    ])
    for (const invalid of ["{", "{}", '{"rows":[]}', '{"rows":{"x":{}}}']) {
        writeFileSync(b, invalid)
        assert.throws(() => statusChanges(a, b))
    }
})

test("the published v3 and v4 default fits changed three row statuses", () => {
    const report = version => "docs/measurements/production-v" + version + "-windows.json"
    assert.deepEqual(statusChanges(report(3), report(4)), [
        "khronos-carconcept/standard",
        "khronos-diffusetransmissionteacup/compact",
        "ph-concrete-road-barrier/compact",
    ].map(key => ({ key, before: "visual", after: "passed" })))
})
