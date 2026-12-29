# BRC · Blender to Roblox

**Optimize Blender assets for Roblox.** BRC automatically fits models to triangle and texture budgets, checks the result against a higher-detail view and builds a Roblox module or a static GLB for Studio. Use it from the command line or give an AI agent the same tools through JSON or MCP.

[![Flight helmet, hydrants, strawberry cake and drill press. Original models above and BRC mobile modules below, rendered in Blender.](docs/showcase/mobile.png)](docs/showcase/mobile.md)

*Blender renders of the originals above and reconstructed mobile modules below. Together these four models went from 266,618 to 23,658 triangles.*

## Get started

Choose **v0.2.1-alpha** from [GitHub Releases](https://github.com/Adamulek123/brc/releases). If a download is unavailable, [build from source](docs/distribution.md#install-from-source) with `python scripts/kit.py --build` and use the printed launcher path in place of `brc`.

**Windows x64** · The prebuilt kit handles static GLBs without Blender, Python, Rust, npm or admin rights.

If you trust the unsigned prerelease, download `brc-setup.ps1` and run `.\brc-setup.ps1` from its folder in PowerShell, or use this one-line installer.

```powershell
irm https://github.com/Adamulek123/brc/releases/download/v0.2.1-alpha/get.ps1 | iex
```

[Windows with restricted scripts](docs/distribution.md#portable-install-on-restricted-windows-machines) · [Linux x64 test kit](docs/distribution.md#linux-x64-test-kit) · [Agent setup](docs/agents.md)

In your asset project, check the installation and build a trusted model. Replace `prop.glb` with its filename.

```sh
brc doctor --json
brc optimize prop.glb --json
```

**For a local preview**, skip Studio’s 3D Importer. It can create cloud mesh and image assets even with **Upload to Roblox** unchecked. Run `brc optimize prop.glb --format module --json`, then `brc preview "PATH" --json` with `result.selected.module`. BRC verifies the module and writes a [local place](docs/runtime.md#preview-a-module) without opening Studio.

**For a native GLB**, verify `result.selected.glb` with `brc verify "PATH" --json`. Only [import in Studio](docs/fit-glb.md#export-a-static-glb) if cloud asset creation is authorized. If BRC selected a module instead, check `result.format_reason` and use the preview command above.

Use `--format glb` or `--format module` if your workflow requires a specific format. For a trusted `.blend` file, install Blender 4.5 and pass the file in place of `prop.glb`.

The default fit checks one CPU view. Inspect fine details and glass from other angles. Add `--fast` for an unchecked draft with the same resource limits.

## Four models, four workflows

[![Build time, peak process memory and total output triangles for BRC, BRC fast mode, gltfpack then BRC, and Blender Decimate then BRC.](docs/showcase/workflows.svg)](docs/showcase/mobile.md#timing)

Each workflow produces four Roblox modules. Blender and gltfpack simplify the originals before BRC packages them. Peak RAM measures the build process on Windows.

[Installed five-view comparison](docs/verify-asset.md#installed-kit) · [Documentation](docs/README.md) · [Contribute](CONTRIBUTING.md) · [MIT license](LICENSE) · [Credits](THIRD_PARTY_NOTICES.md)
