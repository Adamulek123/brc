# BRC · Blender to Roblox

**Optimize Blender assets for Roblox.** BRC automatically fits models to triangle and texture budgets, checks the result against a higher-detail view and builds a Roblox module. Use it from the command line or give an AI agent the same tools through JSON or MCP.

[![Flight helmet, hydrants, strawberry cake and drill press. Original models above and BRC mobile modules below, rendered in Blender.](docs/showcase/mobile.png)](docs/showcase/mobile.md)

*Originals above, mobile builds below. Together these four models went from 266,618 to 23,658 triangles.*

## Get started

On Windows or Linux x64, run this from the checkout with Python 3.11+, Rust and a C++ compiler. [Installation guide](docs/distribution.md)

```sh
python scripts/kit.py --build
```

Add the returned launcher directory to PATH, then run this in your asset project.

```sh
brc optimize prop.glb --target roblox-mobile --json
```

Import the `Scene.rbxmx` at `result.selected.module` into [Roblox Studio](docs/runtime.md). Static GLBs work offline. For a trusted `.blend` file, install Blender 4.5 and pass the file in place of `prop.glb`.

Add `--fast` for a draft. It keeps the same resource limits and skips visual checks. Use the default mode for review, especially for fine details and glass.

## Four models, four workflows

[![Build time, peak process memory and total output triangles for BRC, BRC fast mode, gltfpack then BRC, and Blender Decimate then BRC.](docs/showcase/workflows.svg)](docs/showcase/mobile.md#timing)

Each workflow produces four Roblox modules. Blender and gltfpack simplify the originals before BRC packages them. Peak RAM measures the build process on Windows.

[Agent guide](docs/agents.md) · [Documentation](docs/README.md) · [MIT license](LICENSE)
