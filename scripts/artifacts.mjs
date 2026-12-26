/** Read trusted, completed local artifacts in a persistent Node session. */
import { createHash } from "node:crypto"
import { Buffer } from "node:buffer"
import { closeSync, fstatSync, openSync, readSync, readdirSync } from "node:fs"

export function files(folder, suffix = "") {
    return readdirSync(folder, { withFileTypes: true })
        .filter(entry => entry.isFile() && entry.name.endsWith(suffix))
        .map(entry => entry.name)
        .sort()
}

export function fingerprint(file) {
    const fd = openSync(file, "r")
    try {
        const before = fstatSync(fd)
        if (!before.isFile()) throw new Error("Expected a regular file: " + file)
        const hash = createHash("sha256")
        const buffer = Buffer.alloc(Math.min(256 * 1024, before.size))
        let bytes = 0
        while (bytes < before.size) {
            const count = readSync(fd, buffer, 0, Math.min(buffer.length, before.size - bytes))
            if (!count) throw new Error("Short read: " + file)
            hash.update(buffer.subarray(0, count))
            bytes += count
        }
        const after = fstatSync(fd)
        if (after.size !== bytes || before.mtimeMs !== after.mtimeMs) {
            throw new Error("File changed during read: " + file)
        }
        return { bytes, sha256: hash.digest("hex") }
    } finally {
        closeSync(fd)
    }
}
