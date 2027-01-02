# BRC · 3D asset optimization for Roblox

Fit a trusted GLB or saved Blender frame to a Roblox project's triangle, mesh part, texture and packet limits. BRC checks one CPU view for visible changes and reports what passed or why it stopped.

**[Optimize and verify your first prop](docs/quickstart.md)** · [Install BRC](docs/distribution.md) · [Automate with JSON](docs/agents.md)

[![Flight helmet, hydrants, strawberry cake and drill press. Original models above and BRC mobile modules below, rendered in Blender.](docs/showcase/mobile.png)](docs/showcase/mobile.md)

*Blender renders of the originals above and reconstructed mobile modules below. Together these four models went from 266,618 to 23,658 triangles.*

## Get started

On Windows x64, download [`brc-setup.ps1`](https://github.com/Adamulek123/brc/releases/download/v0.3.0-alpha/brc-setup.ps1) from the unsigned [v0.3.0-alpha release](https://github.com/Adamulek123/brc/releases/tag/v0.3.0-alpha). Run `.\brc-setup.ps1` in PowerShell if you trust the installer, or [unpack the portable ZIP](docs/distribution.md#portable-install-on-restricted-windows-machines). Static GLBs need only the kit. See also the [Linux test kit](docs/distribution.md#linux-x64-test-kit) and [source builds](docs/distribution.md#install-from-source).

In your asset folder, replace `prop.glb` with your filename. For the portable kit in PowerShell, use `& $brc` in place of `brc` after saving the executable path.

```sh
brc doctor --json
brc optimize "prop.glb" --json
```

**Building from source?** Run [`brc optimize Props`](docs/project.md#deliver-a-folder-for-studio) on a folder of trusted GLBs. It chooses a fresh delivery directory, verifies the copies and prints the path to a local comparison report. A failed asset or shared budget withholds the entire folder. For the published 0.3.0 kit specify `--out Import1 --json` and check the handoff separately. Agents can check [`start_here`](docs/agents.md#first-conversion) in capabilities for the new decision fields.

On exit 0, use the path in **this reply's** `result.selected`. The [quick start](docs/quickstart.md) verifies it directly from the JSON. On exit 1, check failed candidates. On exit 2, read the diagnostic.

| What you need | What to use |
| --- | --- |
| A static prop | Verify `selected.glb` with `selected.glb_sha256`. With permission to create cloud assets, [import once and duplicate in Studio](docs/fit-glb.md#export-a-static-glb). No BRC script is required. |
| Optional behavior on an imported prop | Add your own Luau controller in Studio, for example to rotate a display model. BRC does not generate a controller for a GLB. |
| A runtime mesh | Verify `selected.module` and [preview the module locally](docs/runtime.md#preview-a-module). The module builds geometry when mounted. Check `result.format_reason` if BRC chose this route automatically. |

**For a [local preview](docs/local-preview.md), skip Studio’s 3D Importer.** It can create cloud assets even with **Upload to Roblox** unchecked. Use `brc optimize "prop.glb" --format module --json`, then `brc preview "PATH" --json` on the verified module. This writes a local place without opening Studio.

For a saved frame, use a trusted `.blend` with Blender 4.5. For motion, use a [frame range](docs/scenes.md). Check other angles, glass and fine detail in Studio before shipping.

## What’s new in v0.3.0-alpha

Check that `brc doctor --json` reports `0.3.0`. If you’re upgrading, review the [changes since 0.2.2](CHANGELOG.md#upgrading-from-022) and replace older BRC plugins manually with Studio closed.

- **Review one prop.** After verifying a supported static GLB, [compare it with the original](docs/asset-report.md#compare-two-glb-files) in five CPU views. Open the local report to inspect the underside or zoom in on a label.
- **Update a folder.** [Audit the sources and prepare a verified Sync index](docs/project.md#run-a-local-project). Both kits include [Audit, Sync and Pivots](docs/distribution.md#install-a-prebuilt-plugin) for manual installation in Studio.
- **Keep separate budgets.** [Configure groups](docs/project.md#deliver-several-budgeted-groups-together) and run `brc optimize inputs --groups --out Import1 --brief --compact-reply --json`. Run `brc explain` on the detailed report to see which group exceeded a limit.
- **Review edits.** [Watch a grouped project](docs/project.md#audit-and-watch-a-grouped-project) to compare changed GLBs in five CPU views and find affected placements from a saved Audit handoff. Preview and approve changes separately in Sync.
- **Try an original example.** [Beacon Reach](examples/showcase/README.md) takes a lighthouse through a mobile build and a paint revision, with a wind-driven pennant and animated gulls. Building this example requires the source checkout, Python and Blender.

For repeated props, start with optimized native meshes and Automatic render fidelity. The [quality menu](docs/fit-glb.md#switch-prop-quality-during-play) was tested with [local textured meshes](docs/release-readiness.md#local-quality-tier-checks). Native import of quality tiers remains experimental and unverified. The [desktop measurements](docs/studio-residency.md#december-30-studio-results) do not establish phone performance or an adaptive memory or FPS gain.

## Four models, four workflows

For native GLB output, see the [independent 30-prop comparison](docs/competitive.md). Blender Decimate and gltfpack each passed the common resource and visual checks on 28 props. BRC passed 25, rejected four materials and withheld one visual fit. These measurements cover desktop preparation and Blender reimport.

[![Build time, peak process memory and total output triangles for BRC, BRC fast mode, gltfpack then BRC, and Blender Decimate then BRC.](docs/showcase/workflows.svg)](docs/showcase/mobile.md#timing)

Each workflow produces four Roblox modules. Blender and gltfpack simplify the originals before BRC packages them. Peak RAM measures the build process on Windows.

[Installed five-view comparison](docs/verify-asset.md#installed-kit) · [Documentation](docs/README.md) · [Contribute](CONTRIBUTING.md) · [MIT license](LICENSE) · [Credits](THIRD_PARTY_NOTICES.md)
