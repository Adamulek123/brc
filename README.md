# BRC · Blender to Roblox

**Optimize Blender assets for Roblox.** BRC automatically fits models to triangle and texture budgets, checks the result against a higher-detail view and builds a Roblox module. Use it from the command line or give an AI agent the same tools through JSON or MCP.

[![Flight helmet, hydrants, strawberry cake and drill press. Original models above and BRC mobile modules below, rendered in Blender.](docs/showcase/mobile.png)](docs/showcase/mobile.md)

*Blender renders of the originals above and reconstructed mobile modules below. Together these four models went from 266,618 to 23,658 triangles.*

## Get started

**Windows x64** · Get `brc-setup.ps1` from the private alpha kit. In PowerShell, run `.\brc-setup.ps1` from its folder. Static GLBs need no Python, Rust, npm or administrator rights.

[Windows with restricted scripts](docs/distribution.md#portable-install-on-restricted-windows-machines) · [Linux and updates](docs/distribution.md)

From your asset project, run

```sh
brc optimize prop.glb --target roblox-mobile --json
```

On Windows, preview the path in `result.selected.module` with `brc-studio.ps1 path/to/Scene.rbxmx -Open`. Press **F5** in Studio. Keep the [original module](docs/runtime.md) for your game.

For a trusted `.blend` file, install Blender 4.5 and pass the file in place of `prop.glb`.

Add `--fast` for a draft. It keeps the same resource limits and skips visual checks. Use the default mode for review, especially for fine details and glass.

## Four models, four workflows

[![Build time, peak process memory and total output triangles for BRC, BRC fast mode, gltfpack then BRC, and Blender Decimate then BRC.](docs/showcase/workflows.svg)](docs/showcase/mobile.md#timing)

Each workflow produces four Roblox modules. Blender and gltfpack simplify the originals before BRC packages them. Peak RAM measures the build process on Windows.

[Installed five-view comparison](docs/verify-asset.md#installed-kit) · [Agent guide](docs/agents.md) · [Documentation](docs/README.md) · [Contribute](CONTRIBUTING.md) · [MIT license](LICENSE) · [Credits](THIRD_PARTY_NOTICES.md)
