# Optimize a model for Roblox mobile

Use the extracted brc executable in a writable workspace. Keep its blender folder beside it. There is no setup step for supported static GLBs. For a trusted .blend scene, install Blender 4.5 and set BLENDER to the executable if needed. The saved frame is evaluated with auto-execution disabled.

For side-by-side upgrades, run `python update/kit.py --archive PATH --sha256 DIGEST` from the kit with Python 3.11+ and a trusted digest. Use `--list` and `--use DIGEST` to switch back. Add the reported launcher directory to PATH once. See [installation](distribution.md).

Use `./brc` on Linux and macOS or `.\brc.exe` in PowerShell unless already on PATH. Run in the directory containing the asset project's policy, if any.

```sh
brc --capabilities --json
brc optimize prop.glb --target roblox-mobile --json
```

For a quick draft, add `--fast` to `optimize`. This skips visual scoring, adaptive allocation and normal transfer. Resource limits still apply. Run the default mode before approving the asset.

The target uses the current directory's `brc.json` standard profile. Without that file, it uses example limits of 6,000 triangles, 1,310,720 decoded texture bytes, 3,200,000 packet bytes and 24 mesh parts. It creates no project file. Check `result.policy.source` and `result.limits`. An invalid file or missing standard profile stops the build.

If the game specifies a different budget, use `--profile NAME` instead of `--target roblox-mobile` for a named [project profile](project.md), or replace the example numbers below with the game's exact limits. Add `--plan` to either command for a read-only preflight.

```sh
brc fit prop.glb --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --plan --json
brc fit prop.glb --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --brief --json
```

- Exit 0 means the plan is valid or the build passed. Only deliver result.selected.module after a build. The path is relative to the working directory. Check warnings and actual costs.
- Exit 1 means no candidate passed. Check result.candidates for violations and visual misses. Keep the requested limits.
- Exit 2 means invalid input or execution failure. Read error and correct the request.
- The first lit CPU preview checks reduction against a 512px atlas control. Use `--reference` with a matching opaque 256px first lit PNG for an external comparison. Only `fit --budget-only` skips scoring. Null always means unmeasured.
- Run `brc verify "PATH" --json` with the selected module path. Test it in a disposable Studio place and on the target device. Texture and packet costs exclude temporary import memory, Studio overhead and device memory.

From the kit or checkout root, read docs/fit-glb.md for the decision rules and docs/runtime.md for integration. The kit includes core guides. Additional guides, benchmark assets and development scripts live in the source checkout.

## Agents

To [install the portable skill](agents.md#install-the-brc-skill), copy [the brc skill](../skills/brc/SKILL.md) with its containing folder to your agent's skill directory. Keep the executable on PATH. Start with `brc doctor --json` and `brc inspect prop.glb --json`. See [automation](automation.md) for repairs and verification, or [scene packs](pack.md) for shared resources. Use MCP `tools/list` for the complete schema. The optional `brc_fit_blend` tool can launch Blender and resolve linked data outside the root. Only open trusted scenes.

Keep brc --worker running and send one line at a time. Use trusted local files. The worker preserves no source cache across requests.

```json
{"brief":true,"fit":{"input":"prop.glb","triangles":3000,"texture_bytes":524288,"packet_bytes":1600000,"parts":12}}
```

An MCP client can also launch `brc mcp --root /absolute/workspace` and call `brc_fit` with the inner object and relative GLB paths. Fits write under `runs`. The server never contacts Roblox and can coexist with a separate Studio connection. Use a trusted root because the server runs with your filesystem permissions.
