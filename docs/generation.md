# Fresh scene generation

Run the release compiler from the repository root. Choose a new run name for every export. Scene verdicts can reuse names. Generation does not use the preview cache.

## Static GLB

```powershell
target/release/brc --input .local/surfaces/CompareMetallic.glb --direct-glb --relightable --name metal-full
target/release/brc --input .local/surfaces/CompareMetallic.glb --direct-glb --mobile --module-only --name metal-game
```

By default a GLB goes through Blender. Opt in to the Rust path with `--direct-glb` or the worker field `direct_glb`. This path reads the default scene, or the first scene when there is no default. It evaluates node transforms, remaps indexed triangles, removes unused vertices, packs a square material atlas and uses the same scene compiler as a Blender stage. A full export writes the stage, material PNGs, preview, packet, benchmark place, game module and manifest. The stage can be compiled independently.

The supported subset is static triangle meshes with normals, embedded geometry, metallic/roughness materials and repeating textures. Use RGB or grayscale JPEG and 8-bit RGB, RGBA, grayscale or indexed PNG. Relative images must stay inside the source directory. Use simple local filenames, no absolute paths or parent traversal.

The atlas supports base color with opaque, masked or blended alpha, normal, metallic/roughness, occlusion and emissive maps. Each binding can apply `KHR_texture_transform` scale, rotation, offset and a UV set override. All maps in one material must use the same UV set. A separate occlusion unwrap is left out with an `ignored_occlusion` issue. Nearest magnification uses nearest samples, other textures use bilinear filtering. The compiler does not reproduce hardware mip filtering.

Each source image is limited to 4096 pixels per side. Embedded stacks above 96 MiB of decoded color and requested alpha planes use a power-of-two box reduction, reported as `source_texture_reduction`. During reduction Rust decodes one image at a time. The embedded decode allowance is 512 MiB before reduction. The 96 MiB retained plane limit also applies to relative images. These are texture limits, separate from peak process memory and the final module's texture budget.

Native fit candidates prefilter bilinear maps when one atlas pixel covers at least four texels on each source axis. Color samples are averaged in linear light and encoded back to sRGB. Alpha and data channels are averaged directly. Mixed color and data images keep full resolution during source reduction. Temporary filtered maps use at most 8 MiB per tile. The filter accounts for tiled UVs and binding transforms. It skips nearest samplers, untransformed color palettes without normal or metallic/roughness maps, Blender-atlas requests, standalone exports and the high-detail fit control. A selected fit module may therefore differ from a standalone export at the same atlas size.

Static mobile fits can retry a stalled simplification with softer seam priorities and a redistributed triangle budget. Compatible opaque pieces can share a mesh when they use the same material and sidedness. Under part pressure, materials sharing the atlas can also share geometry buffers. This reduces independent allocations at the cost of coarser culling. Merged parts record source names, materials and exclusive triangle ends in `ranges` for attribution.

Under part pressure the compiler can cluster draws with disjoint quantized bounds, preserving the relative order of glass pieces. It leaves transparent pieces separate. For a single opaque material it retains the earlier grouping by sidedness, so coplanar faces with different sidedness can still tie. Calibration, animation, skinning and live cloth are outside this static optimization.

For transmissive materials the native importer skips ambient occlusion in the shared tint. Otherwise a shadow on the incident side would darken transmitted light as well. This emits `ignored_occlusion` when an occlusion map is present. Strict material checks still reject the approximation.

### Optical materials

Use `--native-materials-only` to reject material approximations. The default importer reports them in `material_blockers`. Inspect the issues and compare independent source renders before accepting an unfamiliar family of assets.

- Transmission uses the Blender bridge's coverage rule, reducing opacity by up to 88%. Diffuse transmission tints the diffuse color using the texture's alpha. Volume attenuation uses the authored thickness and attenuation distance. The output cannot reproduce refraction, backlighting, scattering or view-dependent optical depth.
- `KHR_materials_specular` reads linear strength, texture alpha and sRGB color textures. The compiler approximates a weaker dielectric highlight with a wider roughness lobe, using luminance for colored reflectance. Fully metallic areas retain their authored width. Roblox cannot reproduce the independent tint or exact highlight energy with these maps. The audit reports `approximate_lobe` for Specular and strict native-material mode rejects the approximation.
- Clearcoat modulates roughness. Sheen uses a tint and a textured roughness contribution. IOR is reported and the renderer retains its own reflectance. The selected default material bindings are used for variant sets.
- Use Blender for rigs, animation, lighting bakes, independent coat normals, active iridescent materials and unsupported extensions. Unsupported input returns an error without silently launching Blender.

