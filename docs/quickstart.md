# Optimize and verify your first prop

Start with a trusted, opaque static GLB. The [Windows x64 kit](distribution.md#windows-x64) and [Linux x64 test kit](distribution.md#linux-x64-test-kit) handle it without Blender or admin rights. If Windows blocks scripts, [verify and extract the portable ZIP](distribution.md#portable-install-on-restricted-windows-machines). Keep the kit together and stop after setting `$brc`.

In any shell, run `brc optimize "My prop.glb" --json` in your asset folder. On exit 0, take the file path from this reply’s `result.selected`. For a GLB run `brc verify "PATH" --sha256 "DIGEST" --json` with `glb` and `glb_sha256`. For a module run `brc verify "PATH" --json` with `module`. The PowerShell steps below do this for you.

## Build in the asset folder

Open PowerShell in your writable asset folder. Replace `My prop.glb` with the filename. For the portable kit, set `$brc` to the full quoted path of `brc.exe` or keep the value from the ZIP instructions and skip the first line.

```powershell
$brc = 'brc'
$asset = 'My prop.glb'
& $brc doctor --json
& $brc inspect $asset --json
```

For v0.3.0-alpha, check that `result.version` is `0.3.0` and `result.native_glb` is `true`. Missing Blender is fine. Check inspection issues even on exit 0. If either command fails, correct the diagnostic before continuing.

Run this block in the same window. After verification, it prints limits, actual costs, advisories and the full path.

```powershell
& {
    $raw = & $brc optimize $asset --json
    if ($LASTEXITCODE -ne 0) { $raw; throw 'Build failed' }
    $result = ($raw | ConvertFrom-Json).result
    if (!$result.resource_passed -or !$result.gate_passed) { throw 'Missing passing checks' }
    $s = $result.selected
    if ($s.glb -and $s.glb_sha256) {
        $file = $s.glb
        & $brc verify $file --sha256 $s.glb_sha256 --json
    } elseif ($s.module) {
        $result.format_reason
        $file = $s.module
        & $brc verify $file --json
    } else { throw 'No verifiable selection' }
    if ($LASTEXITCODE -ne 0) { throw 'Verification failed' }
    @{
        limits = $result.limits
        actual = $s.actual
        asset_report = $result.asset_report
        issues = $s.issues
        risks = $s.decisions.visual_risks
        review_other_angles = $s.decisions.review_other_angles
        review_fine_detail = $s.decisions.review_fine_detail
        review_transparency = $s.decisions.review_transparency
    } | ConvertTo-Json -Depth 10 -Compress
    (Get-Item -LiteralPath $file).FullName
}
```

Follow each true review flag even if `risks` is empty. Check other angles, zoom in on fine details and inspect transparency against light and dark backgrounds as indicated.

When `result.asset_report` is present, open the [local comparison report](asset-report.md) in a browser to see costs, warnings and measured views. Single-file CLI builds include this report even on refusals. JSON requests on stdin omit it.

Keep the same working directory. Repeated builds get new paths. Never pick the newest file in `runs/`.

## Use the verified file

**Skip Studio’s 3D Importer for local work.** It can create cloud assets even with **Upload to Roblox** unchecked.

For a supported static GLB in 0.3.0, [compare the two files](asset-report.md#compare-two-glb-files) with `brc compare "My prop.glb" "PATH" --out Views1 --json`. Replace `PATH` with the verified GLB path and choose a fresh folder. Inspect all five CPU views in `Views1/index.html`. If Compare returns exit 1, keep its report and stop.

The 0.3.0 kits include [prebuilt local plugins](distribution.md#install-a-prebuilt-plugin) for reviewing costs, updating placements from existing templates and repairing pivots. With Studio closed, copy the plugins you need into its Plugins Folder. No Python or Rojo is required. If you use 0.2.2, [build Sync and Pivots from source](distribution.md#build-from-a-source-project).

- **Static GLB** · With permission to create cloud assets, [import Scene.glb once in Studio](fit-glb.md#export-a-static-glb), check scale, pivot and shading, then duplicate it. No BRC script is required. For optional behavior such as turning a prop, add your own Luau controller to the imported model.
- **Runtime mesh** · Features such as transparency can select `Scene.rbxmx`. Read `result.format_reason`. The module creates meshes when mounted.

For a [local play preview](local-preview.md), use a verified module. If you got a GLB, rerun the original build with `--format module` and verify the new selection. Run `brc preview "PATH" --json` with `selected.module`. This writes a [local place](runtime.md#preview-a-module) without opening Studio. For an authorized playtest, open `result.output` and press **F5**. Close without publishing.

The default check covers one CPU view. Verification checks the file. For a module, [compare five views in Blender](verify-asset.md#installed-kit). Inspect other angles, labels and glass in Studio and test on the target device.

## If the build stops

**Exit 1** from a single-prop build means no candidate passed. Read `result.diagnosis` when available. For each entry in `result.candidates`, compare `actual` and `violations` with `result.limits`.

A candidate can meet every resource limit and still fail the visual check. If `visual_passed` is false, compare `metrics.color` with the maximum `result.thresholds.color` and `metrics.iou` with the minimum `result.thresholds.iou`. Keep the limits and checks. A null score is unmeasured.

**Exit 2** means read the error and fix the input, working directory or command. A failed verification blocks delivery even if a previous build passed.

## Budgets and automation

BRC uses the [standard project budget](project.md) in the current folder's `brc.json` or built-in mobile limits when absent. Check `result.policy.source` and `result.limits`. Use `--profile NAME` for a named budget or `--plan` to check limits without building.

The single-file CLI prefers GLB. Require `--format glb` for a native file or `--format module` for runtime use. [Fit](fit-glb.md) defaults to a module for explicit limits.

Use `--fast` only for an unchecked draft. It keeps all resource limits and skips visual checks. A draft's null `gate_passed` prevents the verification block above from treating it as a scored build.

- **Older v0.2.1-alpha kits** · Adding a target or profile changes the default to a module. Add `--format auto` to keep the GLB preference. Outside a project, single-file JSON optimize accepts `"format":"auto"` without a target. Omitting both fields gives exit 2.
- **0.2.2 and 0.3.0** · Optimize prefers GLB across targets, profiles, [JSON and MCP](agents.md). Without a project or target, JSON uses the same built-in limits as the CLI. Check `result.optimize.format.default` in `brc --capabilities --json`.

`--json` requests JSON output. For JSON input, send this mobile request to `brc --json -` on stdin. The explicit target and format work on all three versions above.

```json
{"op":"optimize","input":"My prop.glb","target":"roblox-mobile","format":"auto"}
```

For a trusted `.blend`, install Blender 4.5 and pass the file directly to `optimize` for the saved frame. Use a [frame range](scenes.md) for motion.
