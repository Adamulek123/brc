# Compiling a scene

Use `brc timeline shot.blend --json` or MCP `brc_timeline` for the saved frame, range, step and effective FPS. This opens a trusted file with automatic scripts disabled. Use `result.export.all_frames` for the whole range at step 1. It is null when the range cannot fit a single export. Each export supports up to 600 samples.

`brc --input shot.blend --frames 1:25:3 --name cut --json` preserves the source rate automatically. The step controls sampling. At 24 FPS this cut has nine samples spanning one second. Optional `--fps 24` checks the native rate during export and fails on a mismatch. It never retimes the clip.

After export, `brc verify Scene.rbxmx --json` reports the actual sample frames and elapsed seconds from first to last. `sampled_poses` compares packed positions and normals between adjacent samples and reports the largest endpoint position difference in model units. Skinning, simulation and in-engine playback need separate checks.

Run from the compiler repository root with Rust, a C++ toolchain for meshoptimizer and Blender 4.5 LTS. The Python tests and Studio ingestion also use Pillow. The only required source for an ordinary import is a trusted .blend, .glb or .gltf with its external buffers and textures. The importer starts factory Blender with automatic script execution disabled. Treat models as trusted local input since file import and external asset resolution still happen in Blender.

```powershell
cargo build --release --locked
$env:BLENDER = (Get-ChildItem "$env:LOCALAPPDATA/Programs/Blender Foundation/*4.5*/blender.exe" | Select-Object -First 1).FullName
target/release/brc --input models/chair.glb --name chair --budget 18000 --atlas-size 512 --lods 3
target/release/brc --input models/drape.blend --frames 1:48:2 --name motion
python scripts/test_scene.py target/release/brc.exe
```

The scene test removes its temporary outputs on success or failure. Add `--keep-runs` to retain the named runs for Studio inspection.

All names must be fresh. The worker accepts the same options in snake_case. A single import returns the manifest as JSON. The default frame is the scene's current frame. The range is inclusive with positive step and at most 600 samples. Simulation evaluation advances through intervening frames even when exporting a sparse range. For one armature with a single-slot action use `--clip Walk`, for example. Discover action names in `clips`. The active action or NLA stack otherwise controls each animated object.

## Reading the result

- `runs/<name>/manifest.json` includes the source file digest, Studio key, costs, issues, frame times and any comparison. The input digest covers the main file. The Studio key covers the actual compiled packet, including sampled dependencies. Use the same Blender installation and dependencies to reproduce it.
- `model/1.json` is the complete version 1 scene. Each part uses zero-based triangle indices into UV and pose arrays shared by all levels. Pose keys are one-based for Luau. Each base64 vertex record contains six signed little-endian 16-bit integers. Divide position by 16383 and normal by 32767. All objects share a center and scale across the clip. The importer rotates the Blender world for a three-quarter view and maps Z-up to Y-up. The longest side spans 3.65 studs. Keep the .blend for original units and hierarchy.
- `model/1.png` and subsequent numbered previews show approximate directional lighting. `lod1.png` is the first reduced preview. `unlit.png` is the first-frame base color. The simulator plays back the same quantized data as Studio. Studio uses native SurfaceAppearance and the editor's lighting, so highlights can differ.
- Inspect ColorMap, NormalMap, MetalnessMap and RoughnessMap PNGs under `model`. Atlases use padded tiles, sRGB color, linear data channels, and alpha in ColorMap. Uniform channels take one texel in the player. The atlas side must be a power of two from 32 to 1024. Increase resolution for many materials or repeated detail.
- A soft finest-level budget from 16 to 2,000,000 triangles is shared proportionally. Small components keep a minimum allocation. Levels 1 through 5 halve the target each step. Simplification considers normals and UVs, retries split normals with seam protection and reorders indices for locality. Hard boundaries can keep a level over budget. Check `budget_limited` and the actual counts. Studio chunks parts at 16,000 faces.
- `stage/blender.log` records extraction failures. `stage/scene.brcstage` and its sibling binary files form an internal snapshot. Recompile it with `--input` for fast Rust iterations. Regenerate the entire stage after importer, frame, material or atlas changes. This intermediate format can change between revisions.

For animated cloth, inspect seams across the full frame range. Compare packet bytes and retained pins at each level, then test wind response and pin drift in Studio. A matching first frame cannot establish motion parity.

## Visual diagnostics

Pass `--reference expected.png` for a 256×256 opaque RGB(A) unlit image in the same camera. The reference is used only for scoring. The compiler can read it while writing the packet and module. Keep it unchanged until the command finishes. The gate requires silhouette IoU of at least 0.95 and normalized foreground color error at most 0.06. A failed gate returns 1. Invalid evidence returns 2. Without a reference, `gate_passed` is null. A successful import alone makes no quality claim.

