# Diagnose and repair a trusted asset

Start with `brc doctor --json` and `brc inspect prop.glb --json`. A successful inspection can include findings. Read the `issues` list and its `action` strings. If the GLB needs a supported geometry repair, keep a copy of the input, choose an unused output name beside it and run this sequence.

```sh
brc repair prop.glb --output prop-fixed.glb --json
brc fit prop-fixed.glb --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --json > fit.json
brc explain fit.json --json
```

Choose the game's actual limits. After a successful scored fit, pass the path in `result.selected.module` to `brc verify`. If a trusted build system has recorded the module SHA-256, add `--sha256` with that digest. Verify appearance independently and test mounting in a client. For a fit failure, use the explanations to choose the next source edit. Keep the requested limits.

## Worker and MCP

These requests work as single JSON objects on stdin with `brc --json -`, or as one request per line through `brc --worker`. MCP tools have the same arguments with the `op` field removed, for example `brc_inspect` takes `{"input":"prop.glb"}`. Within MCP, use relative paths inside the trusted root and avoid symlinks. Keep inputs stable throughout a request.

```jsonl
{"op":"doctor"}
{"op":"inspect","input":"prop.glb"}
{"op":"repair","input":"prop.glb","output":"prop-fixed.glb"}
{"op":"explain","input":"fit.json"}
{"op":"verify","input":"Scene.rbxmx"}
{"op":"compare","input":"reference.png","other":"candidate.png"}
```

Exit 0 means the operation completed and any requested gate passed. Exit 1 indicates a failed doctor check, a comparison miss or a whole-file digest mismatch. Exit 2 indicates invalid data, unsupported repair, a path problem or another execution error. An explanation's `reported_gate` describes its input. The explanation operation itself does not rerun or certify that fit.

## What each operation measures

