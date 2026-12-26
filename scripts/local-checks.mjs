/** Run the contributor checks in order from a persistent Node session. */
import { spawn } from "node:child_process"
import { closeSync, existsSync, mkdirSync, mkdtempSync, openSync, renameSync, writeFileSync } from "node:fs"
import { join } from "node:path"
import { fileURLToPath } from "node:url"
import { recordStart } from "./run-state.mjs"
export { readRun } from "./run-state.mjs"

const root = fileURLToPath(new URL("../", import.meta.url))

export function startChecks({ cargo = "cargo", python = "python" } = {}) {
    const runs = join(root, "runs")
    mkdirSync(runs, { recursive: true })
    const directory = mkdtempSync(join(runs, "checks-"))
    // Let Cargo resolve the binary even if the checkout overrides target-dir.
    // The launcher reads the local Git opt-in in a standalone Node process.
    // Keep an explicit Cargo path, including the REPL's Rustup fallback.
    const launcher = join(root, "scripts", "agent-cargo.mjs")
    const release = existsSync(launcher)
        ? [globalThis.process?.execPath ?? "node", launcher, "--cargo", cargo]
        : [cargo]
    const brc = [...release, "run", "--quiet", "--release", "--locked", "--bin", "brc", "--"]
    const gate = ["--scores-only", "--against", "baselines/preview.json", "--json"]
    const checks = [
        ["format", cargo, "fmt", "--check"],
        ["clippy", cargo, "clippy", "--release", "--all-targets", "--locked", "--", "-D", "warnings"],
        ["tests", ...release, "test", "--release", "--locked"],
        ["build", ...release, "build", "--release", "--locked", "--bin", "brc"],
        ["mobile", python, "scripts/test_mobile_suite.py"],
        ["production", python, "scripts/test_production.py"],
        ["focus", ...brc, "--focus", "burst/6", ...gate],
        ["full", ...brc, "--all", "--brief", ...gate],
    ]
    let state
    async function run() {
        for (const [step, file, ...args] of checks) {
            const log = join(directory, step + ".log")
            state = { step, log, status: "running" }
            recordStart(directory, log, step)
            const result = await runStep(file, args, log)
            if (result.code !== 0) return { ...state, ...result, status: "failed" }
        }
        return { ...state, code: 0, status: "passed" }
    }
    const done = run().catch(error => ({ ...state, status: "failed", error: error.message }))
        .then(result => {
            try {
                const path = join(directory, "result.json")
                const pending = path + ".tmp"
                writeFileSync(pending, JSON.stringify(result) + "\n", { flag: "wx" })
                // Reserve the name exclusively. Only publish a complete, closed file.
                closeSync(openSync(path, "wx"))
                renameSync(pending, path)
                state = result
            } catch (error) {
                const message = [result.error, error.message].filter(Boolean).join("\n")
                state = { ...result, status: "failed", error: message }
            }
            return { ...state }
        })
    return { directory, status: () => ({ ...state }), done }
}

function runStep(file, args, log) {
    return new Promise((resolve, reject) => {
        const fd = openSync(log, "wx")
        try {
            const child = spawn(file, args, {
                cwd: root, windowsHide: true, stdio: ["ignore", fd, fd],
            })
            child.once("error", reject)
            child.once("close", (code, signal) => resolve({ code, signal }))
        } finally {
            closeSync(fd)
        }
    })
}
