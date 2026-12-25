/** One local BRC JSON Lines worker for a trusted interactive session. */
import { spawn } from "node:child_process"
import { createInterface } from "node:readline"

export function startWorker(executable, cwd = ".") {
    const child = spawn(executable, ["--worker"], {
        cwd, windowsHide: true, stdio: ["pipe", "pipe", "inherit"],
    })
    let failure
    let busy = false
    let closed = false
    const done = new Promise(resolve => {
        child.on("error", err => { failure = err })
        child.stdin.on("error", err => { failure = err })
        child.once("close", resolve)
    })
    const replies = createInterface({ input: child.stdout, crlfDelay: Infinity })[Symbol.asyncIterator]()

    async function request(job) {
        const line = JSON.stringify(job)
        if (!line) throw new TypeError("Expected a JSON request")
        if (failure) throw failure
        if (busy || closed) throw new Error("Worker busy or closed")
        busy = true
        try {
            child.stdin.write(line + "\n")
            const response = await replies.next()
            if (response.done) throw failure ?? new Error("Worker stopped before replying")
            const reply = JSON.parse(response.value)
            if (![0, 1, 2].includes(reply?.exit)) throw new Error("Invalid BRC reply")
            return reply
        } catch (error) {
            closed = true
            child.kill()
            throw error
        } finally {
            busy = false
        }
    }

    async function close() {
        if (!closed) {
            closed = true
            child.stdin.end()
        }
        const code = await done
        if (failure) throw failure
        if (code !== 0) throw new Error("Worker stopped with exit " + code)
    }

    return { request, close }
}
