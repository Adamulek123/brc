/** Run one trusted, noninteractive command while the agent does other work. */
import { createRun, recordStart, runLogged, writeRecord } from "./run-state.mjs"
export { readRun } from "./run-state.mjs"
import { existsSync } from "node:fs"
import { homedir, platform } from "node:os"
import { resolve, join } from "node:path"
import { fileURLToPath } from "node:url"

export function run(file, args = []) {
    if (typeof file !== "string" || !file || !Array.isArray(args) ||
        args.some(arg => typeof arg !== "string")) {
        throw new TypeError("Expected an executable and a string array")
    }
    // An asynchronous Cargo retry must use the arguments supplied at launch.
    args = [...args]
    // The launcher reads local Git config and process.env outside the REPL.
    const launcher = new URL("./agent-cargo.mjs", import.meta.url)
    const flags = args.includes("--") ? args.slice(0, args.indexOf("--")) : args
    if (file === "cargo" && ["run", "build", "test"].includes(args[0]) &&
        flags.includes("--release") && existsSync(launcher)) {
        file = globalThis.process?.execPath ?? "node"
        args = [fileURLToPath(launcher), ...args]
    }
    const root = resolve(".")
    const directory = createRun(root, "job-")
    const log = join(directory, "output.log")
    const started = Date.now()
    recordStart(directory, log)
    let result
    const elapsed = () => Date.now() - started
    const done = runLogged(root, file, args, log)
        .catch(error => {
            if (file !== "cargo" || error.code !== "ENOENT" || error.path !== file) throw error
            if (!globalThis.process?.env && existsSync(launcher)) {
                return runLogged(root, "node", [fileURLToPath(launcher), "--cargo", file, ...args], log, "a")
            }
            const home = globalThis.process?.env?.CARGO_HOME || join(homedir(), ".cargo")
            const binary = platform() === "win32" ? "cargo.exe" : "cargo"
            return runLogged(root, resolve(home, "bin", binary), args, log, "a")
        })
        .catch(error => ({ code: null, error: error.message }))
        .then(outcome => {
            const status = outcome.code === 0 ? "passed" : "failed"
            result = { status, log, elapsedMs: elapsed(), ...outcome }
            try {
                writeRecord(join(directory, "result.json"), result)
            } catch (error) {
                result = { ...result, status: "failed", publicationError: error.message }
            }
            return { ...result }
        })
    const status = () => result ? { ...result } : { status: "running", log, elapsedMs: elapsed() }
    return { directory, log, status, done }
}
