import assert from "node:assert/strict"
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { spawnSync } from "node:child_process"
import { join, resolve } from "node:path"
import { test } from "node:test"
import { cacheEnvironment } from "../scripts/cargo-cache.mjs"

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

function isolatedGit(dir) {
    const env = { ...process.env }
    for (const key of Object.keys(env)) {
        if (/^(GIT_|CARGO_|SCCACHE_|RUSTC_)/i.test(key)) delete env[key]
    }
    env.GIT_DIR = join(dir, ".git")
    const git = spawnSync("git", ["init", "--quiet", dir], { env, windowsHide: true })
    if (git.error?.code === "ENOENT") return
    assert.equal(git.status, 0)
    return env
}

test("check.ps1 still runs Cargo when Git has no cache key and native failures throw", t => {
    mkdirSync("runs", { recursive: true })
    const dir = mkdtempSync(resolve("runs", "no cache-"))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
    const env = isolatedGit(dir)
    if (!env) return t.skip("Git unavailable")
    const result = spawnSync("pwsh", ["-NoProfile", "-Command", `
        $PSNativeCommandUseErrorActionPreference = $true
        function cargo { $global:LASTEXITCODE = 0; Write-Output "cargo $($args[0])" }
        & ./scripts/check.ps1 -Only burst -Quality
    `], { encoding: "utf8", windowsHide: true, env })
    if (result.error?.code === "ENOENT") return t.skip("PowerShell unavailable")
    assert.equal(result.status, 0, result.stderr)
    assert.equal(result.stdout.trim(), "cargo run")
})

function installation(t) {
    mkdirSync("runs", { recursive: true })
    const dir = mkdtempSync(resolve("runs", "cache test-"))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
    const executable = join(dir, process.platform === "win32" ? "sccache.exe" : "sccache")
    writeFileSync(executable, "")
    writeFileSync(join(dir, "port"), "48567\n")
    writeFileSync(join(dir, "config.toml"), "")
    const healthy = { status: 0, stdout: JSON.stringify({
        cache_location: "Local disk: " + JSON.stringify(join(dir, "objects")),
        effective_cache_mode: "ReadWrite",
    }) }
    return { dir, executable, healthy }
}

test("builds share a healthy cache without sharing target directories", t => {
    const { dir, executable, healthy } = installation(t)
    for (const command of ["build", "test", "run"]) {
        const env = { CARGO_TARGET_DIR: command, CARGO_PROFILE_RELEASE_INCREMENTAL: "false" }
        const calls = []
        const result = cacheEnvironment([command, "--release"], env, () => dir, (file, args) => {
            calls.push([file, ...args])
            return healthy
        })
        assert.deepEqual(calls, [[executable, "--show-stats", "--stats-format", "json"]])
        assert.equal(result.RUSTC_WRAPPER, executable)
        assert.equal(result.SCCACHE_IGNORE_SERVER_IO_ERROR, "1")
        assert.equal(result.SCCACHE_SERVER_PORT, "48567")
        assert.equal(result.SCCACHE_DIR, join(dir, "objects"))
        assert.equal(result.CARGO_TARGET_DIR, command)
        assert.deepEqual(env, { CARGO_TARGET_DIR: command, CARGO_PROFILE_RELEASE_INCREMENTAL: "false" })
    }
})

test("missing and corrupt settings bypass the cache before starting a process", t => {
    const { dir, executable, healthy } = installation(t)
    const env = {}
    let probes = 0
    const check = () => assert.equal(cacheEnvironment(build, env, () => dir, () => {
        probes++
        return healthy
    }), env)
    const port = join(dir, "port")
    for (const value of ["", "-1", "1023", "65536", "1234x", "1".repeat(8192)]) {
        writeFileSync(port, value)
        check()
    }
    writeFileSync(port, "48567")
    const config = join(dir, "config.toml")
    writeFileSync(config, "broken = [")
    check()
    rmSync(config)
    check()
    mkdirSync(config)
    check()
    rmSync(config, { recursive: true })
    writeFileSync(config, "# empty")
    writeFileSync(join(dir, "objects"), "not a directory")
    check()
    rmSync(join(dir, "objects"))
    rmSync(executable)
    check()
    assert.equal(probes, 0)
})

test("cold starts and simultaneous starts require a live matching server", t => {
    const { dir, healthy } = installation(t)
    const env = {}
    const cold = { status: 0, stdout: '{"effective_cache_mode":null}' }
    const timeout = { status: null, error: { code: "ETIMEDOUT" } }
    const failed = { status: 2 }
    for (const [responses, enabled] of [
        [[cold, { status: 0 }, healthy], true],
        [[timeout, failed, healthy], true],
        [[cold, failed, cold], false],
        [[timeout, timeout, timeout], false],
        [[failed], false],
        [[{ status: 0, stdout: "invalid" }], false],
        [[{ status: 0, stdout: '{"effective_cache_mode":"ReadWrite","cache_location":"other"}' }], false],
    ]) {
        const calls = []
        const result = cacheEnvironment(build, env, () => dir, (file, args, options) => {
            calls.push([args[0], options.timeout])
            return responses[calls.length - 1]
        })
        assert.equal(result !== env, enabled)
        assert.deepEqual(calls.map(call => call[0]), ["--show-stats", "--start-server", "--show-stats"].slice(0, responses.length))
        assert.ok(calls.reduce((sum, [, ms]) => sum + ms, 0) <= 3000)
    }
})

test("a broken executable falls back once and preserves run and test failures", t => {
    const { dir } = installation(t)
    const env = isolatedGit(dir)
    if (!env) return t.skip("Git unavailable")
    const config = ["config", "--file", join(env.GIT_DIR, "config"), "brc.sccache", dir]
    assert.equal(spawnSync("git", config, { env, windowsHide: true }).status, 0)
    for (const [command, code] of [["run", 7], ["test", 101]]) {
        // Node stands in for Cargo, with the subcommand as its entry point.
        writeFileSync(join(dir, command), `
            console.log(process.env.RUSTC_WRAPPER ?? "plain")
            process.exitCode = ${code}
        `)
        const result = spawnSync(process.execPath, [resolve("scripts/agent-cargo.mjs"), "--cargo",
            process.execPath, command, "--release"], { cwd: dir, env, encoding: "utf8", windowsHide: true })
        assert.equal(result.status, code, result.stderr)
        assert.equal(result.stdout.trim(), "plain")
    }
})

test("launcher forwards exact arguments and a nonzero exit from the selected binary", () => {
    const result = spawnSync(process.execPath, ["scripts/agent-cargo.mjs", "--cargo",
        process.execPath, "-e", "console.log(process.argv[1]); process.exitCode = 7", "a & b"],
        { encoding: "utf8", windowsHide: true })
    assert.equal(result.status, 7)
    assert.equal(result.stdout.trim(), "a & b")
})
