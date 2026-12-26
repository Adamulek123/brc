# BRC documentation

[Install or update](distribution.md) → [Convert a model](quickstart.md) → [Use it in Studio](runtime.md)

Start with `brc optimize prop.glb --target roblox-mobile --json`. A successful build returns the module path in `result.selected.module`. Run from your asset project so BRC sees its budget.

## Choose a workflow

| Goal | Guide |
| --- | --- |
| Automate a build | [Agent workflow and JSON](agents.md) · [MCP](agents.md#mcp-and-studio) |
| Control geometry and textures | [Project budgets](project.md) · [Single asset](fit-glb.md) · [Scene packs](pack.md) |
| Check a static GLB | [Five angles](fit-glb.md#check-five-source-views) · [Independent Blender review](verify-asset.md) |
| Add motion or lighting | [Scenes](scenes.md) · [Relighting](relighting.md) · [Cloth](fabrics.md) · [Effects](effects.md) |
| Understand a failure | [Diagnostics](automation.md) · [Packet limits](project.md#packet-limits) |
| Check or recover a delivery | [Verify a manifest](automation.md#verify-a-manifest) |
| Check animation timing or compare placements | [Timeline](scenes.md) · [Pack revisions](pack.md#preview-a-revision) |

## When a model looks wrong

Check the source and build from the same camera. Look at the underside, lettering, chain links and transparent surfaces. If you used `--fast`, rerun without it first. The default optimizer checks one lit view against a compiler-generated control. For static GLBs use the [independent verifier](verify-asset.md) or [compare several fits](quality-search.md) before approving a difficult model.

To find missing wires, blurred labels or color changes that whole-view averages can hide, [scan the five base-color review images](local-detail.md).

## Development

[Build pipeline](generation.md) · [Benchmarks](mobile-benchmark.md) · [Production props](production-props.md) · [Contributing](../CONTRIBUTING.md)
