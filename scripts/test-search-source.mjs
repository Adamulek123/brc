import assert from "node:assert/strict"
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { join } from "node:path"
import { test } from "node:test"
import { searchSource } from "./search-source.mjs"

function checkout(t) {
    mkdirSync("runs", { recursive: true })
    const root = mkdtempSync(join("runs", "search-test-"))
    t.after(() => rmSync(root, { recursive: true, force: true }))
    mkdirSync(join(root, "src", "sub"), { recursive: true })
    return root
}

test("searches nested sources in path order and picks up additions, edits and removals", async t => {
    const root = checkout(t)
    const file = join("src", "sub", "b.rs")
    const first = join("src", "a.rs")
    const search = () => searchSource("src", /^fn (check|verify)/, root)
    writeFileSync(join(root, file), "// test\r\nfn verify() {}\r\n")
    writeFileSync(join(root, "src", ".hidden.rs"), "fn verify() {}")
    writeFileSync(join(root, "src", "old.rs.bak"), "fn verify() {}")
    assert.equal(await search(), file + ":2:fn verify() {}")
    writeFileSync(join(root, first), "fn check() {}")
    assert.equal(await search(), first + ":1:fn check() {}\n" + file + ":2:fn verify() {}")
    writeFileSync(join(root, file), "fn unrelated() {}")
    rmSync(join(root, first))
    assert.equal(await search(), "")
})

test("reports invalid or overbroad queries instead of partial output", async t => {
    const root = checkout(t)
    await assert.rejects(searchSource("runs", /x/, root), TypeError)
    await assert.rejects(searchSource("src", /x/g, root), TypeError)
    await assert.rejects(searchSource("docs", /x/, root), /ENOENT/)
    writeFileSync(join(root, "src", "large.rs"), "x".repeat(32768))
    await assert.rejects(searchSource("src", /x/, root), RangeError)
})
