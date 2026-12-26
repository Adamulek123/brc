import assert from "node:assert/strict"
import { Buffer } from "node:buffer"
import { createHash } from "node:crypto"
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { join } from "node:path"
import { test } from "node:test"
import { files, fingerprint } from "../scripts/artifacts.mjs"

function scratch(t) {
    mkdirSync("runs", { recursive: true })
    const dir = mkdtempSync(join("runs", "artifact-test-"))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
    return dir
}

test("lists regular files by exact suffix and sees new captures", t => {
    const dir = scratch(t)
    mkdirSync(join(dir, "folder.png"))
    writeFileSync(join(dir, "report.json"), "{}")
    writeFileSync(join(dir, "2.png"), "second")
    assert.deepEqual(files(dir, ".png"), ["2.png"])
    writeFileSync(join(dir, "1.png"), "first")
    assert.deepEqual(files(dir), ["1.png", "2.png", "report.json"])
    assert.throws(() => files(join(dir, "missing")))
})

test("hashes empty and multi-chunk files and rereads same-size edits", t => {
    const file = join(scratch(t), "candidate module.rbxmx")
    assert.throws(() => fingerprint(file))
    for (const data of [Buffer.alloc(0), Buffer.alloc(524289, 255), Buffer.alloc(524289, 1)]) {
        writeFileSync(file, data)
        assert.deepEqual(fingerprint(file), {
            bytes: data.length,
            sha256: createHash("sha256").update(data).digest("hex"),
        })
    }
})
