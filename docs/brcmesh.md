# Send evaluated Blender poses to Rust

Use this route when an agent already has evaluated geometry or needs individual snapshots of a moving mesh. By default each pose produces a preview, a packet, an unpublished benchmark place and a manifest. For quick visual checks, [preview only](generation.md#preview-evaluated-snapshots) writes just the PNG and manifest and accepts an optional scoring reference. For a playable animation, shader conversion or an insertable game module, use [scene import](generation.md).

## Try a complete export

From a built checkout, set `BLENDER` to the Blender 4.5 executable. The following PowerShell example uses the factory cube and writes a new export directory plus three runs. Choose a fresh directory and prefix on each attempt.

```powershell
& $env:BLENDER -b --factory-startup --disable-autoexec --python-exit-code 1 -P blender/brcmesh.py -- --object Cube --prefix demo --out .local/demo --frames 1 3 5 --palette '[[1,1,1]]'
if ($LASTEXITCODE -ne 0) { throw "Blender export failed" }
target/release/brc --batch .local/demo/batch.json
```

For your own file, insert the path to the saved `.blend` after `--disable-autoexec` and before `--python-exit-code`. Select one mesh by name in the active view layer. Use `--palette` with linear RGB triples in material-slot order or `--albedo path/to/image.png` with one RGB(A)8 image and the active UV layer. The albedo is supplied separately and used for every face. The exporter samples the evaluated viewport mesh and its world transform at each requested frame. Bake time-dependent simulations first if they require earlier frames.

The camera sits at (0, −distance, 0), looks along +Y and uses +Z as up. Defaults are `--distance 8 --fov 36` in scene units and degrees. Frame the object before exporting. This helper does not evaluate Blender shaders, import scene lights, auto-fit geometry or use the scene camera. It supports 1–64 unique nonnegative Blender frames. The output `batch.json` contains absolute paths and is written only after all poses succeed. On failure check the exit code and use a new directory for the retry.

## Run from an agent

Check the host's capabilities for `brcmesh.version` equal to 1. Send each line as one request to `brc --worker` or to the embedded host. These examples use the export above. Use fresh run names if you have already built it.

```jsonl
{"batch":{"sequence":{"directory":".local/demo","format":"brcmesh","frames":[1,3,5],"prefix":"inspect"}},"check":true}
{"batch":{"sequence":{"directory":".local/demo","format":"brcmesh","frames":[1,3,5],"prefix":"inspect"}},"brief":true,"recover":true}
{"input":".local/demo/1.brcmesh","name":"detail"}
```

A batch path such as `{"batch":".local/demo/batch.json","recover":true}` uses the prefix in that file. Arrays may mix JSON and binary snapshots. Preflight checks options, paths, size and external images. Decoding validates the file contents during conversion. See [recovery and partial results](generation.md#recover-after-an-execution-failure). Results are unscored. Compare `packet_sha256` for equivalent geometry. The source hash identifies the exact input bytes and changes when encoding changes.

## Write from a custom exporter

Add this checkout's `blender` folder to the Python module search path. The writer needs NumPy, included in Blender. Pass the same evaluated source dictionary as for JSON, or supply NumPy arrays. This example collects two objects with the same one-entry material palette.

```python
import bpy
import brcmesh

deps = bpy.context.evaluated_depsgraph_get()
meshes = [brcmesh.extract(bpy.context.view_layer.objects[name], deps, [[0.6, 0.3, 0.2]])
          for name in ("Hat", "Coat")]
brcmesh.write("outfit.brcmesh", dict(meshes=meshes, lights=[], fov=36, distance=8))
```

Use `textured=True` to include the active UVs. Triangles retain their material indices even with a texture. Supply palette entries for every referenced index. The writer requires a new file. Using a fresh export path avoids stale artifacts. Generating binary directly from arrays avoids constructing Python lists and decimal JSON. Transcoding existing JSON costs an extra parse and write.

## BRCMESH1 wire format

All words are little endian. Fields are tightly packed in order without alignment padding. Use finite IEEE 754 binary32 floats and unsigned 32-bit counts and indices. The total file limit is 64 MiB with at most 65,536 meshes and 65,536 lights. The Rust reader checks array sizes before allocating and rejects trailing data.

| Section | Contents |
|---|---|
| Header | Eight ASCII bytes `BRCMESH1`, two floats for FOV and distance, two counts for meshes and lights |
| Lights | Eight floats per light in order x, y, z, energy, size, red, green, blue. Missing or null color is encoded as white. |
| Mesh header | Four counts for vertices, triangles, palette entries and UV triangles |
| Vertices | Three world-space floats per vertex |
| Triangles | Three zero-based mesh-local vertex indices and a zero-based palette index |
| Palette | Three linear RGB floats per entry |
| UVs | Zero rows or one row of six floats per triangle in corner order, using Blender UV orientation |

Repeat from the mesh header for each mesh. The compiler performs axis and V-coordinate conversion. Input must have at least one face, a valid camera and geometry in front of it. Keep inputs stable throughout the request. A byte limit bounds source size only. Decoded memory and lighting work also depend on mesh and lamp counts.

## Verify the producer and transports

```powershell
cargo build --release --locked --bin brc --example brc_host
& $env:BLENDER -b --factory-startup --disable-autoexec --python-exit-code 1 -P scripts/test_brcmesh.py -- target/release/brc.exe
python scripts/test_agent.py target/release/brc.exe target/release/examples/brc_host.dll
```
