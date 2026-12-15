# Start with a mobile budget

Use the extracted brc executable in a writable workspace. Keep its blender folder beside it. There is no setup step for supported static GLBs. For a trusted .blend scene, install Blender 4.5 and set BLENDER to the executable if needed. The saved frame is evaluated with auto-execution disabled.

Use ./brc on Linux and macOS or .\brc.exe in PowerShell unless already on PATH. The following limits are examples. Replace them with the game's actual policy.

```sh
brc --capabilities --json
brc fit prop.glb --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --plan --json
brc fit prop.glb --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --brief --json
```

- Exit 0 means the plan is valid or the build passed. Only deliver result.selected.module after a build. The path is relative to the working directory. Check warnings and actual costs.
- Exit 1 means no candidate passed. Check result.candidates for violations and visual misses. Keep the requested limits.
- Exit 2 means invalid input or execution failure. Read error and correct the request.
- The first lit CPU preview checks reduction against a 512px atlas control. Use --reference with a matching opaque 256px first lit PNG for an external comparison. Only --budget-only skips scoring. Null always means unmeasured.
- Output texture and packet costs exclude temporary import memory, Studio overhead and device memory. Verify the selected Scene.rbxmx in a disposable Studio place and on the target device.

From the kit or checkout root, read docs/fit-glb.md for the decision rules and docs/runtime.md for integration. The kit includes core guides. Additional guides, benchmark assets and development scripts live in the source checkout.

## Agents

For repeat jobs, read [project budgets](project.md). Start with `brc doctor --json` and `brc inspect prop.glb --json`. See [automation](automation.md) for repairs and verification, or [scene packs](pack.md) for shared resources. Use MCP `tools/list` for the complete schema. The optional `brc_fit_blend` tool can launch Blender and resolve linked data outside the root. Only open trusted scenes.

Keep brc --worker running and send one line at a time. Use trusted local files. The worker preserves no source cache across requests.

```json
{"brief":true,"fit":{"input":"prop.glb","triangles":3000,"texture_bytes":524288,"packet_bytes":1600000,"parts":12}}
```

An MCP client can also launch brc mcp --root /absolute/workspace and call brc_fit with the inner object and relative GLB paths. This server writes under runs and never contacts Roblox. It can coexist with a separate Studio connection. The root is a trusted folder, not a security sandbox.
