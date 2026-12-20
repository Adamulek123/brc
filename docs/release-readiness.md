# BRC release checklist

## Windows rehearsal

[Measurements and module hashes](measurements/release-checks-windows.json) cover one Windows build and two Studio simulations. The [nine-prop suite](edge-sources.md) ran with `--adaptive --bake-normals` at 6,000 triangles, 24 parts, 1,310,720 decoded texture bytes and 3,200,000 packet bytes per model. The change from the historical adaptive control includes both glass handling and normal transfer.

- All nine modules passed the five independent shape and base-color views. Eight passed every lighting view. The lamp missed four of six lighting views. The [three-way search](quality-search.md) selected the baked helmet and returned no winner for the lamp.
- Six of eight [local checks](detail-scoring.md) missed at least one threshold. The drill's side plate passed while the lettering inside it retained only 3.9% of the reference edge contrast. The lamp foot retained 10.5%. Preserve separate decals or dedicated material space for hero details until these cases improve.
- Both Studio presets mounted all nine props twice and passed the 30 fps frame budget during the orbit. The highest per-prop p95 was 17.62 ms on the Galaxy A06 preset and 18.07 ms on the iPhone 17 Pro preset. First mount took 2.22–2.26 seconds for the brass lantern, always first in the run. Rotate order to isolate initialization before attributing the stall to the model. The frame budget excludes mounting.
- The [phone probe](phone-probe.md) ran in desktop Studio on Windows. The physical-device and sustained-load checks remain open.

## First public alpha

Scope the first release to trusted static props, explicit resource limits, local verification and Roblox module generation. Treat adaptive glass and high-to-low normal transfer as experimental. A passing fit means the selected budgets and requested checks passed. It cannot certify readable lettering, exact refraction or successful allocation on a particular phone.

1. Review the clean snapshot before pushing anything. Check tracked files for secrets, machine paths, private references, unexpected large artifacts and third-party rights. Include [license](../LICENSE), [notices](../THIRD_PARTY_NOTICES.md) and a working [security contact](../SECURITY.md). Exclude work logs, private inputs, ignored builds and Studio captures. Obtain owner approval for the snapshot and visibility.
2. Run the [native matrix](../.github/workflows/ci.yml) from the exact candidate. Check fresh installs on Windows, Linux and macOS, CLI and JSON requests, MCP discovery, cancellation or error recovery, and a module mounted in a clean Studio place. Run the manual public asset suite. Record failures alongside successful examples.
3. Reproduce [lighting and silhouette checks](quality-search.md) and [local detail checks](detail-scoring.md). Link failures in the release notes. Do not mark the optional render checks as fully passing while a reference misses its threshold.
4. Choose an unsigned prerelease with a clear warning or arrange signing. Create a version-matched tag only with owner approval. Check every archive, published digest, installer, CPU label and example command against the [draft](distribution.md). Verify access from a clean account before announcing a public download.

## Before claiming mobile performance

Use an approved private experience with the required Roblox mesh and image permissions. Run the [phone probe](phone-probe.md) on a low-memory Android phone and an iPhone, with repeated cold and warmed sessions. Keep device, OS, graphics and thermal conditions with each result. Investigate allocation failures and frame spikes separately. Test the intended scene density and gameplay alongside the individual prop probe. Desktop Studio presets and Android emulators are useful rehearsals. Neither establishes a physical device's memory limit or sustained frame rate.