Read `comparison.regions` for the twelve highest total absolute RGB errors over 16×16 cells, with peak pixel and visible part, object, material and compiled triangle where available. A missing surface may have no target. Inspect `model/difference.png` for the reference, prediction and amplified error. Source degeneracies use a separate material-local source triangle index. Review `cycles_bake`, `generated_uv`, `tiled_uv`, `reverse_view` and `paired_faces` as conversion decisions. Investigate `uv_clamped`, `unsupported_*`, `fallback_surface` and `budget_limited` before release.

## Local Studio player

Use [managed Edit-mode validation](studio.md) with the generated `Benchmark.rbxlx`. The module is inert at load. Only invoke it inside the owned local place. In the following example replace the key with the exact `studio_key` from the manifest.

```lua
local scene = require(game.ReplicatedStorage.Benchmark)
scene("model/1-<digest>", 1)
scene("play", 1)
scene("stop")
scene("seek", 0.125)
-- For an armature, use a key from the packet's bones table.
local worldTransform = scene("joint", "root/b_Head_05")
scene("clear")
```

Mount again with level 2 or 3 for lower detail. Playback interpolates adjacent sampled positions and normals on the same EditableMesh. Static poses share storage. A pool of sphere parts follows live emitter IDs. Bone queries return interpolated CFrames in the inspection scene. Capture the initial pose through the managed wrapper. Save additional intermediate samples separately with their time and level.

### Uniform transparency

Studio Edit can render fractional ColorMap alpha as a cutout. When the color map is a single texel with alpha 1–254, the Scene and [Pack](pack.md#mount-from-a-localscript) players upload its RGB with alpha 255 and set `MeshPart.Transparency` to `1 − alpha / 255`. Preserve that value if adding a fade. Rebuild existing modules to pick up the embedded player. Packet bytes stay unchanged.

Fully transparent and opaque texels, larger maps and camera-dependent fitted lighting keep their existing behavior. Inspect mixed-opacity textures and overlapping surfaces against both light and dark backgrounds. Part transparency cannot reproduce colored transmission or refraction.

## Development and held-out evaluation

The pinned CC0 source packs are Kenney's [Furniture Kit](https://kenney.nl/assets/furniture-kit), [Food Kit](https://kenney.nl/assets/food-kit) and [Nature Kit](https://kenney.nl/assets/nature-kit). The download script verifies archive SHA-256 values and the included license notices. It preserves the Food Kit's external palette. Keep downloads, the local random split key, assignments and render artifacts outside Git.

```powershell
python scripts/holdout.py prepare
python scripts/holdout.py development --name quick --limit 6
python scripts/score_holdout.py development quick quick-check
python scripts/holdout.py development --name dev
python scripts/score_holdout.py development dev dev-check
python scripts/holdout.py private --name validation
python scripts/score_holdout.py private validation validation-check
```

The seeded split orders distinct source hashes by HMAC. There are 60 development models and 609 private models. The private command requires a complete batch and emits aggregate metrics in `runs/<prefix>/summary.json`. Individual case outputs stay under `results/<prefix>/runs/` in the prepared local source directory. The split is local workflow isolation. Agents with filesystem access can read individual artifacts. For strict blind review run private jobs on a separate coordinator checkout with its own key and expose only summaries. Repeated evaluation on one split reduces its value as an independent test.

The batch runs one Blender process, resets between imports, and renders the original unsimplified surface with Cycles. Reference and prediction share framing and source evaluation. Cycles uses emission for base color and transparent mixes for alpha. The reference explicitly culls backfaces because emission ignores the viewport flag. Coincident reversed sheets receive one shading surface per side. The Rust rasterizer separately applies winding and the project's calibrated camera offsets. The scorer verifies source assignment and stage, atlas and reference digests before each worker request. It records all missing and failed cases. Timings reported by the scorer exclude Blender generation.

## Scope of version 1 with runtime extensions

- Principled, diffuse and emission surfaces have direct translations. Unsupported upstream inputs can use Cycles baking at the first pose. Layered BSDFs, transmission, sheen, coat, animated textures and procedural graphs with overlapping UVs may lose detail. The preview uses approximate lighting and nearest atlas sampling. Use [static combined lighting](runtime.md) to capture the source scene's light and world contribution.
- Mesh visibility and UVs use the first requested pose. Check `unsupported_animated_visibility` and `unsupported_animated_uv` for the first sampled change per object. Export separate snapshots to preserve those changes.
- Evaluated meshes, text and curves are flattened into parts. Dynamic topology, hair, volumes, geometry-node instances, particle materials and instanced particle geometry are outside the playback format. Legacy emitters provide position and size. Playback interpolates samples and loops at the last sample. A large clip can exceed Studio's memory budget. Reduce samples, atlas size or triangle targets when necessary.
- The corpus checks the first unlit view of each asset. See the [runtime guide](runtime.md) for the separate shader, native rigging, live cloth and game module tests. Keep these results separate from the pinned benchmark.
