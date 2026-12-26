/** Run one trusted, noninteractive command while the agent does other work. */
import { spawn } from "node:child_process"
import { closeSync, mkdirSync, mkdtempSync, openSync, renameSync, writeFileSync } from "node:fs"
import { homedir, platform } from "node:os"
import { resolve, join } from "node:path"

export function run(file, args = []) {
    if (typeof file !== "string" || !file || !Array.isArray(args) ||
        args.some(arg => typeof arg !== "string")) {
        throw new TypeError("Expected an executable and a string array")
    }
    const root = resolve(".")
    const runs = join(root, "runs")
    mkdirSync(runs, { recursive: true })
    const directory = mkdtempSync(join(runs, "job-"))
    const log = join(directory, "output.log")
    const started = Date.now()
    let result
    const elapsed = () => Date.now() - started
    const start = (command, mode) => new Promise((resolve, reject) => {
        const fd = openSync(log, mode)
        try {
            const child = spawn(command, args, {
                cwd: root, windowsHide: true, stdio: ["ignore", fd, fd],
            })
            child.once("error", reject)
            child.once("close", (code, signal) => resolve({ code, signal }))
        } finally {
            closeSync(fd)
        }
    })
    const done = start(file, "wx")
        .catch(error => {
            if (file !== "cargo" || error.code !== "ENOENT" || error.path !== file) throw error
            const binary = platform() === "win32" ? "cargo.exe" : "cargo"
            return start(join(homedir(), ".cargo", "bin", binary), "a")
        })
        .catch(error => ({ code: null, error: error.message }))
        .then(outcome => {
            const status = outcome.code === 0 ? "passed" : "failed"
            result = { status, log, elapsedMs: elapsed(), ...outcome }
            try {
                const path = join(directory, "result.json")
                writeFileSync(path + ".tmp", JSON.stringify(result) + "\n", { flag: "wx" })
                renameSync(path + ".tmp", path)
            } catch (error) {
                result = { ...result, status: "failed", publicationError: error.message }
            }
            return { ...result }
        })
    const status = () => result ? { ...result } : { status: "running", log, elapsedMs: elapsed() }
    return { directory, log, status, done }
}
