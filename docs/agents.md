# Driving the compiler from an agent

Use one release binary per checkout. A worker runs locally with the caller's filesystem permissions. Only send it trusted local input. Start a new worker after updating the binary.

## Choose a job

- Run `brc --list` to discover case IDs, families, smoke membership and frame numbers. Run from the repository root for benchmark jobs.
- Run `brc --input <scene.json> [--albedo <image.png>] --name <run>` to convert a single evaluated snapshot. The current input is the JSON format documented in [the README](../README.md#inputs-and-outputs). Direct .blend and .glb imports require an extraction step. Supply the albedo explicitly for UV meshes.
- Use `brc --worker` for repeated conversions and scored checks. Write one JSON object per line to stdin. Each response is one line of JSON on stdout. Close stdin to stop. The worker rereads the manifest, inputs and baseline per job. It never uses the preview artifact cache. It retains its process and lighting thread pool. Use one process per independent workspace.

Example input lines for the worker follow. Each name must be new.

```jsonl
{"list":true}
{"input":"fixtures/sneaker/1.json","albedo":"fixtures/sneaker/albedo.png","name":"shoe-export"}
{"only":"leather","against":"baselines/preview.json","name":"sofa-check"}
{"only":"complex","fail_fast":true,"against":"baselines/preview.json","name":"family-check"}
{"all":true,"shard":"2/3","jobs":2,"against":"baselines/preview.json","name":"batch-2"}
{"all":true,"against":"baselines/preview.json","name":"full-check"}
```

A response contains `exit` and either `result` or `error`. Exit 0 means success, 1 means measured quality failure or regression and 2 means invalid input or missing evidence. Read each response before submitting dependent work. Process exit is separate from individual job status. Unknown keys fail. Use `against` for regression checks. Omitting it requests absolute quality only.

A standalone conversion writes `runs/<name>/model/1.json`, `model/1.png`, `Benchmark.rbxlx` and `manifest.json`. The last file reports the SHA-256 hashes, triangle and vertex counts, texture dimensions, evidence path and Studio key. It reports `scored=false`. A successful conversion makes no claim about Studio appearance, resource limits or support for the original material graph.

For a scored job inspect `result.backend`, `gate_passed`, `baseline_gate`, `reused`, `completed`, `selected` and each case's `first_failure` and `regressions`. Compare the first failed frame with adjacent frames in the evidence directory. Keep the case, family and full gates separate. An invalid job can leave partial files, so retry under a new name. See [the review workflow](workflow.md) and [Studio validation](studio.md).

## Next milestones

1. **Import arbitrary GLBs.** Feed a versioned scene description from a documented CLI with units, coordinate conventions and per-node diagnostics. Reject unsupported features explicitly. Demonstrate it on previously unseen assets with no per-model script edits.
2. **Preserve shading and normals.** Add per-corner normals and tangent-space texture handling. Use the faceting on the leather sofa and pouf as first tests. Check silhouettes and highlights on held-out views. Add checks for alpha cutouts, metallic and rough surfaces, and textures in linear and sRGB space.
3. **Enforce asset budgets.** Report mesh, texture and packet costs before export. Split high-detail scenes by material and spatial region. Verify seam continuity, memory, load time and actual Studio output at each level of detail.
4. **Represent time directly.** Encode reusable meshes, rig transforms, morph deltas and particle tracks. Test playback at intermediate frames, collisions, wind and self-intersection. Keep frozen poses as an independent comparison.
5. **Make failures actionable.** Add stable diagnostic codes, affected object IDs, image-space error regions and short reproduction commands. Keep an unseen validation pack separate from tuning and require fresh Studio evidence for releases.