- **doctor** reports platform, architecture and the state of `runs` without writing files. A blocked, redirected or inaccessible `runs` fails the check. See `runs_advice`. Blender is optional for native GLBs. Doctor checks for the kit's bridge files and looks for an executable without starting it or confirming its version.
- **`brc doctor --probe --json`** additionally generates a triangle GLB in a fresh system temporary directory, runs the installed compiler with `optimize --target roblox-mobile --format module`, verifies the selected module and removes the directory. This offline CLI-only check needs no external model or development tools. See `result.probe` for costs, verification, elapsed milliseconds or failure advice. A failed probe or cleanup returns exit 1. Neither mode tests writes to project `runs`, applies the project's `brc.json` or runs Studio.
- **inspect** measures stored triangle geometry, counts its instances in the default or first scene, checks indices and reports indexed edge counts. `triangles` counts triangle draws including instancing. `stored_triangles` and `vertices` count each stored triangle primitive once, including inactive meshes. Non-triangle primitives raise findings and contribute no triangles. Boundary edges can be UV seams. Non-manifold counts flag indexed edges shared by more than two faces within one primitive. No watertightness or full importer verdict is implied.
- **inspect** also scans every image declaration. `textures.rgba_bytes` estimates one full RGBA8 copy per source image excluding mipmaps and runtime overhead. Missing or unsupported headers leave it null. `known_rgba_bytes` counts the readable subset. `duplicate_image` counts byte-identical duplicates. The scan reads PNG and JPEG headers without decoding all pixels. `source_sha256` covers the GLB bytes only. External files can change separately.
- **repair** edits static triangle primitives with POSITION and optional NORMAL, TANGENT and TEXCOORD_0. It drops exact zero-area faces, removes unreferenced vertices, combines bit-identical vertex tuples, normalizes invalid normals when possible and supplies geometric face normals when missing or unusable. UV, tangent and normal splits remain distinct. Existing tangents require valid authored normals. Welding can alter topology, and flat normals can change shading. Check the output. The original buffer stays intact to preserve unrelated bindings, so the rewritten source can grow. Use the resulting module's costs to judge a fit.
- **explain** reads a saved fit, directory report, scene manifest or error envelope. For a folder, check each asset and the shared limits. An earlier overrun can explain a retry even when the final measurements pass. It summarizes violation counts across attempted candidates and separates failed silhouette and color checks. Where a geometric coverage measurement is available, a lit IoU miss adds either `lit_mask_difference` for sufficient geometric overlap or `coverage_loss` for low geometric overlap. These hints do not change the visual verdict. A selected candidate can have earlier failed attempts. For refusals, `failures` cites measured examples from the original candidates. The command reads only the given report and never executes saved [recovery requests](fit-glb.md#if-nothing-fits).
- **verify** checks a BRC [static GLB](fit-glb.md#export-a-static-glb) for valid geometry, indices, embedded PNGs, material bindings and optional whole-file SHA-256. It accepts the BRC export layout only. Use `inspect` on external GLBs.
- For a local `Scene.rbxmx`, including packed scenes, **verify** reads the module. It checks the current compiler's exact player source and XML framing, chunk order, packet SHA-256, core mesh and map lengths and indices, and reports LOD costs. The optional expected hash covers the complete module file. A successful structural check alone cannot establish provenance, safety of arbitrary files, animation correctness or device compatibility. Only process trusted inputs. No Luau is executed. A re-saved Studio export or a player from a different build may fail the exact-byte check.
- **compare** scores two aligned, opaque 256 × 256 RGB(A)8 PNGs on black. The first file is the reference. Blank references are invalid. An empty candidate can fail normally. The standard scene criteria are IoU ≥ 0.95 and foreground color error ≤ 0.06. The metric detects foreground by brightness, so inspect dark materials separately. The source checkout includes additional measurements in `docs/production-results.md`.
- **compare with --out** is a [CLI-only review of two static GLBs](asset-report.md#compare-two-glb-files). It writes five matched views and keeps the original PNG operation unchanged for JSON Lines and MCP.

For export planning, `static_glb` reports a `candidate` for static GLB, `blocked` when a module may handle the material, or `unsupported` when the direct path needs attention. Check `blockers` and `action`. `cost_drivers` identifies the largest mesh by triangles across active instances and the largest bound image by estimated RGBA bytes. These hints cannot certify decoding, quality or fit.

## Guardrails

`repairable` means at least one supported geometry edit is available with no known structural blocker. Check `after.issues` after repair. Missing textures, missing UV unwraps, invalid transforms and non-manifold surfaces require source work. The tool refuses animated data, morph targets, non-triangle topology, fully degenerate primitives and repairs requiring edits to extra vertex channels or primitive extensions. It returns an error when no repair is needed. It validates the repaired bytes before opening a fresh output file and never overwrites an existing destination.

Inspection and repair currently accept binary glTF 2.0 with one embedded buffer, dense accessors and no trailing data. The file cap is 256 MiB with an 8 MiB JSON chunk, four million vertices and nine million triangle indices. External image files must stay under the GLB directory, up to 64 MiB apiece. The image scan checks up to 2,048 declarations and 512 MiB in total. Module verification accepts up to 128 MiB. Explanation reports are capped at 8 MiB.

From a checkout, run `python -B scripts/test_automation.py target/release/brc` with a current release build. Append `.exe` on Windows. The offline checks exercise CLI, worker and MCP operations, including malformed inputs, XML chunk and digest mismatches, output protection, deterministic repair and recovery.

## Verify a manifest

For external image problems, inspect `textures.external_failures` for the zero-based image index, relative URI and failure code.

For one exported GLB or module use `brc verify`. For a manifest use `brc handoff approved.json --json`.
Add `--verdicts-out report.json` to save the SKU verdict map without a conversion script.
The report must be a new workspace-relative JSON file. It cannot be combined with staging.
Omit both output options for a read-only audit.

MCP `brc_handoff` and JSON `{"op":"handoff","manifest":"approved.json"}` accept the same options. For example, audit with
`{"manifest":"approved.json","verdicts_out":"report.json"}` or recover with
`{"manifest":"approved.json","search":["warehouse","returns"],"stage":"shipment"}`.
Use arrays for `search`, `exclude` and `revoke`.
The manifest is a trusted list of approved whole-file hashes, not a signature verifier.
Use workspace-relative .glb or .rbxmx paths and unique alphanumeric SKU names with hyphens or underscores.

```json
{"lamp":{"path":"warehouse/lamp.rbxmx","sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"}}
```

Read `result.verdicts` for each SKU and `result.items` for evidence. Missing, inaccessible, invalid
(`corrupt`) and structurally valid but mismatched (`swapped`) files are distinct.
Add `--against old.json` (MCP `against`) for `result.manifest_changes`. It groups IDs as `added`, `changed`, `unchanged` and `removed` by expected format and hash. Moving a file alone leaves its ID unchanged if the manifest key stays the same. BRC reads only the old manifest, then checks the current files normally. Reimport added or changed GLBs with an `ok` verdict. Review removals yourself. The comparison never deletes assets.

Exit 1 reports incomplete delivery or an audit miss. Inspect each item even on exit 1.

```sh
brc handoff approved.json --search warehouse --search returns --json
brc handoff approved.json --search warehouse --search returns --stage shipment --json
```

Search uses only the named directories recursively and matches .glb and .rbxmx files by format and digest.
It skips redirected entries. Use a trusted workspace without concurrent writers.
`--stage` copies verified files to a top-level directory as SKU.glb or SKU.rbxmx,
rechecks each copy and refuses mismatches or a second format for the same SKU. It leaves unrelated files intact.
Use `--exclude SKU` or `--revoke SHA256` repeatedly as needed. If a revoked SKU's
destination already exists under `--stage`, the gate fails with `revoked_staged`.
Inspect and remove the file manually. BRC leaves it untouched. `--deduplicate` keeps
the first passing SKU per format and digest in lexical order. Use `--glb-bytes` to cap
GLB files. For modules, `--packet-bytes` caps the encoded packet and `--module-bytes` caps the complete file.
