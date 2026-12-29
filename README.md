# BRC · 3D asset optimization for Roblox

Fit a trusted GLB or saved Blender frame to a Roblox project's triangle, mesh part, texture and packet limits. BRC checks one CPU view for visible changes and reports what passed or why it stopped.

**[Optimize and verify your first prop](docs/quickstart.md)** · [Install BRC](docs/distribution.md) · [Automate with JSON](docs/agents.md)

[![Flight helmet, hydrants, strawberry cake and drill press. Original models above and BRC mobile modules below, rendered in Blender.](docs/showcase/mobile.png)](docs/showcase/mobile.md)

*Blender renders of the originals above and reconstructed mobile modules below. Together these four models went from 266,618 to 23,658 triangles.*

## Get started

On Windows x64, download the unsigned [v0.2.1-alpha kit](https://github.com/Adamulek123/brc/releases/tag/v0.2.1-alpha). Run `.\brc-setup.ps1` in PowerShell if you trust the installer, or [unpack the portable ZIP](docs/distribution.md#portable-install-on-restricted-windows-machines). Static GLBs need only the kit. See also the [Linux test kit](docs/distribution.md#linux-x64-test-kit) and [source builds](docs/distribution.md#install-from-source).

In your asset folder, replace `prop.glb` with your filename. For the portable kit in PowerShell, use `& $brc` in place of `brc` after saving the executable path.

```sh
brc doctor --json
brc optimize "prop.glb" --json
```

On exit 0, use the path in **this reply's** `result.selected`. The [quick start](docs/quickstart.md) verifies it directly from the JSON. On exit 1, check failed candidates. On exit 2, read the diagnostic.

| What you need | What to use |
| --- | --- |
| A static prop | Verify `selected.glb` with `selected.glb_sha256`. With permission to create cloud assets, [import once and duplicate in Studio](docs/fit-glb.md#export-a-static-glb). No BRC script is required. |
| Optional behavior on an imported prop | Add your own Luau controller in Studio, for example to rotate a display model. BRC 0.2.1 does not generate a controller for a GLB. |
| A runtime mesh | Verify `selected.module` and [preview the module locally](docs/runtime.md#preview-a-module). The module builds geometry when mounted. Check `result.format_reason` if BRC chose this route automatically. |

**For a [local preview](docs/local-preview.md), skip Studio’s 3D Importer.** It can create cloud assets even with **Upload to Roblox** unchecked. Use `brc optimize "prop.glb" --format module --json`, then `brc preview "PATH" --json` on the verified module. This writes a local place without opening Studio.

For a saved frame, use a trusted `.blend` with Blender 4.5. For motion, use a [frame range](docs/scenes.md). Check other angles, glass and fine detail in Studio before shipping.

## Four models, four workflows

[![Build time, peak process memory and total output triangles for BRC, BRC fast mode, gltfpack then BRC, and Blender Decimate then BRC.](docs/showcase/workflows.svg)](docs/showcase/mobile.md#timing)

Each workflow produces four Roblox modules. Blender and gltfpack simplify the originals before BRC packages them. Peak RAM measures the build process on Windows.

[Installed five-view comparison](docs/verify-asset.md#installed-kit) · [Documentation](docs/README.md) · [Contribute](CONTRIBUTING.md) · [MIT license](LICENSE) · [Credits](THIRD_PARTY_NOTICES.md)
