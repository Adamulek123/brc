# Optimize a model for Roblox mobile

[Install the prebuilt kit](distribution.md) or extract the archive and keep the `blender` folder next to the executable. Compiling supported static GLBs needs no other software. Keep the `review` folder for optional five-view comparisons. For a trusted `.blend` scene, install Blender 4.5 and set `BLENDER` to its executable if needed. The saved frame is evaluated with auto-execution disabled.

Use `~/.brc/bin/brc` on Linux or `& "$HOME\.brc\bin\brc.cmd"` in PowerShell if the launcher is outside PATH. For manual extraction use the executable inside the extracted folder. Run from the asset project so BRC reads its `brc.json`.

```sh
brc --capabilities --json
brc optimize prop.glb --target roblox-mobile --json
```

For a quick draft, add `--fast` to `optimize`. This skips visual scoring, adaptive allocation and normal transfer. Resource limits still apply. Run the default mode before approving the asset.

The target uses the current directory's `brc.json` standard profile. Without that file, it uses example limits of 6,000 triangles, 1,310,720 decoded texture bytes, 3,200,000 packet bytes and 24 mesh parts. It creates no project file. Check `result.policy.source` and `result.limits`. An invalid file or missing standard profile stops the build.

If the game specifies a different budget, use `--profile NAME` instead of `--target roblox-mobile` for a named [project profile](project.md), or replace the example numbers below with the game's exact limits. Add `--plan` to either command for a read-only preflight.

```sh
brc fit prop.glb --adaptive --coverage-control --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --plan --json
brc fit prop.glb --adaptive --coverage-control --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --brief --json
```

- Exit 0 means the plan is valid or the build passed. Only deliver result.selected.module after a build. The path is relative to the working directory. Check warnings and actual costs.
- Exit 1 means no candidate passed. Check `result.candidates` for violations and visual misses. Report the lowest measured cost for the blocking resource and the cap. A null score means that comparison never ran. Keep the requested limits and scoring mode.
- Exit 2 means invalid input or execution failure. Read error and correct the request.
- The first lit CPU preview checks reduction against a 512px atlas control. Use `--reference` with a matching opaque 256px first lit PNG for an external comparison. Only `fit --budget-only` skips scoring. Null always means unmeasured.
- Run `brc verify "PATH" --json` with the selected module path. Test it in a disposable Studio place and on the target device. Texture and packet costs exclude temporary import memory, Studio overhead and device memory.

Choose the comparison before building. The example uses geometric coverage to keep dark surfaces in the silhouette. Report the separate brightness verdict if it disagrees. Preserve any specified method or external reference. The control image shows the source approximation. It cannot show detail lost in the module.

**Inspect the compiled result.** For a self-contained static GLB, use Python 3.11+ and a separately installed Blender 4.5 on PATH or in `BLENDER`. Substitute the actual kit folder and verified module path. Use a fresh output directory.

```sh
python -B BRC/review/compare_glb.py prop.glb runs/fit-example/Scene.rbxmx review-01
```

Inspect the five source, module and difference strips in `review-01`, especially lettering, seams and glass. Report visible defects even when scores pass. See [fit decisions](fit-glb.md), [comparison scope](verify-asset.md) and [runtime setup](runtime.md).

## Agents

See the [documentation index](README.md) and [agent workflow](agents.md). Keep the executable on PATH. Start with `brc doctor --json` and `brc inspect prop.glb --json`. See [automation](automation.md) for repairs and verification, or [scene packs](pack.md) for shared resources. Use MCP `tools/list` for the complete schema. The optional `brc_fit_blend` tool can launch Blender and resolve linked data outside the root. Only open trusted scenes.

Keep brc --worker running and send one line at a time. Use trusted local files. The worker preserves no source cache across requests.

```json
{"brief":true,"fit":{"input":"prop.glb","triangles":3000,"texture_bytes":524288,"packet_bytes":1600000,"parts":12}}
```

An MCP client can also launch `brc mcp --root /absolute/workspace` and call `brc_fit` with the inner object and relative GLB paths. Fits write under `runs`. The server never contacts Roblox and can coexist with a separate Studio connection. Use a trusted root because the server runs with your filesystem permissions.

## Preview on Windows

If PowerShell scripts are allowed, stay in the asset project and replace the example module path with `result.selected.module`. For an installed kit, run `brc-studio.ps1 path/to/Scene.rbxmx -Open`. For a portable kit, use the full path to the helper instead.

```powershell
& "C:\Tools\brc-portable\brc-studio.ps1" ".\runs\example\Scene.rbxmx" -Open
```

Press **F5** in Studio. Omit `-Open` to create the place without launching Studio. If scripts are restricted, [import the module directly](runtime.md#use-the-module-in-a-game).
