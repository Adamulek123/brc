import assert from "node:assert/strict"
import { execFileSync } from "node:child_process"
import { mkdirSync, mkdtempSync, rmSync } from "node:fs"
import { join } from "node:path"
import { test } from "node:test"
import { revisionReader } from "./revision-reader.mjs"

const git = (...args) => execFileSync("git", args, { encoding: "utf8", windowsHide: true })
const commit = git("rev-parse", "HEAD").trim()

test("reads successive ranges from Git, including a multi-chunk UTF-8 blob", async t => {
    const reader = revisionReader()
    t.after(reader.close)
    for (const [file, first, last] of [
        ["docs/production.md", 1, 15],
        ["docs/measurements/mobile-matrix-windows.json", 510, 550],
        ["scripts/mobile_suite.py", 120, 143],
    ]) {
        const expected = git("show", commit + ":" + file)
            .split(/\r?\n/).slice(first - 1, last).join("\n")
        assert.ok(expected.length)
        assert.equal(await reader.lines(commit, file, first, last), expected)
    }
})

test("rejects malformed queries and prevents overlapping reads", async t => {
    const reader = revisionReader()
    t.after(reader.close)
    await assert.rejects(reader.lines("HEAD", "README.md", 1, 1), /commit SHA/)
    await assert.rejects(reader.lines(commit.slice(0, 7), "README.md", 1, 1), /full 40-character/)
    await assert.rejects(reader.lines(commit, "one\ntwo", 1, 1), /single-line/)
    await assert.rejects(reader.lines(commit, "README.md", 4, 2), RangeError)
    const first = reader.lines(commit, "README.md", 1, 1)
    await assert.rejects(reader.lines(commit, "README.md", 2, 2), /busy/)
    await first
    reader.close()
    await assert.rejects(reader.lines(commit, "README.md", 1, 1), /closed/)
})

test("reads the pinned blob through EOF even with a local replacement", async t => {
    mkdirSync("runs", { recursive: true })
    const dir = mkdtempSync(join("runs", "revision-test-"))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
    const local = (input, ...args) => execFileSync("git", ["--git-dir", dir, ...args], {
        input, encoding: "utf8", windowsHide: true,
    }).trim()
    local("", "init", "--bare", "--quiet", "--object-format=sha1")
    const blob = local("café\r\n\r\n", "hash-object", "-w", "--stdin")
    const other = local("replacement", "hash-object", "-w", "--stdin")
    const tree = local(`100644 blob ${blob}\tnote\n`, "mktree")
    const id = local("fixture", "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit-tree", tree)
    local("", "replace", blob, other)

    const reader = revisionReader(dir)
    try {
        assert.equal(await reader.lines(id, "note", 1, 5), "café\n")
        await assert.rejects(reader.lines(tree, "note", 1, 1), /missing/)
    } finally {
        await reader.close()
    }
})

test("a missing path ends the session instead of returning partial data", async t => {
    const reader = revisionReader()
    t.after(reader.close)
    await assert.rejects(reader.lines(commit, "no-such-file.xyz", 1, 2), /missing/)
    await assert.rejects(reader.lines(commit, "README.md", 1, 1), /closed/)
})
