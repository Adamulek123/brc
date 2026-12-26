/** Compare recorded row statuses from two local BRC benchmark reports. */
import { readFileSync, statSync } from "node:fs"

function statuses(path, section) {
    const stat = statSync(path)
    if (!stat.isFile() || stat.size > 16 * 1024 * 1024) {
        throw new RangeError("Expected a regular report up to 16 MiB: " + path)
    }
    const rows = JSON.parse(readFileSync(path, "utf8"))?.[section]
    if (!rows || typeof rows !== "object" || Array.isArray(rows)) {
        throw new Error("Missing or invalid " + section + " in " + path)
    }
    const result = new Map()
    for (const [key, row] of Object.entries(rows)) {
        if (typeof row?.status !== "string" || !row.status.trim()) {
            throw new Error("Missing status for " + key + " in " + path)
        }
        result.set(key, row.status)
    }
    return result
}

// null denotes a missing row. A measured refusal always retains its status.
export function statusChanges(before, after, section = "rows") {
    if (section !== "rows" && section !== "standard_retry") {
        throw new Error("Expected rows or standard_retry")
    }
    const a = statuses(before, section)
    const b = statuses(after, section)
    const changes = []
    for (const key of [...new Set([...a.keys(), ...b.keys()])].sort()) {
        if (a.get(key) !== b.get(key)) {
            changes.push({ key, before: a.get(key) ?? null, after: b.get(key) ?? null })
        }
    }
    return changes
}
