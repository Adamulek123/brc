/** Search the small, trusted source trees in a BRC checkout. */
import { lstat, readdir, readFile } from "node:fs/promises"
import { join } from "node:path"

const suffixes = new Map([
    ["src", ".rs"], ["scripts", ".py"], ["blender", ".py"], ["docs", ".md"],
])

export async function searchSource(folder, pattern, root = ".") {
    const suffix = suffixes.get(folder)
    if (!suffix || !(pattern instanceof RegExp) || pattern.global || pattern.sticky) {
        throw new TypeError("Expected a source folder and a non-stateful regular expression")
    }

    if ((await lstat(join(root, folder))).isSymbolicLink()) return ""

    const files = []
    async function visit(dir) {
        const entries = await readdir(join(root, dir), { withFileTypes: true })
        const children = []
        for (const entry of entries) {
            if (entry.name.startsWith(".")) continue
            const path = join(dir, entry.name)
            if (entry.isDirectory()) children.push(visit(path))
            if (entry.isFile() && entry.name.endsWith(suffix)) files.push(path)
        }
        await Promise.all(children)
    }
    await visit(folder)
    if (files.length > 256) throw new RangeError("Use rg for large trees")

    let characters = 0
    const results = await Promise.all(files.sort().map(async path => {
        const lines = (await readFile(join(root, path), "utf8")).split(/\r?\n/)
        if (lines.at(-1) === "") lines.pop()
        const hits = []
        for (let i = 0; i < lines.length; i++) {
            if (!pattern.test(lines[i])) continue
            const hit = path + ":" + (i + 1) + ":" + lines[i]
            characters += hit.length + (characters === 0 ? 0 : 1)
            if (characters > 32768) throw new RangeError("Narrow the search or use rg")
            hits.push(hit)
        }
        return hits
    }))
    return results.flat().join("\n")
}
