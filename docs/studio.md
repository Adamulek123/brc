# Real Studio validation

Use only a new local, unpublished Benchmark.rbxlx, in Edit mode. Leave unrelated sessions alone. The Studio operator lists instances, identifies the exact owned session and loads applicable MCP guidance for import and evidence. Do not start a playtest. No uploads, plugin installation or server required.

1. From the repository run `pwsh -File scripts/check.ps1 -All -Name candidate`. Use a unique name. For a shorter queue pass `-Only drape` instead of `-All`. The output is a local place containing an inert ModuleScript and one indexed mesh packet per frame.
2. Open that run's Benchmark.rbxlx in an empty Studio instance. Use open_place with the absolute file_path when an empty instance is available. Verify the returned studio_id, local file and Edit mode. The packet names include SHA-256 digests. Leave the camera, viewport and lighting alone. Keep editor overlays outside the central square.
3. In an agent environment with Studio MCP and functions.exec, inspect scripts/studio-capture.js and run its async expression with the owned studio_id. This example assumes the tool workspace is C:/rouglike. For a tool rooted in this repository set root to the empty string and adjust the read path. Use only a reviewed local script.

```js
const source = await tools.exec_command({cmd:"Get-Content -Raw blender-roblox-compiler/scripts/studio-capture.js"})
const capture = eval(source.output)
text(await capture({studio_id: ownedId, root:"blender-roblox-compiler", run:"candidate"}))
```

The adapter selects each exact packet through require, checks the acknowledgment, waits briefly for rendering and stores the original MCP bytes as base64. It accepts an optional case ID in `only`. Keep one operator per place. Use different run folders for retries. A stale or obstructed capture is invalid evidence. If tool output is truncated for a large corpus, generate smaller shards.

4. In the repository convert the raw JPEG or PNG captures using Python with Pillow, then use Rust to score the same selection.

```powershell
python scripts/ingest.py runs/candidate
target/release/brc --all --captures runs/candidate/captures --name measured
python scripts/review.py runs/measured
```

The ingestion tool checks the original packet digest. The scorer reconstructs the packet from current sources and requires its corresponding image. A missing capture raises an error. The digest ties the filename to the packet, not to the Studio version or Luau code. Always recapture after a Studio adapter change. Record the commit and capture environment. The measured run reports comparison time separately from the external capture phase.

5. Inspect the saved images before accepting a result. Verify that only the central square is scored, no editor overlays cover it, movement is visible, and the intended object is present. Save only the owned disposable local place if needed to close it. Close it once the bytes are verified. Regenerate a fresh place on the next run.

The Studio baseline used a 2314×962 editor viewport returned as a 1920×798 MCP JPEG. Appearance can change across graphics settings. The black backdrop, full ambient and disabled environment contribution isolate geometry and baked colors. If a reopened editor returns a uniform viewport, keep that failed attempt separate and launch the generated place in a fresh local Studio process. Always inspect the new viewport.

## What goes into the comparison

- The packet preserves RGB face colors and per-corner texture coordinates. Rust flips the V axis and interpolates UVs with perspective correction. Studio assigns corner UVs to EditableMesh and writes an opaque RGBA buffer into EditableImage. The local place splits the JSON across small StringValues and joins them at load time.
- Rust integrates 96 samples of each origin-facing disk light at each triangle center, with incidence, emitter foreshortening, inverse square falloff and shadow rays against a triangle hierarchy. Both backends receive the resulting face color. Halo and cluster use two moving colored disks, direct diffuse light and zero indirect bounces. The transfer omits interreflection and runtime relighting.
- The original references used just four camera samples. Regular grid sampling produced false edge disagreements on tiny particles. The separate blender/camera.py scene renders only window coordinates on a plane, one sample at a time. camera/cycles4.bin stores four signed XY offsets per pixel in units of 1/84 pixel. The same offsets are used to downsample every four-sample scene in both backends. They are fixed for the benchmark version, resolution and seed. The calibration sees no fixture data.
- For the new 32- and 48-sample scenes both backends use a Gaussian reconstruction kernel with a 0.395-pixel standard deviation. The CPU rasterizer renders at 1024×1024 before resolving to 256×256. Studio uses the native captured viewport. The square is always centered. There is no per-object alignment, exposure fit, reference substitution or change to the scoring thresholds. Recalibrate separately when changing Blender sampling settings.
- Inspect all three panels before approving a change. The difference panel multiplies the absolute error by four. The portable viewer steps through sparse sample times at a fixed interval. It cannot establish interpolation quality between samples.