### Occlusion and emission

The default direct path applies the red occlusion channel at the requested strength to the linear base color. It can reuse a packed metallic/roughness sample with matching filtering. The target has no independent ambient occlusion channel in this atlas, so the tint also darkens direct illumination. Emission is applied afterward. The compiler multiplies linear emissive texture RGB by `emissiveFactor` and `KHR_materials_emissive_strength`, normalizes colors above unit peak while retaining hue, takes the strongest channel as the scalar `EmissiveMask` and mixes emission into the same tint used for base color. A zero mask is omitted. Independent emissive chroma under every lighting condition and radiance above one cannot be reproduced by this representation.

For comparison with the Blender bridge's simple image path, add `--blender-atlas` to `--direct-glb`. This samples the nearest texel for all maps and leaves occlusion out of the color map. Check `blender_atlas` and `ignored_occlusion` in the issues. Emission is still included. This option is per profile, including when a pair shares one source decode. Tiled UVs still use the Rust repeat sampler with bottom-origin vertical tie breaking. Blender may bake these instead. Mesh order, reduced geometry and complex shaders may still differ from the Blender importer.

On both paths the original base filter samples encoded RGB and rounds to bytes before linearization. This keeps white occlusion neutral. Emissive texels are decoded to linear light before filtering.

For detailed or disconnected meshes, set `--conservative-lods` on both imports. After the finest level, the compiler rejects a simplification pass when meshoptimizer reports an error above 0.02 or when any axis loses over 5% of the preceding level's largest span. If the second pass fails, the first pass's safe reduction is retained. If the first pass fails, the preceding level is reused. This can increase lower-level triangle counts and packet size. Check the per-level triangle counts and use a module packet limit where needed. It has no effect on a single level. The check uses bind geometry and cannot catch every silhouette change.

Both paths record approximations in `issues`. Strict mode (`--native-materials-only`) checks source declarations, including occlusion maps of strength zero and emissive maps with a black factor. These declarations remain blockers on stage replay even when they have no visible effect. The reference score covers unlit color only. Compare the lit preview and inspect the mask separately.

Run `python scripts/test_glb_materials.py target/release/brc.exe` for generated tests. Add `--public` with Blender 4.5, Pillow, NumPy and the pinned [library](library.md) and [complex](complex.md) GLBs installed. This compares the two importers through the same CPU renderer at three detail levels using conservative LODs and the Blender atlas policy. It does not validate Studio lighting.

### Verify the inputs to a build

For native GLB imports, `source_sha256` covers the whole container, including trailing bytes. When the importer consumes relative textures, the full reply and `manifest.json` also include `external_images` in GLB image index order. Each entry gives the zero-based `index`, original relative `uri` and `sha256` of the encoded image bytes. Unused and embedded images have no entries. The field is absent if all consumed images are embedded. For compact replies, read the manifest under `evidence`. Compare both the container hash and this list when reproducing a build. A changed texture can leave the container hash unchanged.

Native GLB and native Blender builds compute the source digest from the bytes used for extraction. Profiles sharing an import share its digest, even when a module exceeds its resource limits. A stage replay hashes the stage JSON only. Pin the atlas and mesh files separately. The external Blender route still reads the source for hashing after extraction. Keep sources and dependencies stable throughout a request. Each new request reads them afresh.

## Native Blender 4.5 source import

Use `--direct-blend` for uncompressed 64-bit little-endian Blender 4.5 scenes with static geometry and simple lighting. The default importer still launches Blender. The native path reads the saved source and its structure definitions directly, without invoking Blender or reusing an earlier stage.

```powershell
target/release/brc --input example.blend --direct-blend --relightable --frames 1:25:24 --name lights-high
target/release/brc --input example.blend --direct-blend --mobile --frames 1:25:24 --name lights-mobile
```

