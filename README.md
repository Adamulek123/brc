# Blender to Roblox compiler

A Rust compiler prototype for turning evaluated Blender geometry into Roblox EditableMesh frames and measuring the loss. Rust owns conversion, the CPU preview, place generation and scoring. Blender runs offline to create fixtures. Studio handles target rendering.

## Convert a scene or drive the compiler from an agent

**Reducing a large static GLB for mobile?** Start with [the budget recipe](docs/fit-glb.md). One command tries up to four variants, checks hard limits and returns JSON with the selected Roblox module. A lit reference image adds a visual check.

For evaluated poses, the [binary snapshot exporter](docs/brcmesh.md) reads Blender geometry into arrays and writes a batch for the Rust CLI, worker or embedded host. Use it for per-frame benchmark places and previews.

For static GLBs, [native Rust import and batch generation](docs/generation.md) can skip Blender. Use `--direct-glb` for full exports or add `--module-only` for a game module and manifest. Multiple Blender jobs can share one process while reopening each source.

Direct imports also emit an insertable `Scene.rbxmx` with native bone playback for verified rigs and optional live cloth. See [runtime setup and validation](docs/runtime.md) for client integration, the static Cycles lighting option and the additional 420-model evaluation.

Use [calibrated studio fitting](docs/advanced.md#calibrated-studio-fitting) for opaque turntable previews with moving reflections. The angle benchmark selects it by default. Direct imports enable it with `--fit-studio-lighting`.

Use [dynamic relighting](docs/relighting.md) for changing sunlight, moving lights or a free camera. Select `--relightable` or the smaller `--mobile` profile. Both keep native material maps and can replay Blender lights. The guide includes the Studio lighting sweep and client performance checks.

Live cloth supports edge and face self-contact, sampled skeletal pins, and moving primitive and triangle obstacles. Use `--native-materials-only` to simplify compatible mixes and reject known non-native shader translations. See [contact and material tests](docs/contacts.md) for 17 additional Khronos models and [advanced validation](docs/advanced.md) for camera-matched scoring and the local client profiler.

Build once with `cargo build --release --locked` and a C++ compiler for meshoptimizer. Use [direct scene import](docs/scenes.md) for .blend, .glb and .gltf files with Blender 4.5 on PATH or the BLENDER environment variable pointing to its executable. Evaluated JSON and an optional albedo still work without Blender. See the [agent interface](docs/agents.md) for request examples.

```powershell
target/release/brc --input path/to/scene.blend --frames 1:24:2 --budget 18000 --lods 3 --name my-scene
target/release/brc --input fixtures/sneaker/1.json --albedo fixtures/sneaker/albedo.png --name my-shoe
target/release/brc --list
'{"only":"complex","against":"baselines/preview.json"}' | target/release/brc --worker
```

## Run locally

Use stable Rust with Cargo (tested on Rust 1.97, Windows). From this directory in PowerShell, the wrapper also finds a standard rustup install when Cargo is missing from PATH.

```powershell
pwsh -File scripts/check.ps1                         # smoke regression check
pwsh -File scripts/check.ps1 -Only burst -Quality    # inspect one sequence
pwsh -File scripts/check.ps1 -Only cloth             # one family
pwsh -File scripts/check.ps1 -All -Shard 1/3         # independent batch
pwsh -File scripts/check.ps1 -All                    # all pinned cases
pwsh -File scripts/check.ps1 -All -NoCache           # rebuild every packet and preview
pwsh -File scripts/check.ps1 -All -NoCache -Jobs 2   # limit the working set
```

The first build downloads locked crates. Subsequent runs need no Blender, network, Python or Studio. To bypass Cargo startup, run `target/release/brc --help`. The binary checks absolute quality by default. The wrapper checks regressions by default. Use `-FailFast` to stop after the first failed case in the selected gate. Each case finishes its sequence so motion errors remain visible.

Preview runs reuse verified per-frame artifacts in `.local/preview` and recompute every score. A different executable invalidates all entries. A changed input invalidates its affected frames. Pass `--no-cache` to the release binary for a clean run. Studio scoring always bypasses the preview cache. See [performance measurements](docs/performance.md).

Exit 0 passes the selected gate. Exit 1 means a quality miss or a regression. Exit 2 indicates broken input, missing evidence or a usage error. An interrupted or errored run without a report is incomplete. See [agent instructions](AGENTS.md), [parallel workflow](docs/workflow.md) and [Studio capture procedure](docs/studio.md).

## What is measured

The smoke set has 10 frames in four cases. Full covers **166 frames in 37 cases** with 18 downloaded source models. All fixtures are visible to developers. See [asset provenance](assets/README.md) and [full-detail and reduced mesh comparisons](docs/complex.md).

| Family | Smoke | Additional validation | Current implementation |
|---|---|---|---|
| Geometry | shape | overlap | Coordinate conversion, occlusion and flat colors |
| Cloth | drape | fold, weave, dropped | Pinned and falling cloth, obstacle contact and self-occlusion |
| Feathers | — | plume, wingbeat | Thin articulated barbs, layered vanes and delayed tip motion |
| Particles | burst | spray, comet, vortex | Blender emitter positions, sampled trails and procedural swirls |
| Lightning | — | thunder, chain | Branching arcs, changing connectivity and moving endpoints |
| Lighting | key | rim, halo, cluster | Colored disk lights, soft shadows and overlapping surfaces |
| Textures | — | avocado | Perspective-correct UV interpolation and albedo transfer |
| Library | — | lib_bottle, lib_boombox, lib_lantern, lib_fish | Four turntable views per textured GLB |
| Rigs | — | rig_run, rig_survey, rig_figure | Two Fox clips and an articulated figure evaluated in Blender |
| Complex | — | tailoring, sneaker, reflector, barn, roadster, desk, pouf, velvet, tufted, damask, leather | Five views each, multi-material atlases, normal studies and mesh reduction against full-detail Cycles references |

The benchmark measures sampled pose and appearance transfer. The meshes represent individual snapshots. It does not evaluate native particle emitters, a runtime cloth solver, compressed skeletal playback, dynamic Roblox lights, transparent materials or full PBR. The [capture notes](docs/studio.md) explain the two camera profiles and their limits.

## Inputs and outputs

`cases.json` declares ordered sample IDs. For each frame, `fixtures/<case>/<frame>.json` contains Blender world positions, zero-based triangle indices plus material slot, linear colors, optional per-corner UVs, lights, distance and vertical field of view. UV cases include albedo.png. The paired PNG is a 256×256 Cycles reference on opaque black. The compiler never receives this reference. Cameras face +Y in Blender and −Z in Roblox. The axis transform is (x,z,−y). The horizontal and vertical FOV agree in the square reference.

Each invocation writes a fresh `runs/<name>`. Use `--name` for a reproducible label. Inspect index.html for sample playback, score readouts and amplified differences. report.json lists worst values, first misses, regressions, selected and completed counts. scores.json records every frame with SHA-256 fingerprints of fixture and packet. Each frame has a JSON packet, PNG output and comparison strip. Preview runs include a local Benchmark.rbxlx. Studio runs retain raw viewport PNGs. Use `python scripts/review.py runs/<name>` to package a portable review.html with embedded comparison strips.

- Shape overlap is intersection over union of foreground masks. A pixel with any channel at least 48 counts. This black-background metric needs separate masks for dark production scenes.
- Color error is mean absolute RGB difference in encoded color space over the union of foreground pixels, normalized by 255.
- Motion error compares signed RGB changes between consecutive samples over the union of both frames' masks, normalized by 255. The first frame scores zero. Frozen animation or changed timing can fail independently of a still frame.
- Current provisional limits require overlap ≥ 0.91, color ≤ 0.06 and motion ≤ 0.08 on every sample. These are engineering gates, not perceptual percentages. Regression mode separately rejects any metric worsening by more than 0.00001 on a paired frame, mismatched input hashes, missing baselines and backend changes. Use this strict tolerance on deterministic previews. For Studio, repeat captures to estimate noise before interpreting tiny deltas.

## Rebuild references

With Blender 4.5.17 LTS and Python with Pillow, run `pwsh -File scripts/rebuild.ps1`. Set BLENDER to the executable if needed. The script fetches 18 SHA-256 verified GLBs if missing, renders into .local, rebuilds the sampling calibration and compares decoded pixels and exact source data. It leaves tracked fixtures alone. Different Blender versions or hardware can change results. Review drift explicitly.

To expand the corpus, add one isolated diagnostic and one distinct model or camera per new failure family. Register provenance, then add a generator and manifest entry. Keep the smoke tier small. Store large downloaded assets in a verified local cache. Scale the full suite with independent model batches before increasing frame counts. The current snapshot format repeats geometry and texture bytes in each frame. A production converter still needs deduplicated buffers, animated rigs, native effects and device performance checks.
