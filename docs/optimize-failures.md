# Read a failed optimization

Run `brc optimize prop.glb --profile standard --brief --json` from the asset project. If the build is rejected, read **`result.diagnosis`** first. The same field is available in JSON Lines and the `brc_optimize` MCP response under `structuredContent.result`. Without `--json`, the CLI prints a short explanation on stderr and keeps the raw report on stdout.

## One model

For example, a generated relief mesh under an 8,000-byte packet cap produced this diagnosis.

```json
{
  "scope": "candidate",
  "candidate": 23,
  "violations": ["packet_bytes"],
  "actual": {"triangles": 256, "mesh_parts": 1, "texture_rgba_bytes": 16, "packet_bytes": 8091},
  "requested": {"triangles": 1024, "mesh_parts": 18, "texture_rgba_bytes": 1310720, "packet_bytes": 8000},
  "action": "Simplify dense surfaces or remove unused texture channels. Check lost detail and remeasure the packet."
}
```

Candidate 23 exceeded the packet cap by 91 bytes. The four costs all belong to `candidates[23]`. A null cost is unmeasured. An early geometry rejection can leave both byte counts unknown. Packet bytes measure the BRC packet even for GLB export. Texture bytes measure decoded RGBA maps.

The diagnosis highlights one example. A scored failure takes priority over an over-budget attempt. Check `visual.check`, `actual` and `limit` inside that visual record. IoU has a minimum and color error has a maximum. For an extra camera, `visual.direction` identifies the failed view. On `roblox-auto`, compare triangles with the candidate's `triangle_limit` as well as the project's `requested.triangles`.

Read `recovery.failures` for the other checks and their candidate indices. Keep the limits and scoring mode when revising the source. The diagnosis adds no trials. Exit 1 still means the original search failed even if an explicitly requested [recovery probe](fit-glb.md#if-nothing-fits) found an alternative.

## A folder

For a [directory build](project.md#fit-a-directory), check the exit code and `summary` before using any output. An individual pass cannot approve a blocked folder.

* `scope: "combined"` compares the final sum with the shared budget. The directory uses `parts` and `texture_bytes` for its part and decoded map totals. Each path counts, including reused outputs.
* For a blocked asset, `path` and the zero-based `asset` index identify the row. Execution errors take priority, followed by rejected fits and then manual review. Read `assets[].fit.diagnosis` for each rejected fit. A failed second round leaves the final sum unknown. Earlier totals stay under `rounds`.
* Exit 2 can include partial results. The short error in a folder diagnosis is limited to 240 characters. Read the full `assets[asset].error` before correcting the input. If there is no result, read the top-level `error`. Use [doctor](automation.md) for installation problems.