In the JSONL worker, set `direct_blend` to true on each Blender job. Use the same importer throughout the Blender portion of a batch. Omit `keep_blender`. The `profiles` object form decodes geometry and lights once, then builds an atlas for each profile. Array entries read independently. A mixed request can include `direct_glbs` as before. The manifest includes `direct_blend: true` when this importer was used. Replaying a stage uses the existing stage reader. Unchanged mesh samples can point to the same vertex buffer across multiple times.

Supported scenes have one local scene and view layer, visible static triangle or quad meshes with UVs, positive scales, XYZ Euler rotations and at most one material per mesh. Use the default material, constant non-node material or an unlinked, supported Principled surface. At least one material must be double-sided. Sun, point, spot and area lights can have keyed location and energy. Sample exact keys or explicitly linear segments. Omit `frames` to read the saved current frame.

Use Blender for modifiers, rigs, cloth, particles, parent or constraint evaluation, image textures, procedural shaders, baking and general animation. A rejected input returns exit 2. Retry without the direct flag and with a new run name. The reader limits input to 64 MiB, 1,024 objects, 256 lights, one million corners and two million vertices plus edges across instances. Shared light curves are sampled once per export with a total limit of one million keys. Numerical differences in lighting can change packet hashes. Compare a new asset family with Blender before using the direct route in production.

Run `python scripts/test_blend.py target/release/brc.exe` to generate independent test scenes and compare the two importers. Add `--stress` for 18 more scenes with rotated and scaled surfaces, or `--stress 42` to choose another seed. The test compares geometry, LODs, maps and preview pixels exactly and checks lamp parameters within floating point tolerance. Add `--rig runs/<name>-source/rig.blend` to check a relighting source.

Use `python scripts/relight.py build <name> --direct-blend --direct-glb` for a native lighting batch. This harness still uses Blender to author the test source and render independent Cycles references.

For shared native Blender profiles the compiler can pass the freshly written geometry, atlas and serialized metadata directly to the first two conversions. The buffers share a 4 MiB allowance. Once a profile exceeds the remaining allowance, it and all later profiles read the stage from disk. Each profile still writes a complete replayable stage. Nothing is retained between requests.

To check the retention limit directly, set `BRC_TEST_BLEND` to the path of `flat.blend` from the generated `runs/blend-<id>` directory of the import test above. Run `cargo test --release --locked retention_limit -- --ignored`. This checks how many profiles stay in memory and whether they share geometry.

## Output and batching

