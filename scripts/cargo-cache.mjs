/** Cargo subprocess with an optional repository-local Rust compiler cache. */
import { spawnSync } from "node:child_process"
import { existsSync, readFileSync } from "node:fs"
import { isAbsolute, join } from "node:path"

export function cacheEnvironment(args, env, lookup = configuredCache) {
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
    const executable = join(dir, process.platform === "win32" ? "sccache.exe" : "sccache")
    const portFile = join(dir, "port")
    if (!existsSync(executable) || !existsSync(portFile) || !existsSync(join(dir, "config.toml"))) return env
    const port = readFileSync(portFile, "utf8").trim()
    if (!/^\d+$/.test(port) || Number(port) < 1024 || Number(port) > 65535) {
        throw new Error("Invalid local sccache port")
    }
    return {
        ...env,
        RUSTC_WRAPPER: executable,
        SCCACHE_CONF: join(dir, "config.toml"),
        SCCACHE_DIR: join(dir, "objects"),
        SCCACHE_SERVER_PORT: port,
        SCCACHE_CACHE_SIZE: "2G",
        SCCACHE_IDLE_TIMEOUT: "180",
    }
}

function configuredCache() {
    // Only the operator's shared local Git config can opt this repository in.
    const git = spawnSync("git", ["config", "--local", "--get", "brc.sccache"], {
        encoding: "utf8", windowsHide: true,
    })
    return git.status === 0 ? git.stdout.trimEnd() : undefined
}
