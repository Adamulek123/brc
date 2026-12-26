import assert from "node:assert/strict"
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { join } from "node:path"
import test from "node:test"
import { fileURLToPath } from "node:url"
import { findText, tail } from "../scripts/inspect.mjs"

function fixture(t) {
    const runs = fileURLToPath(new URL("../runs/", import.meta.url))
    mkdirSync(runs, { recursive: true })
    const dir = mkdtempSync(join(runs, "inspect-"))
    t.after(() => rmSync(dir, { recursive: true }))
    return join(dir, "test log.txt")
}

test("tail sees changes, empty files, CRLF and incomplete lines", t => {
    const file = fixture(t)
    writeFileSync(file, "")
    assert.equal(tail(file), "")
    writeFileSync(file, "old\r\ncafé\r\n\r\nlast\r\n")
    assert.equal(tail(file, 3), "café\n\nlast")
    writeFileSync(file, "new\nunfinished")
    assert.equal(tail(file, 1), "unfinished")
    assert.throws(() => tail(file, 0), RangeError)
    assert.throws(() => tail(file + ".missing"), /ENOENT/)
})

test("tail marks clipped lines and search refuses oversized files", t => {
    const file = fixture(t)
    writeFileSync(file, "x".repeat(2200000) + "\nlast")
    assert.match(tail(file, 2), /^\[earlier bytes omitted\] x+\nlast$/)
    assert.equal(tail(file, 1), "last")
    assert.throws(() => findText("last", file), RangeError)
})

test("tail skips the fragment of a UTF-8 character at the start of the window", t => {
    const file = fixture(t)
    const rest = "é" + "x".repeat(65531)
    writeFileSync(file, "🙂" + rest)
    assert.equal(tail(file), "[earlier bytes omitted] " + rest)
})

test("literal search returns current line numbers in file order and marks omitted hits", t => {
    const a = fixture(t), b = fixture(t)
    writeFileSync(a, "ax\n.*\r\n")
    writeFileSync(b, ".*two\n")
    assert.equal(findText(".*", a, b), a + ":2:.*\n" + b + ":1:.*two")
    assert.equal(findText("none", b), "")
    writeFileSync(a, "a\n".repeat(101))
    assert.match(findText("a", a), /:100:a\n\[more matches omitted\]$/)
    assert.throws(() => findText("", a))
})

test("search counts separators and keeps the omission marker within the output limit", t => {
    const file = fixture(t)
    const first = file + ":1:x"
    const prefix = first + "\n" + file + ":2:"
    const line = "x".repeat(32768 - prefix.length)
    writeFileSync(file, "x\n" + line)
    assert.equal(findText("x", file), prefix + line)
    for (const extra of ["x", "\nx"]) {
        writeFileSync(file, "x\n" + line + extra)
        assert.equal(findText("x", file), first + "\n[more matches omitted]")
    }
})
