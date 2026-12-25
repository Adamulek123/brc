# Preview benchmark guide

## Run visual benchmarks from the checkout

The source checkout carries reference frames and inputs. The small kit includes the case catalog. Start with one target, run the smoke set, then run all cases. Scores-only runs bypass the cache and save two JSON files each. Omit `--scores-only` for images, playback and an inspection place.

```sh
./target/release/brc --focus burst/6 --scores-only --against baselines/preview.json --json
./target/release/brc --scores-only --against baselines/preview.json --json
./target/release/brc --all --scores-only --against baselines/preview.json --brief --json
```

Fixture hashes include the sample count and decoded albedo dimensions. The two
original pinned score files and byte-identical copies remain valid with the
original catalog. Regenerate other older runs before using them with `--against`
because they did not record those inputs. Keep the original evidence.


The optional PowerShell helper `pwsh -File scripts/check.ps1 -All` handles local development on Windows.

The first build downloads locked crates. Subsequent runs need no Blender, network, Python or Studio. To bypass Cargo startup, run `target/release/brc --help`. The binary checks absolute quality by default. The wrapper checks regressions by default. Use `-FailFast` to stop after the first failed case in the selected gate. Each case finishes its sequence so motion errors remain visible.

Preview runs reuse verified per-frame artifacts in `.local/preview` and recompute every score. A different executable invalidates all entries. A changed input invalidates its affected frames. Pass `--no-cache` to the release binary for a clean run. Studio scoring always bypasses the preview cache. See [performance measurements](performance.md).

Exit 0 passes the selected gate. Exit 1 means a quality miss or a regression. Exit 2 indicates broken input, missing evidence or a usage error. An interrupted or errored run without a report is incomplete. See [agent instructions](../AGENTS.md), [parallel workflow](workflow.md) and [Studio capture procedure](studio.md).

## What is measured

The smoke set has 10 frames in four cases. Full covers **166 frames in 37 cases** with 18 downloaded source models. All fixtures are visible to developers. See [asset provenance](../assets/README.md) and [full-detail and reduced mesh comparisons](complex.md).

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

The benchmark measures sampled pose and appearance transfer. The meshes represent individual snapshots. It does not evaluate native particle emitters, a runtime cloth solver, compressed skeletal playback, dynamic Roblox lights, transparent materials or full PBR. The [capture notes](studio.md) explain the two camera profiles and their limits.

## Inputs and outputs

`cases.json` declares ordered sample IDs. For each frame, `fixtures/<case>/<frame>.json` contains Blender world positions, zero-based triangle indices plus material slot, linear colors, optional per-corner UVs, lights, distance and vertical field of view. UV cases include albedo.png. The paired PNG is a 256×256 Cycles reference on opaque black. The compiler never receives this reference. Cameras face +Y in Blender and −Z in Roblox. The axis transform is (x,z,−y). The horizontal and vertical FOV agree in the square reference.

Each invocation writes a fresh `runs/<name>`. Use `--name` for a reproducible label. Inspect index.html for sample playback, score readouts and amplified differences. report.json lists worst values, first misses, regressions, selected and completed counts. scores.json records every frame with SHA-256 fingerprints of fixture and packet. Each frame has a JSON packet, PNG output and comparison strip. Preview runs include a local Benchmark.rbxlx. Studio runs retain raw viewport PNGs. Use `python scripts/review.py runs/<name>` to package a portable review.html with embedded comparison strips.

- Shape overlap is intersection over union of foreground masks. A pixel with any channel at least 48 counts. This black-background metric needs separate masks for dark production scenes.
- Color error is mean absolute RGB difference in encoded color space over the union of foreground pixels, normalized by 255.
- Motion error compares signed RGB changes between consecutive samples over the union of both frames' masks, normalized by 255. The first frame scores zero. Frozen animation or changed timing can fail independently of a still frame.
- In report.json, each case also has `relative_motion` keyed by sample ID. It divides the same absolute error sum by the reference's total absolute RGB change over those pixels. Exact agreement gives 0, a frozen output gives 1 and exactly reversed changes give 2. First samples and zero reference motion yield null. Tiny reference changes can make the ratio large. This diagnostic leaves the pinned gates and scores.json unchanged.
- Current provisional limits require overlap ≥ 0.91, color ≤ 0.06 and motion ≤ 0.08 on every sample. These are engineering gates, not perceptual percentages. Regression mode separately rejects any metric worsening by more than 0.00001 on a paired frame, mismatched input hashes, missing baselines and backend changes. Use this strict tolerance on deterministic previews. For Studio, repeat captures to estimate noise before interpreting tiny deltas.

## Rebuild references

With Blender 4.5.17 LTS and Python with Pillow, run `pwsh -File scripts/rebuild.ps1`. Set BLENDER to the executable if needed. The script fetches 18 SHA-256 verified GLBs if missing, renders into .local, rebuilds the sampling calibration and compares decoded pixels and exact source data. It leaves tracked fixtures alone. Different Blender versions or hardware can change results. Review drift explicitly.

To expand the corpus, add one isolated diagnostic and one distinct model or camera per new failure family. Register provenance, then add a generator and manifest entry. Keep the smoke tier small. Store large downloaded assets in a verified local cache. Scale the full suite with independent model batches before increasing frame counts. The current snapshot format repeats geometry and texture bytes in each frame. For shared assets see [scene packs](pack.md). Check animation and effect playback separately on the target device.
