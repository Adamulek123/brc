import { mkdirSync, mkdtempSync, rmSync } from "node:fs"
import { join } from "node:path"
import { fileURLToPath } from "node:url"

const runs = fileURLToPath(new URL("../runs/", import.meta.url))

export function scratch(t, prefix) {
    mkdirSync(runs, { recursive: true })
    const dir = mkdtempSync(join(runs, prefix))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
    return dir
}
