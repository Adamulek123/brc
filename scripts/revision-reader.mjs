/** Read small UTF-8 files from committed revisions during an interactive review. */
import { Buffer } from "node:buffer"
import { spawn } from "node:child_process"
import { TextDecoder } from "node:util"

export function revisionReader(cwd = ".") {
    const git = spawn("git", ["--no-replace-objects", "cat-file", "--batch"], {
        cwd, windowsHide: true, stdio: ["pipe", "pipe", "ignore"],
    })
    let failure
    git.on("error", err => { failure = err })
    git.stdin.on("error", err => { failure = err })
    const stopped = new Promise(resolve => git.once("close", resolve))
    let busy = false
    let closed = false

    function close() {
        if (!closed) {
            closed = true
            git.kill()
        }
        return stopped
    }

    async function read(commit, path) {
        // Git can resolve an abbreviated SHA as a branch or tag of the same name.
        if (typeof commit !== "string" || !/^[0-9a-f]{40}$/i.test(commit) ||
            typeof path !== "string" || !path || /[\0\r\n]/.test(path)) {
            throw new Error("Supply a full 40-character commit SHA and single-line repository path")
        }
        if (closed || busy) throw new Error("Reader closed or busy")
        busy = true
        try {
            if (failure) throw failure
            git.stdin.write(commit + "^{commit}:" + path + "\n")
            // One outstanding request. Git sends a header, exact bytes and one LF.
            const chunks = []
            let length = 0
            let offset = 0
            let size
            for await (const chunk of git.stdout.iterator({ destroyOnReturn: false })) {
                chunks.push(chunk)
                length += chunk.length
                if (size === undefined) {
                    const bytes = Buffer.concat(chunks)
                    const end = bytes.indexOf(10)
                    if (end < 0) continue
                    const header = bytes.toString("utf8", 0, end)
                    const match = /^[0-9a-f]+ blob (\d+)$/.exec(header)
                    if (!match) throw new Error("Expected Git blob: " + header)
                    offset = end + 1
                    size = Number(match[1])
                    if (size > 2 * 1024 * 1024) throw new RangeError("Blob exceeds 2 MiB")
                }
                if (length >= offset + size + 1) {
                    const bytes = Buffer.concat(chunks)
                    if (length !== offset + size + 1 || bytes.at(-1) !== 10) {
                        throw new Error("Invalid Git response")
                    }
                    return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true })
                        .decode(bytes.subarray(offset, offset + size))
                }
            }
            throw failure ?? new Error("Git stopped during read")
        } catch (error) {
            close()
            throw error
        } finally {
            busy = false
        }
    }

    async function lines(commit, path, first, last) {
        if (!Number.isSafeInteger(first) || first < 1 || !Number.isSafeInteger(last) || last < first) {
            throw new RangeError("Expected a positive inclusive line range")
        }
        const text = await read(commit, path)
        const rows = text.split(/\r?\n/)
        if (rows.at(-1) === "") rows.pop()
        return rows.slice(first - 1, last).join("\n")
    }

    return { lines, close }
}
