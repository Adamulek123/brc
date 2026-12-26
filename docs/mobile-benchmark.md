# Mobile budget benchmark

This four-model test preserves difficult PBR refusals. Run the [200-model matrix](mobile-matrix.md) for broader budget coverage and the [geometry comparison](mobile-matrix.md#mobile-geometry-comparison) for alternative workflows.

Use this benchmark to answer two questions. Does the compiler produce a usable module under the exact policy? If it refuses, which constraint failed and how much time and memory did the refusal cost?

## Reproduce

From the checkout, build the release binary. Use Python 3.11+ and the [pinned GLB sources](../assets/library/sources.json). The first invocation can download the four originals into .local. Omit --fetch for offline runs. See [asset credits](library.md).

```sh
python scripts/bench_mobile.py target/release/brc --fetch --trials 5
```

Use target/release/brc.exe on Windows. Add `--ready-worker` to measure the JSON Lines path. Each trial starts a fresh worker, waits for its capabilities response and times one request from serialization through reply decoding. Peak memory includes startup. The `transport` field identifies the timing mode. The script alternates asset order, runs each fit in a fresh process and temporary workspace, verifies every selection and checks module hashes and measurements across repetitions. It requires a working positive control and a visual refusal. Investigate changed results before updating either expectation. Keep the compact JSON report. Temporary modules and runs are removed.

The fixed policy allows 3,000 triangles, 12 runtime mesh chunks, 524,288 decoded RGBA bytes and 1,600,000 packet bytes. It compares each eligible candidate against the compiler's own first lit view with a 512px atlas. Atlas sizes are independent of the 256×256 preview resolution. The foreground mask considers a pixel visible when any channel reaches 48. A dark surface can therefore change measured overlap without changing geometry. IoU must reach 0.95 and foreground RGB mean absolute error must stay at or below 0.06.

## Observed Windows run

Five fresh processes per asset on an AMD Ryzen 5 5600. The [recorded samples](measurements/mobile-windows.json) include source revision, compiler digest, output identity, reply size, per-trial wall time, process peak and each rejected candidate. Values below show the common 128px candidate at the initial triangle target. Time and peak cover the **whole search**, including the other attempts.

| Input | Actual triangles | Decoded maps | IoU | Color error | Result | Median wall | Max peak |
|---|---:|---:|---:|---:|---|---:|---:|
| WaterBottle | 3,000 | 320 KiB | 0.9680 | 0.0063 | Selected | 176 ms | 64.5 MiB |
| BoomBox | 3,000 | 320 KiB | 0.8249 | 0.0524 | No match | 290 ms | 66.0 MiB |
| Lantern | 2,997 | 320 KiB | 0.9455 | 0.0323 | No match | 259 ms | 65.3 MiB |
| BarramundiFish | 3,000 | 256 KiB | 0.5477 | 0.0275 | No match | 250 ms | 54.6 MiB |

WaterBottle used 5 MiB of decoded maps at 512px and 320 KiB at 128px. The 16× ratio applies to decoded map bytes. The selected packet was 544,030 bytes. Two approximate material lobes were reported. All four 128px candidates met the resource limits. The three refusals missed the visual threshold throughout the search. These are familiar development assets. This small test does not estimate a general acceptance rate.

The timer starts before JSON request encoding and includes file-backed stdin, process creation and exit, compilation, writes, response reading and JSON decoding. Asset verification, output verification and cleanup are outside the timer. Filesystem caches are uncontrolled. The high-water mark is the compiler process working set on Windows or maximum RSS on Unix. This GLB route starts no Blender process. Neither the peak nor map bytes predict Roblox client memory or FPS.

## Compare changes and other tools

- Freeze models, source hashes, policy, camera, sample times, color space and thresholds. Record unsupported cases, misses, warnings and accepted modules separately. Count an output only after the same quality check.
- Pair fresh CLI runs and ready-worker runs separately. Alternate order, measure baseline versus itself first and include response bytes, agent calls, failed retries and time to the first passing module. Report the full distribution and synchronized process-tree memory when Blender is involved.
- For a geometry comparison, give Blender decimation and gltfpack the same originals and feed every reduced intermediate through one fixed importer and renderer. Measure the reduction stage separately from delivery. For a full workflow compare against manually prepared Studio imports on the same client and device. An intermediate GLB and an insertable runtime module have different deliverables.
- Add a blind set of dark and thin geometry, multiple materials, new camera angles and textured .blend originals. Collect true coverage masks, independent Blender references and real client captures before attributing a low foreground score to geometry loss.
- For motion run the pinned corpus with --scores-only. The report's relative_motion diagnostic divides signed-change error magnitude by total absolute reference change. A frozen output yields 1 for nonzero reference changes. Tiny changes can amplify noise. Keep the original motion gate until independently calibrated.

## Next performance experiments

1. **Repeated refusals.** Count time by import, atlas, simplification, scoring and packet writing. Try sharing immutable atlas data across triangle targets for the same size, with a byte cap. Reject on any different module, cost, verdict or excessive peak.
2. **Large textured Blender scenes.** The current shared evaluation still paints every size. Test lazy per-size requests to a single headless process and one bounded hierarchy of filtered maps. Preserve gutters, seams, encoded color, normal direction and alpha. Validate against fresh independent atlas renders.
3. **Geometry-heavy searches.** Build a progressive collapse sequence per material and extract requested targets from it. Compare against exact independent mesh simplification on thin parts, shape keys and UV seams. Treat changed output as a quality experiment.
4. **Agent loops.** Compare one-shot flags, stdin JSON, a ready worker and MCP on identical plans, early rejections and successful fits. Profile serialization and parsing separately from compiler work. Try typed compact result structs only if request handling is a meaningful fraction of wall time.
5. **Motion and repeated playback.** Share topology across unchanged samples, then try sparse vertex deltas and GPU batches of independent views. Benchmark first-frame latency and device memory as well as total throughput. Preserve ordered evidence and compare every frame, including small motions.

For a 5× end-to-end gain, work consuming at least 80% of the original time must disappear. The corresponding floors are 90% for 10× and 95% for 20×. Measure those shares before investing in a new decoder or renderer. None of these multipliers is a measured acceleration.
