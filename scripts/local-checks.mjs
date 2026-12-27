/** Run the contributor checks in order from a persistent Node session. */
import { existsSync, readFileSync } from "node:fs"
import { join } from "node:path"
import { fileURLToPath } from "node:url"
import { createRun, recordStart, runLogged, writeRecord } from "./run-state.mjs"
export { readRun } from "./run-state.mjs"

const root = fileURLToPath(new URL("../", import.meta.url))

function builtBinary(log) {
    // Cargo writes JSON to stdout and human-readable diagnostics to stderr.
    for (const line of readFileSync(log, "utf8").split(/\r?\n/)) {
        if (!line.startsWith("{")) continue
        let message
        try { message = JSON.parse(line) } catch { continue }
        if (message.reason === "compiler-artifact" && message.target.name === "brc" &&
            message.target.kind.includes("bin") && message.executable) return message.executable
    }
    throw new Error("Cargo did not report the built brc executable")
}

export function startChecks({ cargo = "cargo", python = "python" } = {}) {
    const directory = createRun(root, "checks-")
    // Let Cargo resolve the binary even if the checkout overrides target-dir.
    // The launcher reads the local Git opt-in in a standalone Node process.
    // For default Cargo, use its Rustup fallback for fmt and clippy too.
    const launcher = join(root, "scripts", "agent-cargo.mjs")
    const release = existsSync(launcher)
        ? [globalThis.process?.execPath ?? "node", launcher, "--cargo", cargo]
        : [cargo]
    const tools = cargo === "cargo" ? release : [cargo]
    const brc = [...release, "run", "--quiet", "--release", "--locked", "--bin", "brc", "--"]
    const gate = ["--scores-only", "--against", "baselines/preview.json", "--json"]
    const checks = [
        ["format", ...tools, "fmt", "--check"],
        ["clippy", ...tools, "clippy", "--release", "--all-targets", "--locked", "--", "-D", "warnings"],
        ["tests", ...release, "test", "--release", "--locked"],
        ["build", ...release, "build", "--release", "--locked", "--bin", "brc", "--message-format=json-render-diagnostics"],
        ["project", python, "scripts/test_project.py"],
        ["mobile", python, "scripts/test_mobile_suite.py"],
        ["production", python, "scripts/test_production.py"],
        ["fleet-first-use", python, "evals/fleet/test_first_use.py"],
        ["fleet-production", python, "evals/fleet/test_production.py"],
        ["focus", ...brc, "--focus", "burst/6", ...gate],
        ["full", ...brc, "--all", "--brief", ...gate],
    ]
    let state
    async function run() {
        for (const [step, file, ...args] of checks) {
            const log = join(directory, step + ".log")
            state = { step, log, status: "running" }
            recordStart(directory, log, step)
            if (step === "project") args.push(builtBinary(join(directory, "build.log")))
            const result = await runLogged(root, file, args, log)
            if (result.code !== 0) return { ...state, ...result, status: "failed" }
        }
        return { ...state, code: 0, status: "passed" }
    }
    const done = run().catch(error => ({ ...state, status: "failed", error: error.message }))
        .then(result => {
            try {
                writeRecord(join(directory, "result.json"), result, { exclusive: true })
                state = result
            } catch (error) {
                const message = [result.error, error.message].filter(Boolean).join("\n")
                state = { ...result, status: "failed", error: message }
            }
            return { ...state }
        })
    return { directory, status: () => ({ ...state }), done }
}
