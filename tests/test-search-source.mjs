import assert from "node:assert/strict"
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs"
import { join, resolve } from "node:path"
import { test } from "node:test"
import { searchSource } from "../scripts/search-source.mjs"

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

test("counts only separators between hits at the output limit", async t => {
    const root = checkout(t)
    const first = join("src", "a.rs")
    const second = join("src", "sub", "b.rs")
    const prefix = first + ":1:x\n" + second + ":1:"
    const line = "x".repeat(32768 - prefix.length)
    writeFileSync(join(root, first), "x\n")
    writeFileSync(join(root, second), line)
    assert.equal(await searchSource("src", /x/, root), prefix + line)
    writeFileSync(join(root, second), line + "x")
    await assert.rejects(searchSource("src", /x/, root), RangeError)
})

test("skips linked source folders and linked subdirectories", async t => {
    const root = checkout(t)
    const target = resolve(root, "other")
    mkdirSync(target)
    writeFileSync(join(target, "linked.md"), "match")
    writeFileSync(join(target, "linked.rs"), "match")
    const type = process.platform === "win32" ? "junction" : "dir"
    symlinkSync(target, join(root, "docs"), type)
    symlinkSync(target, join(root, "src", "link"), type)
    assert.equal(await searchSource("docs", /match/, root), "")
    assert.equal(await searchSource("src", /match/, root), "")
})
