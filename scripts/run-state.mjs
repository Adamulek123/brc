import { readFileSync, renameSync, writeFileSync } from "node:fs"
import { join } from "node:path"

// Commit a breadcrumb before each spawn, even in REPLs without a process global.
// Never persist the command line or environment.
export function recordStart(directory, log, step) {
    const path = join(directory, "pending.json")
    const record = { log, step, owner: globalThis.process?.pid, startedAt: Date.now() }
    writeFileSync(path + ".tmp", JSON.stringify(record) + "\n", { flag: "wx" })
    renameSync(path + ".tmp", path)
}

// Probe the owner first. If it published and exited during recovery,
// the final file must take precedence over a stale interruption report.
export function readRun(directory) {
    const pending = readPending(directory)
    try {
        const result = JSON.parse(readFileSync(join(directory, "result.json"), "utf8"))
        if (result?.status === "failed" || (result?.status === "passed" && result.code === 0)) {
            return result
        }
        return { status: "incomplete" }
    } catch (error) {
        return error.code === "ENOENT" ? pending : { status: "incomplete", error: error.message }
    }
}

function readPending(directory) {
    // A surviving child may still hold the build lock. Never signal or restart it.
    try {
        const { log, step, owner, startedAt } = JSON.parse(readFileSync(join(directory, "pending.json"), "utf8"))
        const state = { log, step, owner, startedAt, status: "incomplete" }
        if (Number.isSafeInteger(owner) && owner > 0) {
            try {
                globalThis.process?.kill?.(owner, 0)
            } catch (error) {
                if (error.code === "ESRCH") state.status = "interrupted"
            }
        }
        return state
    } catch (error) {
        return { status: "incomplete", error: error.message }
    }
}
