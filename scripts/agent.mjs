/** Checkout tools for one persistent Node REPL at the repository root. */
import { existsSync, readFileSync, statSync } from "node:fs"
import { spawnSync } from "node:child_process"
import { homedir, platform } from "node:os"
import { resolve } from "node:path"
import { files, fingerprint } from "./artifacts.mjs"
import { statusChanges } from "./report-status.mjs"

function lines(file, first, last) {
    if (!Number.isSafeInteger(first) || first < 1 || !Number.isSafeInteger(last) || last < first) {
        throw new RangeError("Expected a positive inclusive line range")
    }
    const info = statSync(file)
    if (!info.isFile() || info.size > 2 * 1024 * 1024) throw new RangeError("Expected a small source file")
    const rows = readFileSync(file, "utf8").split(/\r?\n/)
    if (rows.at(-1) === "") rows.pop()
    return rows.slice(first - 1, last).join("\n")
}

// Only load known helpers. An error inside an installed module must surface.
async function optional(name) {
    const url = new URL(name + ".mjs", import.meta.url)
    return existsSync(url) ? import(url.href) : {}
}

const tools = { lines, files, fingerprint, statusChanges }
for (const name of ["inspect", "search-source", "log-matches", "agent-jobs"]) {
    Object.assign(tools, await optional(name))
}

let worker, reader
const { startWorker } = await optional("worker")
if (startWorker) {
    tools.request = job => {
        worker ??= startWorker(resolve("target/release", platform() === "win32" ? "brc.exe" : "brc"))
        return worker.request(job)
    }
}
const { revisionReader } = await optional("revision-reader")
if (revisionReader) {
    tools.at = (...args) => {
        reader ??= revisionReader()
        return reader.lines(...args)
    }
}

async function close() {
    const active = [worker, reader].filter(Boolean)
    worker = reader = undefined
    // Let both children finish shutting down even if one close throws immediately.
    const results = await Promise.allSettled(active.map(async handle => handle.close()))
    const failure = results.find(result => result.status === "rejected")
    if (failure) throw failure.reason
}

const { startChecks } = await optional("local-checks")
if (startChecks) {
    tools.checks = async options => {
        await close()
        // The standalone launcher sees CARGO_HOME even in REPLs without process.
        if (!options?.cargo && !existsSync(new URL("./agent-cargo.mjs", import.meta.url)) &&
            spawnSync("cargo", ["-V"], { windowsHide: true }).error?.code === "ENOENT") {
            const home = globalThis.process?.env?.CARGO_HOME || resolve(homedir(), ".cargo")
            const cargo = resolve(home, "bin", platform() === "win32" ? "cargo.exe" : "cargo")
            if (existsSync(cargo)) return startChecks({ ...options, cargo })
        }
        return startChecks(options)
    }
}

export default Object.freeze({ ...tools, close })
