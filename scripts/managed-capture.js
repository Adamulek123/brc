// Evaluate with functions.exec. The caller supplies the reviewed studio-capture.js expression.
(async function managed({capture, studio_id, root="", run, session, profile, reuse="", only=""}) {
    if (!/^[0-9a-f]{32}$/.test(session) || !/^[a-zA-Z0-9_./-]*$/.test(root)
        || root.includes("..") || root.startsWith("/")) throw Error("unsafe session or path")
    async function shell(cmd) {
        let r = await tools.exec_command({cmd:"$ErrorActionPreference='Stop'; Set-Location -LiteralPath '"+
            (root || ".")+"'; "+cmd, yield_time_ms:30000, max_output_tokens:100000})
        let output = r.output
        while (r.session_id) {
            r = await tools.write_stdin({session_id:r.session_id, chars:""})
            output += r.output
        }
        if (r.exit_code!==0) throw Error(output)
        return output.trim()
    }
    const control = action => shell("& ./scripts/studio-session.ps1 "+action+" -RunId "+session)
    let owned = false
    let failure
    try {
        if (![run,profile,reuse||"none",only||"all"].every(v=>typeof v==="string" && /^[a-zA-Z0-9_][a-zA-Z0-9_-]*$/.test(v)))
            throw Error("provide simple run and rendering profile names")
        const renew = () => control("Renew")
        const state = JSON.parse(await shell("$s = & ./scripts/studio-session.ps1 Status -RunId "+session+
            "; if ($s.Source -ne (Resolve-Path 'runs/"+run+"/Benchmark.rbxlx').Path -or !$s.ProcessIds.Count -or $s.BuildHash -ne (Get-FileHash $s.Source).Hash) { throw 'run mismatch' }; $s | ConvertTo-Json"))
        if (state.RunId !== session || state.Owner !== "compiler") throw Error("unowned Studio session")
        owned = true
        await renew()
        if (!/^[0-9.]+$/.test(state.StudioVersion)) throw Error("unknown Studio version")
        const cache = action => shell("python scripts/capture_cache.py "+action+" "+run+" "+state.StudioVersion+" "+profile+
            (reuse ? " --reuse "+reuse : "")+(only ? " --only "+only : ""))
        const hits = JSON.parse(await cache("plan"))
        const captured = await capture({studio_id, root, run, only, session, hits, renew})
        await cache("finish")
        return {captured,reused:hits.length}
    } catch (error) {
        failure = error
        throw error
    } finally {
        if (owned) {
            try { await control("Stop") }
            catch (error) {
                if (failure) throw new AggregateError([failure, error], "Capture and cleanup failed")
                throw error
            }
        }
    }
})
