/** Small, fresh reads for an interactive Node session. */
import { closeSync, fstatSync, openSync, readSync } from "node:fs"
import { Buffer } from "node:buffer"

// Limit allocations even if the file grows between stat and read.
function read(file, limit, fromEnd) {
    const fd = openSync(file, "r")
    try {
        const { size } = fstatSync(fd)
        if (!fromEnd && size > limit) throw new RangeError("Use a streaming search for " + file)
        const start = Math.max(0, size - limit)
        const bytes = Buffer.alloc(size - start)
        let used = 0
        while (used < bytes.length) {
            const n = readSync(fd, bytes, used, bytes.length - used, start + used)
            if (!n) throw new Error("File changed during read: " + file)
            used += n
        }
        if (!start) return bytes.toString("utf8")
        // Skip continuation bytes if the tail starts inside a UTF-8 character.
        let offset = 0
        while (offset < used && (bytes[offset] & 0xc0) === 0x80) offset++
        return "[earlier bytes omitted] " + bytes.toString("utf8", offset)
    } finally {
        closeSync(fd)
    }
}

export function tail(file, count = 10) {
    if (!Number.isSafeInteger(count) || count < 1) throw new RangeError("Expected a positive line count")
    const text = read(file, 64 * 1024, true)
    if (!text.length) return ""
    const lines = text.replace(/\r?\n$/, "").split(/\r?\n/)
    return lines.slice(-count).join("\n")
}

export function findText(needle, ...files) {
    if (!needle || typeof needle !== "string" || !files.length) throw new Error("Supply literal text and file paths")
    const limit = 32768
    const hits = []
    let chars = 0
    for (const file of files) {
        const lines = read(file, 2 * 1024 * 1024, false).split(/\r?\n/)
        for (const [index, line] of lines.entries()) {
            if (!line.includes(needle)) continue
            const hit = file + ":" + (index + 1) + ":" + line
            const next = chars + (hits.length ? 1 : 0) + hit.length
            if (hits.length >= 100 || next > limit) {
                const marker = "[more matches omitted]"
                let marked = chars + 1 + marker.length
                while (marked > limit) marked -= hits.pop().length + 1
                return [...hits, marker].join("\n")
            }
            hits.push(hit)
            chars = next
        }
    }
    return hits.join("\n")
}
