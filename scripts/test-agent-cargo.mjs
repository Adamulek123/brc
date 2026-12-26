import assert from "node:assert/strict"
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { spawnSync } from "node:child_process"
import { join, resolve } from "node:path"
import { test } from "node:test"
import { cacheEnvironment } from "./cargo-cache.mjs"

const build = ["build", "--release", "--locked"]

test("no opt-in, incomplete setup and explicit wrapper settings leave Cargo alone", () => {
    const env = {}
    for (const dir of [undefined, "relative", resolve("runs/nonexistent-cache")]) {
        assert.equal(cacheEnvironment(build, env, () => dir), env)
    }
    const unexpected = () => assert.fail("unexpected cache lookup")
    for (const args of [["build"], ["fmt"], ["test", "--profile", "iterate"], ["run", "--", "--release"],
                        [...build, "--config=x"], ["clippy", "--release"]]) {
        assert.equal(cacheEnvironment(args, env, unexpected), env)
    }
    for (const key of ["RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "CARGO_BUILD_RUSTC_WRAPPER",
                       "CARGO_INCREMENTAL", "SCCACHE_DIR"]) {
        const custom = { [key]: "1" }
        assert.equal(cacheEnvironment(build, custom, unexpected), custom)
    }
    for (const key of ["CARGO_BUILD_INCREMENTAL", "CARGO_PROFILE_RELEASE_INCREMENTAL"]) {
        const custom = { [key]: "true" }
        assert.equal(cacheEnvironment(build, custom, unexpected), custom)
    }
})

test("check.ps1 still runs Cargo when Git has no cache key and native failures throw", t => {
    mkdirSync("runs", { recursive: true })
    const dir = mkdtempSync(resolve("runs", "no cache-"))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
    const env = { ...process.env, GIT_DIR: dir }
    const git = spawnSync("git", ["init", "--bare", "--quiet", dir], { env, windowsHide: true })
    if (git.error?.code === "ENOENT") return t.skip("Git unavailable")
    assert.equal(git.status, 0)
    const result = spawnSync("pwsh", ["-NoProfile", "-Command", `
        $PSNativeCommandUseErrorActionPreference = $true
        function cargo { $global:LASTEXITCODE = 0; Write-Output "cargo $($args[0])" }
        & ./scripts/check.ps1 -Only burst -Quality
    `], { encoding: "utf8", windowsHide: true, env })
    if (result.error?.code === "ENOENT") return t.skip("PowerShell unavailable")
    assert.equal(result.status, 0, result.stderr)
    assert.equal(result.stdout.trim(), "cargo run")
})

test("builds share cache configuration without sharing target directories", t => {
    mkdirSync("runs", { recursive: true })
    const dir = mkdtempSync(resolve("runs", "cache test-"))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
    const executable = join(dir, process.platform === "win32" ? "sccache.exe" : "sccache")
    writeFileSync(executable, "")
    writeFileSync(join(dir, "port"), "48567\n")
    const incomplete = {}
    assert.equal(cacheEnvironment(build, incomplete, () => dir), incomplete)
    writeFileSync(join(dir, "config.toml"), "")
    assert.equal(cacheEnvironment(build, { CARGO_PROFILE_RELEASE_INCREMENTAL: "false" }, () => dir).RUSTC_WRAPPER, executable)
    for (const command of ["build", "test", "run"]) {
        const env = { CARGO_TARGET_DIR: command }
        const result = cacheEnvironment([command, "--release"], env, () => dir)
        assert.equal(result.RUSTC_WRAPPER, executable)
        assert.equal(result.SCCACHE_SERVER_PORT, "48567")
        assert.equal(result.SCCACHE_DIR, join(dir, "objects"))
        assert.equal(result.CARGO_TARGET_DIR, command)
        assert.deepEqual(env, { CARGO_TARGET_DIR: command })
    }
    writeFileSync(join(dir, "port"), "-1")
    assert.throws(() => cacheEnvironment(build, {}, () => dir), /Invalid/)
})

test("launcher forwards exact arguments and a nonzero exit from the selected binary", () => {
    const result = spawnSync(process.execPath, ["scripts/agent-cargo.mjs", "--cargo",
        process.execPath, "-e", "console.log(process.argv[1]); process.exitCode = 7", "a & b"],
        { encoding: "utf8", windowsHide: true })
    assert.equal(result.status, 7)
    assert.equal(result.stdout.trim(), "a & b")
})
