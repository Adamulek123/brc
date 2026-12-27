/** One local BRC JSON Lines worker for a trusted interactive session. */
import childProcess from "node:child_process"

function validReply(reply) {
    const { exit, result, error } = reply ?? {}
    if (error !== undefined) {
        return exit === 2 && typeof error === "string" && error.length > 0 && result === undefined
    }
    if (!result || typeof result !== "object" || Array.isArray(result)) return false
    // A directory input error keeps the other assets in the project report.
    if (result.project === true) {
        const { assets, project_exit, status } = result
        if (result.fits !== undefined || project_exit !== exit || !Array.isArray(assets) || !assets.length) return false
        if (exit === 2) {
            return status === "blocked" && assets.some(row =>
                row?.status === "failed" && typeof row.error === "string" && row.error.length > 0)
        }
    }
    if (result.fits === undefined) return exit === 0 || exit === 1
    // A fit array reports the worst row exit, including per-file errors.
    const rows = result.fits
    return Array.isArray(rows) && rows.length > 0 && rows.every(validReply)
        && exit === Math.max(...rows.map(row => row.exit))
}

export function startWorker(executable, cwd = ".") {
    const child = childProcess.spawn(executable, ["--worker"], {
        cwd, windowsHide: true, stdio: ["pipe", "pipe", "inherit"],
    })
    let failure
    let pending
    let closed = false

    function fail(error) {
        if (failure) return
        failure = error
        pending?.reject(error)
        pending = undefined
        child.kill()
    }

    child.on("error", fail)
    child.stdin.on("error", fail)
    child.stdout.on("error", fail)
    child.stdout.on("data", chunk => {
        if (!pending) return fail(new Error("Unexpected BRC reply"))
        // Only a newline completes a reply. EOF can cut off even valid JSON.
        pending.chunks.push(chunk)
        const newline = chunk.indexOf("\n")
        if (newline === -1) return
        if (newline !== chunk.length - 1) return fail(new Error("Extra data after BRC reply"))
        try {
            const bytes = Buffer.concat(pending.chunks)
            const reply = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes))
            if (!validReply(reply)) throw new Error("Invalid BRC reply")
            pending.resolve(reply)
            pending = undefined
        } catch (error) {
            fail(error)
        }
    })
    child.stdout.once("close", () => {
        if (pending) fail(new Error("Worker stopped before replying"))
        else if (!closed) fail(new Error("Worker stopped unexpectedly"))
    })
    const done = new Promise(resolve => child.once("close", resolve))

    async function request(job) {
        const line = JSON.stringify(job)
        if (!line) throw new TypeError("Expected a JSON request")
        if (failure) throw failure
        if (pending || closed) throw new Error("Worker busy or closed")
        const response = new Promise((resolve, reject) => {
            pending = { resolve, reject, chunks: [] }
        })
        try {
            child.stdin.write(line + "\n")
        } catch (error) {
            fail(error)
        }
        return response
    }

    async function close() {
        if (!closed) {
            closed = true
            if (!failure) child.stdin.end()
        }
        const code = await done
        if (failure) throw failure
        if (code !== 0) throw new Error("Worker stopped with exit " + code)
    }

    return { request, close }
}
