/** Run as an entry point so a symlink or path casing never skips Cargo. */
import { spawnSync } from "node:child_process"
import { homedir } from "node:os"
import { join } from "node:path"
import { cacheEnvironment } from "./cargo-cache.mjs"

const args = process.argv.slice(2)
const cargo = args[0] === "--cargo" ? args.splice(0, 2)[1] : "cargo"
const env = cacheEnvironment(args, process.env)
const options = { env, windowsHide: true, stdio: "inherit" }
let result = spawnSync(cargo, args, options)
if (cargo === "cargo" && result.error?.code === "ENOENT") {
    const name = process.platform === "win32" ? "cargo.exe" : "cargo"
    result = spawnSync(join(env.CARGO_HOME || join(homedir(), ".cargo"), "bin", name), args, options)
}
if (result.error) console.error(result.error.message)
if (result.signal) console.error("Cargo terminated by " + result.signal)
process.exitCode = result.status ?? 1
