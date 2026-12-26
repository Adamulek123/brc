# BRC documentation

## Start here

[Install or update BRC](distribution.md) · [Optimize your first model](quickstart.md) · [Use the module in Studio](runtime.md)

For a single static prop, start with `brc optimize prop.glb --target roblox-mobile --json`. A successful build gives you a module path in `result.selected.module`. Run the command from your asset project so BRC finds its budget. If texture detail drops under a tight packet cap, check the [packet retry decision](project.md#packet-limits).

## User guides

| I want to… | Guide |
| --- | --- |
| Give an agent a task and verify what it delivers | [Install the skill](agents.md#install-the-brc-skill) · [Agent workflow and JSON examples](agents.md) |
| Keep the same limits across builds | [Project profiles](project.md) · [Use a named profile with MCP](agents.md#mcp-and-studio) |
| Fit one large model under explicit caps | [Triangle, part and texture limits](fit-glb.md) |
| Catch detail hidden from the first camera | [Optional five-view GLB check](fit-glb.md#check-five-source-views) |
| Fit several props into one scene | [Shared budgets and textures](pack.md) |
| Bring in animation or lights | [Scenes](scenes.md) · [Relighting](relighting.md) |
| Compare moving cloth, feathers or particles | [Fabrics](fabrics.md) · [Effects](effects.md) |
| Diagnose an import or verify a module | [Automation commands](automation.md) |
| Audit signed module hashes or recover a delivery | [`brc handoff`](automation.md#verify-a-manifest) · Save SKU verdicts with `--verdicts-out FILE.json` or recover with `--search DIR --stage DEST` |
| Check animation timing or compare placements | [`brc timeline FILE.blend`](scenes.md) · [`brc pack NEW --against OLD`](pack.md#preview-a-revision) |

## When a model looks wrong

Check the source and build from the same camera. Look at the underside, lettering, chain links and transparent surfaces. If you used `--fast`, rerun without it first. The default optimizer checks one lit view against a compiler-generated control. For static GLBs use the [independent verifier](verify-asset.md) or [compare several fits](quality-search.md) before approving a difficult model.

To find missing wires, blurred labels or color changes that whole-view averages can hide, [scan the five base-color review images](local-detail.md).

## Development

[Build pipeline](generation.md) · [Benchmarks](mobile-benchmark.md) · [Production props](production-props.md) · [Contributing](../CONTRIBUTING.md)
