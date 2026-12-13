# Blender to Roblox compiler

A Rust prototype for turning evaluated Blender geometry into Roblox EditableMesh frames and measuring the loss. This repository has no game dependency. Rust owns conversion, the CPU preview, place generation and scoring. Blender runs offline to create fixtures. Studio handles target rendering.

## Run locally

Use stable Rust with Cargo (tested on Rust 1.97, Windows). From this directory in PowerShell, the wrapper also finds a standard rustup install when Cargo is missing from PATH.

```powershell
pwsh -File scripts/check.ps1                         # smoke regression check
pwsh -File scripts/check.ps1 -Only burst -Quality    # inspect a known miss
pwsh -File scripts/check.ps1 -Only cloth             # one family
pwsh -File scripts/check.ps1 -All -Shard 1/3         # independent batch
pwsh -File scripts/check.ps1 -All                    # all pinned cases
```

The first build downloads locked crates. Subsequent runs need no Blender, network, Python or Studio. To bypass Cargo startup, run `target/release/brc --help`. The binary checks absolute quality by default. The wrapper checks regressions by default. Use `-FailFast` to stop after the first failed case in the selected gate. Each case finishes its sequence so motion errors remain visible.

Exit 0 passes the selected gate. Exit 1 means a quality miss or a regression. Exit 2 indicates broken input, missing evidence or a usage error. An interrupted or errored run without a report is incomplete. See [agent instructions](AGENTS.md), [parallel workflow](docs/workflow.md) and [Studio capture procedure](docs/studio.md).

## What is measured

The smoke set has 10 frames in four cases. Full adds 17 frames across five more. The second cases are visible validation examples, not a blind test set. See [asset provenance](assets/README.md).

| Family | Smoke | Additional validation | Current implementation |
|---|---|---|---|
| Geometry | shape | overlap | Coordinate conversion, occlusion and flat colors |
| Cloth | drape | fold | Pinned Blender cloth with visible bands, evaluated mesh per sample |
| Particles | burst | spray | Seeded Blender emitter positions represented by small mesh instances |
| Lighting | key | rim | Approximate diffuse area light evaluated per face |
| Textures | — | avocado | UV centroid sampling on a real GLB |

The initial Studio run passed shape, overlap, drape, fold and key. Burst and spray miss on small edges. Rim misses soft shading. Avocado shows strong bands where the compiler uses one color per triangle. These are useful failing tests. Neither backend proves live simulation, compressed motion playback, native lights or full PBR.

## Inputs and outputs

`cases.json` declares ordered sample IDs. For each frame, `fixtures/<case>/<frame>.json` contains Blender world positions, zero-based triangle indices plus material slot, linear colors, optional per-corner UVs, lights, distance and vertical field of view. UV cases include albedo.png. The paired PNG is a 256×256 Cycles reference on opaque black. The compiler never receives this reference. Cameras face +Y in Blender and −Z in Roblox. The axis transform is (x,z,−y). The horizontal and vertical FOV agree in the square reference.

Each invocation writes a fresh `runs/<name>`. Use `--name` for a reproducible label. Inspect index.html for sample playback, score readouts and amplified differences. report.json lists worst values, first misses, regressions, selected and completed counts. scores.json records every frame with SHA-256 fingerprints of fixture and packet. Each frame has a JSON packet, PNG output and comparison strip. Preview runs include a local Benchmark.rbxlx. Studio runs retain raw viewport PNGs. Use `python scripts/review.py runs/<name>` to package a portable review.html with embedded comparison strips.

- Shape overlap is intersection over union of foreground masks. A pixel with any channel at least 48 counts. This black-background metric needs separate masks for dark production scenes.
- Color error is mean absolute RGB difference in encoded color space over the union of foreground pixels, normalized by 255.
- Motion error compares signed RGB changes between consecutive samples over the union of both frames' masks, normalized by 255. The first frame scores zero. Frozen animation or changed timing can fail independently of a still frame.
- Current provisional limits require overlap ≥ 0.91, color ≤ 0.06 and motion ≤ 0.08 on every sample. These are engineering gates, not perceptual percentages. Regression mode separately rejects any metric worsening by more than 0.00001 on a paired frame, mismatched input hashes, missing baselines and backend changes. Use this strict tolerance on deterministic previews. For Studio, repeat captures to estimate noise before interpreting tiny deltas.

## Rebuild references

With Blender 4.5.17 LTS and Python with Pillow, run `pwsh -File scripts/rebuild.ps1`. Set BLENDER to the executable if needed. The script downloads the hash-checked Avocado if missing, renders into .local, and compares decoded pixels and exact source data. It leaves tracked fixtures alone. Different Blender versions or hardware can change results. Review drift explicitly.

To expand the corpus, add one isolated diagnostic and one distinct model or camera per new failure family. Register provenance, then add a generator and manifest entry. Keep the smoke tier small. Store large downloaded assets in a verified local cache. Scale the full suite with independent model batches before increasing frame counts. The current snapshot format is intended for small fixtures. A production converter still needs deduplicated binary buffers, animated rigs, texture transport, native effects and device performance checks.
