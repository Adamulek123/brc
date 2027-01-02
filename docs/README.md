# BRC documentation

[Install or update](distribution.md) → [Convert a model](quickstart.md) → [Import a GLB](fit-glb.md#export-a-static-glb) or [run a module](runtime.md)

Run `brc optimize prop.glb --json` from your asset project. Verify `result.selected.glb` or check `result.format_reason` and verify `result.selected.module`. For a [local preview](runtime.md#preview-a-module), choose `--format module` and skip Studio’s 3D Importer. Import can create cloud assets even with **Upload to Roblox** unchecked.

## Choose a workflow

| Goal | Guide |
| --- | --- |
| Preview without uploading | [Offline image or local play preview](local-preview.md) |
| Install optional plugins from the kit | [BRC Audit, BRC Sync and BRC Pivots](distribution.md#install-a-prebuilt-plugin) |
| Automate a build | [Agent workflow and JSON](agents.md) · [MCP](agents.md#mcp-and-studio) |
| Process a folder in one command | [Verified copies and visual review](project.md#deliver-a-folder-for-studio) |
| Decide what an agent can deliver | [Build, verification and handoff decisions](agents.md#read-a-build-decision) |
| Find shared meshes and textures | [Studio asset audit](studio-audit.md) |
| Control geometry and textures | [Project budgets](project.md) · [Single asset](fit-glb.md) · [Scene packs](pack.md) |
| Deliver folders with separate budgets | [Grouped builds and reports](project.md#deliver-several-budgeted-groups-together) · [Reuse verified fits](project.md#rebuild-changed-props) |
| Review edits against existing placements | [Grouped Audit and Watch](project.md#audit-and-watch-a-grouped-project) · [Review the proposed updates](project.md#review-changed-placements) |
| Add an Auto / Low / Medium / High menu | [Experimental prop variants](fit-glb.md#switch-prop-quality-during-play) |
| Keep GLB pivots and hierarchy | [Hinges and mesh links](glb-structure.md) · [Restore imported Studio pivots](glb-structure.md#restore-imported-studio-pivots) |
| Check a static GLB | [Compare two GLB files](asset-report.md#compare-two-glb-files) · [Five angles during fitting](fit-glb.md#check-five-source-views) · [Independent Blender review](verify-asset.md) |
| Add motion or lighting | [Scenes](scenes.md) · [Relighting](relighting.md) · [Cloth](fabrics.md) · [Effects](effects.md) · [Rigid wind sign](wind-sign.md) |
| Understand a failure | [Optimize failures](optimize-failures.md) · [Diagnostics](automation.md) · [Packet limits](project.md#packet-limits) |
| Check or recover a delivery | [Verify a manifest](automation.md#verify-a-manifest) · [Sync existing Studio templates](../studio/Sync/README.md) |
| Check animation timing or compare placements | [Timeline](scenes.md) · [Pack revisions](pack.md#preview-a-revision) |
| Try a lighthouse revision, cloth and animated gulls | [Beacon Reach](../examples/showcase/README.md) (requires Python and Blender) |

## When a model looks wrong

Open the [automatic comparison report](asset-report.md) to see the scored views, costs and warnings for a single-file optimization.

Check the source and build from the same camera. Look at the underside, lettering, chain links and transparent surfaces. If you used `--fast`, rerun without it first. The default optimizer checks one lit view against a compiler-generated control. For static GLBs use the [independent verifier](verify-asset.md) or [compare several fits](quality-search.md) before approving a difficult model.

To find missing wires, blurred labels or color changes that whole-view averages can hide, [scan the five base-color review images](local-detail.md).

## Benchmarks and known failures

| Question | Evidence |
| --- | --- |
| Did a sampled frame regress? | [Preview suite and Windows timings](preview-benchmarks.md) · [Studio capture](studio.md) |
| How well do glass, alpha and emission survive? | [Offline material benchmark and measured limitations](../scripts/material_fidelity/README.md) |
| Which budget caused a refusal? | [Four textured models](mobile-benchmark.md) · [200 models at three budgets](mobile-matrix.md) |
| How do native GLBs compare with Blender and gltfpack? | [30-prop comparison, costs and failed views](competitive.md) |
| Does an agent discover BRC on its own? | [Matched local sessions](../evals/fleet/README.md#unprompted-tool-discovery) |
| How do I preview a source revision on specific hosts? | [Selection-bound replacement review](studio-audit.md#preview-optimized-replacements-on-the-audited-hosts) |
| Did a dense model lose detail? | [24-scene benchmark](production.md) · [Results and misses](production-results.md) · [Visual comparisons](gallery/README.md) |
| Which props failed the mobile checks? | [30-model lighting and close-up screen](release-readiness.md#mobile-visual-reliability-on-windows) · [Separate 30-prop first-use set](production-props.md) |
| What ran on a client? | [Desktop Studio results](production-results.md#studio-client-checks-on-the-previous-build) · [Phone probe](phone-probe.md) |
| Does storing multiple mesh tiers pay off? | [Studio residency results and limits](studio-residency.md#december-30-studio-results) |

## Development

[Build pipeline](generation.md) · [Contributing](../CONTRIBUTING.md) · [Experiment queue and tools](workflow.md) · [Offline agent tests](../evals/fleet/README.md#offline-checks) · [Release checklist](release-readiness.md)