The worker and embedded JSON host also accept the array or object itself as the value of `batch`. Use the same job fields as in a batch file. This avoids creating a temporary request file. The CLI still takes a path. See the [agent protocol](agents.md#plan-a-build-and-limit-the-reply) for read-only planning and compact replies.

All batch forms validate job options before starting conversion. Filesystem failures can still leave partial runs. Use a separate `check` request for an early path check on large builds.

Full animation previews render the first pose and its LODs before processing later poses. Scenes with at least three samples and up to 16,384 packed vertices can render two later poses at a time on multiple threads. The compiler writes images in frame order. It reads calibrated sample offsets directly for these poses to save memory. If the second pose needs more than 32,768 translucent fragments, it restarts that pose serially and finishes the sequence one pose at a time. This scheduling limit leaves the per-frame limit of four million translucent fragments unchanged. The optimization affects preview generation only. Blender extraction, live playback and the game module are unchanged.

`--module-only` writes `Scene.rbxmx` and `manifest.json` for scene inputs. Blender still needs an intermediate stage. Full mode and module-only mode produce identical game modules for the same source, importer and profile. Module-only omits preview images and cannot accept `--reference`. Its visual gate stays null.

### Compare selected scene previews

After the `metal-full` example, run a fresh in-memory comparison in PowerShell 7.3 or later.

```powershell
target/release/brc --input .local/surfaces/CompareMetallic.glb --direct-glb --relightable --verdict-only --scene-views '{"1":"runs/metal-full/model/1.png","lod2":"runs/metal-full/model/lod2.png"}'
```

Only the selected previews are rendered. A scene verdict still compiles the requested geometry and LODs. It skips package and image encoding, produces no files, and returns a raw RGB digest per view. A passing result covers the requested CPU previews only. Use the [agent guide](agents.md#score-selected-scene-views-in-memory) for selectors, limits and batch recovery.

### Enforce module limits

Supply a JSON object with one or more nonnegative integer limits. For example, in PowerShell 7.3 or later a mobile build can use

```powershell
target/release/brc --input .local/surfaces/CompareMetallic.glb --direct-glb --mobile --module-only --name metal-budget --resource-limits '{"triangles":6000,"mesh_parts":12,"texture_rgba_bytes":1048576,"packet_bytes":2097152}'
```

These are illustrative project limits. Pick values from measurements on your target devices. The compiler tests them in order and includes equality in the allowed range.

| Limit | Measured cost |
|---|---|
| `triangles` | Maximum total triangle count across levels of detail, after the soft `budget` target |
| `mesh_parts` | Maximum mesh count for one level. Each part splits independently every 48,000 indices. See `resources.mesh_parts_by_lod` for each count. |
| `texture_rgba_bytes` | Total decoded RGBA8 bytes for emitted maps. A map reduced to one pixel costs four bytes. Fitted color maps stay full size. An omitted emissive mask costs zero. |
| `packet_bytes` | Serialized ASCII JSON bytes including Base64 and escaping, excluding XML, the player script and the manifest |

A failed limit stops that module before publication. Exit 1 leaves a manifest and any extraction stage, with no game module or Studio key. Both geometry limits are checked together. Later checks that were skipped have null actuals. If encoded textures alone meet or exceed the packet limit, the compiler adds their padded Base64 lengths to the serialized envelope to measure the exact packet without building the payload. A failed build consumes its run name. Invalid options return exit 2 before generation.

The counts describe one compiled asset. Device memory also depends on the runtime, concurrent mounts, texture allocation, LOD transitions and other content in the game. Validate on real clients before choosing a shipping policy.

Pass a UTF-8 JSON file to `--batch jobs.json` or send `{"batch":"jobs.json"}` to the worker. Use distinct names even on case-insensitive filesystems. Paths are relative to the compiler working directory. For example, save this array as `jobs.json`.

```json
[
  {"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"relightable":true,"name":"metal-desktop"},
  {"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"mobile":true,"name":"metal-mobile"}
]
```

An array runs independent jobs of one input kind.

- Up to 64 direct GLB jobs run in groups of two. Each reads and decodes its own source. Jobs in a pair may finish out of order. Paired GLB jobs use up to eight compute threads for the duration of the batch. The regular worker keeps its four-thread limit for other jobs.
- By default up to eight PBR `.blend` jobs use one background Blender process with auto-execution disabled. Omit `direct_glb`. Each job opens its file and evaluates its frames independently, including when both jobs name the same source. The first job's stage holds the shared request file and Blender log. The native route above omits the Blender process and log. Use separate jobs outside a batch for strict material audits, lighting fits or combined bakes.

The response contains `jobs` in request order and total `ms`. Use the outer duration for throughput. Each Blender job reports shared `batch_extract_ms` and its own Rust `elapsed_ms`, which includes stage loading. Never sum shared extraction times. A failed batch may leave partial directories. A worker response with exit 2 means the batch is invalid or could not complete. Exit 1 means a comparison failed or a module exceeded a requested resource limit.

## Evaluated mesh snapshots

For cloth, effects or any exporter producing one evaluated mesh file per pose, send an array of 1–64 jobs. The array can be inline as below, or the contents of a file passed to `--batch`. Each entry needs its own name and a `.json` or [`.brcmesh`](brcmesh.md) input. Both formats can occur in the same array. Supply an explicit PNG albedo for a UV mesh. Keep Blender and direct GLB jobs in separate requests.

```jsonl
{"batch":[{"name":"cloth-a","input":"fixtures/dropped/1.json"},{"name":"shoe-a","input":"fixtures/sneaker/1.json","albedo":"fixtures/sneaker/albedo.png"}],"brief":true}
```

Look for `evaluated_json` in the host's `batch_inputs`. As with standalone snapshots, each successful job writes a manifest, preview, packet and benchmark place. Results are ordered, with `scored:false` per job and a null batch gate. The snapshots remain independent. They do not form a single animated scene. Use the same source stability and fresh-name rules as for GLB builds.

The compiler publishes one pose at a time. While rendering the preview and writing its packet, it can read and decode the next pose on the existing worker pool. Keep source files stable until the request finishes. This can hold a second decoded mesh. Lookahead is limited to 2 MiB of JSON and an optional PNG up to 512 KiB and 512 × 512 pixels. These limits apply to input bytes. Decoded arrays can use more memory. Larger inputs still run through the regular path. A speculative read failure defers the job to its ordinary turn. Earlier outputs remain available on failure and later names stay unused.

For binary input, the equivalent lookahead threshold is 512 KiB. In a full export the compiler renders and encodes the preview while writing the packet and packaging the place. For a textured pose, it releases the geometry and texture before preparing the next pose while saving the preview and manifest. This keeps the two decoded textures from overlapping. A failed export can leave partial files including a place. Check for the completed manifest.

### Preview evaluated snapshots

Use `target/release/brc --input fixtures/dropped/1.json --preview-only --reference fixtures/dropped/1.png --name inspect-cloth` or `target/release/brc --batch jobs.json --preview-only`. The worker and embedded host accept the same mode on the outer request. Change names on each build.

```jsonl
{"preview_only":true,"input":"fixtures/dropped/1.json","reference":"fixtures/dropped/1.png","name":"cloth-check","brief":true}
{"preview_only":true,"batch":{"sequence":{"directory":"fixtures/sneaker","frames":[3,1,2],"prefix":"look","albedo":"fixtures/sneaker/albedo.png"}},"recover":true}
```

Use explicit `.json` or `.brcmesh` filenames in a snapshot batch. Standalone snapshot requests also accept extensionless JSON. Each successful preview-only job writes exactly `model/1.png` and `manifest.json`. Read `preview` and `preview_sha256` for the PNG path and encoded file digest. The renderer and sampling match a full snapshot export. This mode skips packet serialization and Studio packaging. Omit the option for a full export under a fresh name.

Use an array of jobs for per-frame `reference` paths. Preflight with `check:true` to validate paths and images without rendering. References must be visible 256 × 256 opaque RGB(A)8 PNGs without a transparency key. Execution reads them after rendering. The single-frame gate requires silhouette IoU ≥ 0.91 and normalized color error ≤ 0.06. It measures neither motion nor Studio rendering. Use the benchmark suite for those checks.

An unscored job has `scored:false` and no gate. The batch gate is true when all jobs were scored and passed, false if any missed, and null otherwise. Quality misses return exit 1 with results. Execution errors return exit 2. With `recover:true`, each completed preview has a compact result including its PNG path, hash and any quality verdict. Use `progress.failed.index` to resume.

Match the source camera filter with `--snapshot-samples 4` or `"snapshot_samples":4` when Blender rendered with four samples. The standalone default is 32. Four uses calibrated tap offsets. Higher values use the same converged Gaussian filter. This controls reconstruction, without changing geometry or packet bytes. All snapshot modes accept a batch default and per-job overrides. For the tracked fixtures, use the case's `samples` in `cases.json` or 4 when omitted. Set this before rendering based on the source settings.

### Score without saving files

Run `target/release/brc --input fixtures/dropped/1.json --reference fixtures/dropped/1.png --verdict-only`. This compiles and renders every requested pose from source, then compares it against its reference with the preview thresholds above. It skips PNG encoding, packet serialization, Studio packaging and all output files. No output directory needs to exist. Names identify jobs and can be reused across requests.

```json
{"batch":{"sequence":{"directory":"fixtures/dropped","frames":[1,8],"prefix":"trial","references":"fixtures/dropped"}},"verdict_only":true,"fail_fast":true,"brief":true}
```

Check for `snapshot_verdict_only`, `snapshot_fail_fast` and `sequence_references` in capabilities. Provide `reference` on each job or a sequence `references` directory containing `<frame>.png` files. Preview-only sequences also accept this directory. Put the delivery mode on the outer request. Choose only one mode. For arrays and sequences use 1–64 unique names within each batch. Standalone names are optional.

Each verdict includes the name, samples, comparison, gate and `rgb_sha256`, the SHA-256 digest of the 256 × 256 rendered RGB8 pixels in row order before PNG encoding. Full replies also include the input digest, texture dimensions and mesh counts. Use `brief:true` to skip those details. Request a preview under a fresh name to inspect an image.

Verdict batches report `selected`, `completed` and a zero-based `first_failure` or null. Use `--batch jobs.json --verdict-only --fail-fast` or the JSON example above to return exit 1 immediately after including the first failed comparison. All options are validated up front. Later source, texture and reference files stay unopened. Omit fail-fast for a complete pass or for preflight. With `recover:true`, an execution error returns exit 2 with compact completed verdicts, including earlier quality misses. Retry from `progress.failed.index` using the same IDs.

### Submit an evaluated sequence

When filenames are decimal frame numbers, use a single directory, name prefix and ordered frame list. This works with a batch file on the CLI or inline on the worker and embedded host. Supply an explicit albedo path when needed. Paths are relative to the compiler working directory.

The sequence field `format` defaults to `"json"`. Set it to `"brcmesh"` for numbered binary files.

```jsonl
{"batch":{"sequence":{"directory":"fixtures/sneaker","frames":[3,1,2],"prefix":"shoe","albedo":"fixtures/sneaker/albedo.png"}},"check":true}
{"batch":{"sequence":{"directory":"fixtures/sneaker","frames":[3,1,2],"prefix":"shoe","albedo":"fixtures/sneaker/albedo.png"}},"recover":true,"brief":true}
```

The first request checks the paths without creating output. The second converts `3.json`, `1.json` and `2.json` into `runs/shoe-3`, `runs/shoe-1` and `runs/shoe-2` in that order. Use 1–64 unique nonnegative 32-bit integers. The prefix accepts letters, digits, hyphens and underscores. Keep scene profiles and direct GLBs in separate requests. For padded filenames or per-frame textures, use the job array instead.

### Recover after an execution failure

Check `snapshot_sequence` and `snapshot_recovery` in the capabilities reply. The worker and embedded host accept `recover:true` on the outer request for an evaluated batch build, including arrays. On a runtime failure the reply retains `exit:2` and the error message. The additional `progress` object records the total, ordered completed outputs with their `evidence` and `studio_key`, the failed job's zero-based index, name and input, and the next unused job index or null. Invalid requests rejected before execution have no progress report.

Keep the completed outputs. Correct the failed input, then retry from `progress.failed.index` using a fresh name or sequence prefix. Retrying from `progress.next` skips the failed job. A failed job can leave partial files. No output is reserved for later jobs, and the compiler never resumes or overwrites a run automatically.

## Paired static GLB profiles

When two full exports must keep their source alive for additional profiles, they run in sequence to limit peak memory. Each render still uses parallel bands. Module-only pairs can build concurrently.

For desktop and mobile versions of the same static object, put the array under `direct_glbs` in a batch file. This form works both with `--batch` and the worker.

```json
{
  "direct_glbs": [
    {"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"relightable":true,"name":"metal-high"},
    {"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"mobile":true,"name":"metal-low"},
    {"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"relightable":true,"atlas_size":256,"lods":2,"budget":4000,"name":"metal-medium"},
    {"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"mobile":true,"atlas_size":128,"budget":2000,"name":"metal-small"}
  ]
}
```

Jobs run in pairs, entries 1–2, 3–4 and so on. Consecutive pairs with the exact same input path share one geometry and image decode. The four profiles above use one decode. Each job still paints its own atlas and builds its own LODs, packet and module. An odd last job can share the preceding matching pair's source when its path is identical. A pair with different paths reads each input independently and breaks the group. These rules also apply to `direct_glbs` in a mixed batch. A plain export array retains independent reads.

Keep sources, external textures and references stable throughout the request. The compiler can begin decoding the next source once one job finishes. It returns results in request order and releases shared data at the group boundary. A new request reads the inputs again. Measure total batch time because per-job times can overlap and later jobs can inherit a decoded source. The `shared_evaluation` response field refers to Blender only.

## Multiple profiles from one Blender evaluation

When desktop and mobile should share the same simulation, save the following object as `profiles.json` and run `target/release/brc --batch profiles.json`. Replace the input with a local Blender file. The same file works with the worker's `batch` field.

```json
{
  "profiles": [
    {"input":"cape.blend","frames":"1:24:2","relightable":true,"name":"cape-desktop"},
    {"input":"cape.blend","frames":"1:24:2","mobile":true,"name":"cape-mobile"}
  ]
}
```

Provide two to eight Blender jobs with exactly matching `input`, `frames` and `clip` values. If you omit the frame range or clip, omit it from every profile. Use unique output names. Each profile may specify its own atlas resolution, triangle budget, LODs, reference and output mode subject to the normal validation rules.

Blender loads the source once per request and samples the animation, cloth, particles and lights once. It writes the resulting vertices to each stage as it evaluates the scene. Each profile builds its own atlas at its requested resolution, including any required Cycles bakes. The compiler builds independent packets and modules. The batch response sets `shared_evaluation` to true for this form and false for arrays. No evaluation carries across requests. The direct lighting benchmark uses this form for its paired Blender rig.

### Run static GLBs during extraction

If a build also needs static GLBs, include a `direct_glbs` array alongside `profiles`. For example, save this as `mixed.json` and run `target/release/brc --batch mixed.json`.

```json
{
  "profiles": [
    {"input":"cape.blend","frames":"1:24:2","relightable":true,"name":"cloth-high"},
    {"input":"cape.blend","frames":"1:24:2","mobile":true,"name":"cloth-low"}
  ],
  "direct_glbs": [
    {"input":"clasp.glb","direct_glb":true,"name":"clasp-high"},
    {"input":"clasp.glb","direct_glb":true,"mobile":true,"name":"clasp-low"}
  ]
}
```

Use at most 64 total jobs with unique names across both lists. Direct jobs must meet the static GLB restrictions. All inputs and references must already exist. The pairing rules above apply to `direct_glbs`. Blender extraction overlaps the direct conversions. Once both finish, Rust compiles the Blender stages. At most two Rust conversions run concurrently. Results list profiles first, then direct jobs, in their original order. Both branches finish before an error returns. A runtime failure in either branch can leave outputs from the other branch. Always use new names when retrying. The relighting harness uses this form with `--direct-glb`.

## Repeated headless Blender requests

Blender already runs in background mode. To keep it running between PBR `.blend` batches, start `target/release/brc --worker` from the repository root and send one JSON object per line. Wait for the response before sending the next line.

```jsonl
{"batch":"first-pair.json","keep_blender":true}
{"batch":"second-pair.json","keep_blender":true}
```

Each file contains a job array or a profiles object. A single job in an array works too. Give each job a new directory name. The same top-level option works with individual [Blender fits](agents.md#repeat-blender-fits). A plain batch keeps its normal one-process-per-batch behavior.

The first request starts Blender. Every request reopens its sources with scripts disabled, evaluates the requested frames and writes a new stage. A failed extraction discards the child and returns an error. Read the first job's `stage/blender.log` and use new job names for any retry. Closing worker stdin stops Blender and releases the last open scene. While idle it retains that scene in memory. Prefer short-lived workers when memory is constrained.

For timing, record a cold run from process launch through exit. For a ready Blender run report the initialization request separately and time each subsequent complete conversion. Do not subtract a typical startup duration from a wall-clock sample.

## Checks

Prepare the pinned [surface inputs](relighting.md), then run the checks below. The relighting builder still uses Blender to produce independent reference images. Its direct mode compiles the desktop and mobile requests together.

```powershell
python scripts/test_direct.py target/release/brc.exe
python scripts/relight.py build native-check --direct-glb
python scripts/test_relight.py native-check --check-batch
```

For existing [holdout](scenes.md) reference sets add `--direct-glb` to `scripts/score_holdout.py`. This reimports the original GLBs at the oracle's 128 px atlas size. The default scorer reads prepared stages. Run the development split first. Only the coordinator runs the complete private split. A repeated split is a regression check. This gate evaluates the first unlit view and silhouette. Use Studio separately for lighting and Play measurements.

For mixed libraries, use `--hybrid` instead. This explicit scorer option retries a worker conversion error (exit 2) once by importing the original GLB through Blender. The report counts those attempts as `blender_retries`. A failed visual comparison (exit 1) is final. No result or stage from an earlier conversion supplies the retry. Report hybrid coverage separately from direct import coverage.
