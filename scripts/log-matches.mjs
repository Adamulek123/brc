import { open } from "node:fs/promises"
import { Buffer } from "node:buffer"
import { TextDecoder } from "node:util"

// Read only the original extent. An active writer may append while we read.
async function snapshot(path) {
    const file = await open(path, "r")
    try {
        const info = await file.stat()
        if (!info.isFile()) throw new TypeError("Expected a regular file")
        const { size } = info
        if (size > 8 * 1024 * 1024) throw new RangeError("Use a streaming search above 8 MiB")
        const bytes = Buffer.alloc(size)
        let used = 0
        while (used < size) {
            const { bytesRead } = await file.read(bytes, used, size - used, used)
            if (!bytesRead) throw new Error("File shortened during read")
            used += bytesRead
        }
        return new TextDecoder("utf-8", { fatal: true }).decode(bytes)
    } finally {
        await file.close()
    }
}

export async function logMatches(path, pattern, { last = 3, context = 0 } = {}) {
    if (!(pattern instanceof RegExp) || pattern.global || pattern.sticky) {
        throw new TypeError("Use a regular expression without g or y")
    }
    if (!Number.isInteger(last) || last < 1 || last > 100 ||
        !Number.isInteger(context) || context < 0 || context > 20) {
        throw new RangeError("Expected last 1–100 and context 0–20")
    }
    const lines = (await snapshot(path)).split(/\r?\n/)
    if (lines.at(-1) === "") lines.pop()
    let count = 0
    const hits = []
    for (let i = lines.length - 1; i >= 0; i--) {
        if (!pattern.test(lines[i])) continue
        count++
        if (hits.length < last) {
            hits.push({
                line: i + 1,
                text: lines[i],
                before: lines.slice(Math.max(0, i - context), i),
                after: lines.slice(i + 1, i + 1 + context),
            })
        }
    }
    const length = hits.reduce((n, hit) =>
        n + hit.text.length + [...hit.before, ...hit.after].reduce((sum, line) => sum + line.length, 0), 0)
    if (length > 32768) throw new RangeError("Reduce the match count or context")
    return { count, hits: hits.reverse() }
}
