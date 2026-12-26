/** Cargo subprocess with an optional repository-local Rust compiler cache. */
import { spawnSync } from "node:child_process"
import { readFileSync, statSync } from "node:fs"
import { isAbsolute, join } from "node:path"

export function cacheEnvironment(args, env, lookup = configuredCache, spawn = spawnSync) {
    // Limit automatic wrapping to release builds. Never replace a caller's
    // wrapper or redirect an already configured cache.
    const flags = args.includes("--") ? args.slice(0, args.indexOf("--")) : args
    if (!flags.includes("--release") || !["build", "test", "run"].includes(args[0]) ||
        flags.some(arg => arg === "--config" || arg.startsWith("--config=")) ||
        env.CARGO_INCREMENTAL === "1" || env.CARGO_BUILD_INCREMENTAL === "true" ||
        env.CARGO_PROFILE_RELEASE_INCREMENTAL === "true" ||
        Object.keys(env).some(k => /^(?:SCCACHE_|RUSTC_(?:WORKSPACE_)?WRAPPER$|CARGO_BUILD_RUSTC_(?:WORKSPACE_)?WRAPPER$)/i.test(k))) {
        return env
    }
    const dir = lookup()
    if (!dir || !isAbsolute(dir)) return env
    try {
        const executable = join(dir, process.platform === "win32" ? "sccache.exe" : "sccache")
        const config = join(dir, "config.toml")
        const port = setting(join(dir, "port")).trim()
        if (!/^\d{4,5}$/.test(port) || Number(port) < 1024 || Number(port) > 65535) return env
        // This launcher supports only the documented empty local configuration.
        if (!statSync(executable).isFile() || setting(config).replace(/#.*$/gm, "").trim()) return env
        const cache = {
            ...env,
            SCCACHE_CONF: config,
            SCCACHE_DIR: join(dir, "objects"),
            SCCACHE_SERVER_PORT: port,
            SCCACHE_CACHE_SIZE: "2G",
            SCCACHE_IDLE_TIMEOUT: "180",
        }
        const objects = statSync(cache.SCCACHE_DIR, { throwIfNoEntry: false })
        if (objects && !objects.isDirectory()) return env
        if (serverReady(executable, cache, spawn)) {
            return { ...cache, RUSTC_WRAPPER: executable, SCCACHE_IGNORE_SERVER_IO_ERROR: "1" }
        }
    } catch {
        // Missing or unreadable files, invalid executables and malformed replies
        // only disable this optional cache. Never retry a Cargo invocation.
    }
    return env
}

function setting(path) {
    const file = statSync(path)
    if (!file.isFile() || file.size > 4096) throw new Error("Invalid cache setting")
    return readFileSync(path, "utf8")
}

function serverReady(executable, env, spawn) {
    const options = { env, windowsHide: true, encoding: "utf8", killSignal: "SIGKILL", timeout: 750 }
    const stats = () => {
        const result = spawn(executable, ["--show-stats", "--stats-format", "json"], options)
        // A refused Windows connection may outlast the probe. sccache 0.23
        // can also exit successfully with synthetic stats and a null mode.
        if (result.error?.code === "ETIMEDOUT") return null
        if (result.error || result.status !== 0) return false
        const info = JSON.parse(result.stdout)
        if (info.effective_cache_mode === null) return null
        return info.effective_cache_mode === "ReadWrite" &&
            info.cache_location === "Local disk: " + JSON.stringify(env.SCCACHE_DIR)
    }
    const ready = stats()
    if (ready !== null) return ready
    // Another worktree may win the bind. Verify the listener in either case.
    spawn(executable, ["--start-server"], { ...options, timeout: 1500 })
    return stats()
}

function configuredCache() {
    // Only the operator's shared local Git config can opt this repository in.
    const git = spawnSync("git", ["config", "--local", "--get", "brc.sccache"], {
        encoding: "utf8", windowsHide: true, timeout: 1500, killSignal: "SIGKILL",
    })
    return git.status === 0 ? git.stdout.trimEnd() : undefined
}
