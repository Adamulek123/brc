# Production props

The first run on 30 pinned [Poly Haven](https://polyhaven.com/license) models passed **25 of 30**. The second passed **27 of 30**. Both used the default `roblox-mobile` budget. The second is a regression test because we had already seen the failures.

| Model | First run | After specular support |
| --- | --- | --- |
| Ceiling fan | Unsupported material | Passed, worst color error 0.02199 |
| Covered car | Unsupported material | Passed, worst color error 0.02325 |
| Digital watch | Lighting | Still failed at 0.06406 |
| Air conditioner | Color | Grille lost contrast, worst error 0.12960 |
| Gothic statue | Refused | No candidate passed the initial visual screen |

The 27 previously generated modules stayed byte-identical. Two additional modules passed with the [specular approximation](generation.md). The 29 generated modules used at most 6,000 triangles, five mesh parts, 1 MiB of decoded textures and 1,862,095 packet bytes each. A successful build alone does not establish visual quality.

## Shared evaluation inputs

The [first-use kit comparison](../evals/fleet/HOLDOUT.md) uses all 30 models. The [fleet production tasks](../evals/fleet/README.md) reuse six of them across two sets. The standard fixtures use `binder_notebook`, `classic_laptop` and `exterior_aircon_unit`. The optional review uses `carrot_cake`, `antique_ceramic_vase_01` and `bar_chair_round_01`. Keep the full set for regression comparisons. Do not count these runs as independent samples of new assets.

## Reproduce

Use the [source checkout](distribution.md), Python 3.11+, NumPy, Pillow and Blender 4.5. Set `BLENDER` to the executable if needed. Run from the repository root with a fresh output directory.

```sh
python scripts/unseen_suite.py target/release/brc .local/props-01 --fetch
```

Append `.exe` on Windows. The [manifest](../assets/production/unseen.json) pins CC0 source files, authors and assembled GLBs. These are 30 static, textured assets from one library, with 8,220–48,132 triangles each. Selection used the first 30 compatible downloads from a fixed shortlist before conversion. The packer skipped a scene with a non-mesh node and an unavailable glTF variant. No assets were removed based on compiler results.

Each module gets a packet check, five silhouette views, five base-color comparisons and six lit Cycles renders. Every measured view requires IoU ≥ 0.95 and color error ≤ 0.06 where applicable. The [Windows report](measurements/unseen-windows.json) used Blender 4.5.17 with HIP, 16 samples and straight alpha. This checks Blender reconstructions of the modules. Roblox client rendering and device memory need [separate measurement](phone-probe.md).

The command exits 1 on a visual miss or refusal. Import errors exit 2. Full release CI adds `--regression` to warn about the listed failures and reject new ones. Pull requests validate the saved report offline.

## Draft timing

On six textured props, parallel texture filtering reduced median time after the worker handshake from 358 to 299 ms. The same six cold process launches measured 1,493 and 1,540 ms. Cold times varied widely. Use a worker for a sequence of drafts. The [measurements](measurements/draft-filter-windows.json) include process peaks and per-request times.

```sh
python scripts/bench_drafts.py BEFORE AFTER --pairs 8 --ready
python scripts/bench_drafts.py BEFORE AFTER --pairs 8
```

These Windows release builds differ in how texture rows are filtered. Each trial sums six independent `--fast` JSON requests. Each starts a new process. Ready timings start after capabilities discovery. Cold timings include startup and exit. The first pair warms filesystem caches. Subsequent pairs alternate order. The harness verifies module hashes and costs outside the timer. Peak is the largest process working set in each trial. The in-compiler elapsed time includes extraction.

## Fine details

On the separate hydrant model, preserving the ends and sides of repeated fittings reduced disconnected pieces across the two chains from 105 to 95 after welding positions. The source has 52. The new build used 5,624 triangles instead of 5,678, with the same two parts and 1 MiB of decoded textures. Worst color error went from 0.04149 to 0.04094. Gaps remain visible. White printing on dark plates also has a synthetic detection test. Neither check guarantees that all text will be legible.
