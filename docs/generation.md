# Fresh scene generation

Run the release compiler from the repository root. Choose a new run name for every request. None of these routes reads a previous output or uses the preview cache.

## Static GLB

```powershell
target/release/brc --input .local/surfaces/CompareMetallic.glb --direct-glb --relightable --name metal-full
target/release/brc --input .local/surfaces/CompareMetallic.glb --direct-glb --mobile --module-only --name metal-game
```

By default a GLB goes through Blender. Opt in to the Rust path with `--direct-glb` or the worker field `direct_glb`. This path reads the default scene, or the first scene when there is no default. It evaluates node transforms, remaps indexed triangles, removes unused vertices, packs a square material atlas and uses the same scene compiler as a Blender stage. A full export writes the stage, material PNGs, preview, packet, benchmark place, game module and manifest. The stage can be compiled independently.

The supported subset is static triangle meshes with normals, embedded geometry, metallic/roughness materials with opaque or constant alpha, repeating UV set 0, optional base color, normal and metallic/roughness maps. Use RGB JPEG or RGB, RGBA or indexed PNG. Relative images must stay inside the source directory. Use simple local filenames, no absolute paths or parent traversal. The GLB digest identifies only the container. Pin external images separately when reproducing a build. A change to a local texture is read on the next conversion.

Rust samples the atlas at one resolution. Nearest magnification uses nearest samples, other textures use bilinear filtering. It does not evaluate Blender node graphs or reproduce hardware mip filtering. Clearcoat and sheen factors are approximations, and a declared IOR is reported. Use `--native-materials-only` to reject these extensions. Use the Blender route for rigs, animation, lighting bakes, emission, textured transparency, transformed UVs and unsupported extensions. Unsupported input returns an error without silently launching Blender. A native packet can differ from a Blender packet, so verify a new asset family against independent renders.

## Output and batching

`--module-only` writes `Scene.rbxmx` and `manifest.json` for scene inputs. Blender still needs an intermediate stage. Full mode and module-only mode produce identical game modules for the same source, importer and profile. Module-only omits diagnostics and cannot accept `--reference`. It is never a scored run.

Pass a UTF-8 JSON file to `--batch jobs.json` or send `{"batch":"jobs.json"}` to the worker. Use distinct names even on case-insensitive filesystems. Paths are relative to the compiler working directory. For example, save this array as `jobs.json`.

```json
[
  {"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"relightable":true,"name":"metal-desktop"},
  {"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"mobile":true,"name":"metal-mobile"}
]
```

Each batch contains one kind of input.

- Up to 64 direct GLB jobs run in groups of two. Each reads and decodes its own source. Jobs in a pair may finish out of order. Paired GLB jobs use up to eight compute threads for the duration of the batch. The regular worker keeps its four-thread limit for other jobs.
- Up to eight PBR `.blend` jobs use one background Blender process with auto-execution disabled. Omit `direct_glb`. Each job opens its file and evaluates its frames independently, including when both jobs name the same source. The first job's stage holds the shared request file and Blender log. Use separate jobs outside a batch for strict material audits, lighting fits or combined bakes.

The response contains `jobs` in request order and total `ms`. Use the outer duration for throughput. Each Blender job reports shared `batch_extract_ms` and its own Rust `elapsed_ms`, which includes stage loading. Never sum shared extraction times. A failed batch may leave partial directories. A worker response with exit 2 means the batch is invalid. Exit 1 means a requested comparison failed.

## Checks

Prepare the pinned [surface inputs](relighting.md), then run the checks below. The relighting builder still uses Blender to produce independent reference images. Its direct mode compiles the desktop and mobile requests together.

```powershell
python scripts/test_direct.py target/release/brc.exe
python scripts/relight.py build native-check --direct-glb
python scripts/test_relight.py native-check --check-batch
```

For existing [holdout](scenes.md) reference sets add `--direct-glb` to `scripts/score_holdout.py`. This reimports the original GLBs at the oracle's 128 px atlas size. The default scorer reads prepared stages. Run the development split first. Only the coordinator runs the complete private split. A repeated split is a regression check. This gate evaluates the first unlit view and silhouette. Use Studio separately for lighting and Play measurements.

For mixed libraries, use `--hybrid` instead. This explicit scorer option retries a worker conversion error (exit 2) once by importing the original GLB through Blender. The report counts those attempts as `blender_retries`. A failed visual comparison (exit 1) is final. No result or stage from an earlier conversion supplies the retry. Report hybrid coverage separately from direct import coverage.
