import { spawn } from "node:child_process"
import { closeSync, mkdirSync, mkdtempSync, openSync, readFileSync, renameSync, writeFileSync } from "node:fs"
import { join } from "node:path"

export function createRun(root, prefix) {
    const runs = join(root, "runs")
    mkdirSync(runs, { recursive: true })
    return mkdtempSync(join(runs, prefix))
}

export function runLogged(cwd, file, args, log, mode = "wx") {
    return new Promise((resolve, reject) => {
        const fd = openSync(log, mode)
        try {
            const child = spawn(file, args, {
                cwd, windowsHide: true, stdio: ["ignore", fd, fd],
            })
            child.once("error", reject)
            child.once("close", (code, signal) => resolve({ code, signal }))
        } finally {
            closeSync(fd)
        }
    })
}

export function writeRecord(path, record, { exclusive = false } = {}) {
    const pending = path + ".tmp"
    writeFileSync(pending, JSON.stringify(record) + "\n", { flag: "wx" })
    if (exclusive) closeSync(openSync(path, "wx"))
    renameSync(pending, path)
}

// Commit a breadcrumb before each spawn, even in REPLs without a process global.
// Never persist the command line or environment.
export function recordStart(directory, log, step) {
    const path = join(directory, "pending.json")
    const record = { log, step, owner: globalThis.process?.pid, startedAt: Date.now() }
    writeRecord(path, record)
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
