# Experiment queue and ownership

Start with the same local main commit for each worker. The coordinator records the commit, clean status, assigned files, case and baseline. Keep runs local to each checkout. Store a durable comparison before deleting a worktree. No external coordination service is required.

## Work in increasing cost order

1. Reproduce the first miss with `target/release/brc --only burst --fail-fast --name before`. Inspect the JSON score and comparison strip. The raw quality command returns 1 for a measured miss. Finish the sequence to distinguish a position error from drift.
2. Test one change with `target/release/brc --only burst --against runs/before/scores.json --name after` after rebuilding with `cargo build --release --locked`. Compare the target metric, resource cost and visible result. An unchanged score is not progress.
3. Run the family, then smoke, then the full pinned regression check. The default tests are intentionally small. Assign `--all --shard 1/3`, `2/3` and `3/3` for larger corpora. Selection partitions whole cases by manifest index, never individual frames. Keep the same manifest revision and filters for all shards. The coordinator reruns the complete combined branch.
4. Only promising changes enter the Studio queue. Test changed cases first. Validate on a second distinct case and all cases before advancing the shared baseline. Use the same backend for both sides. Retain the previous baseline in Git history. Promote scores separately from compiler changes, with a reason and before/after evidence.

## Suggested first branches

| Branch | Owns | First task |
|---|---|---|
| feature/texture | src/compiler.rs and a new texture module | Replace flat face samples with UV-preserving texture transport. Coordinate changes to the packet first. |
| fixtures/cloth | blender/reference.py and new cloth fixture inputs | Add self-occlusion, a colliding obstacle and held-out views. Stage outputs for review. |
| experiments/particles | A separate experiment module and its tests | Measure edge errors by projected radius, then compare mesh snapshots with a native effect candidate. |
| integration/studio | Shared packet contract, manifest, Luau adapter, baselines and Studio | Integrate in sequence and verify real captures. |

These are work boundaries, not instructions to launch agents. Keep changes to src/main.rs, the CLI, packet format and shared fixture registry under a single integration owner. Split lighting from compiler.rs before assigning a separate lighting worker. Use local feature branches and orchestrator-managed Git worktrees when placement is guaranteed. Shared mode is suitable only for disjoint files, and the coordinator serializes builds when the same checkout changes. A shared checkout cannot establish isolated attribution.

## Evidence per proposal

Record base SHA, candidate SHA, family, exact commands, backend, first failing frame, worst score before and after, triangles or packet bytes, elapsed time and comparison path. Report adjacent regressions. Use separate held-out assets for major milestones. New model packs should include source URL, license, author, digest, semantic tags, camera, sample times and known unsupported features. Keep the most informative small examples in smoke and large assets in optional local caches. Do not let the optimizer train on the review set.

The next major benchmark is a constrained motion representation. Keep dense evaluated Blender meshes as the oracle. Give the candidate a fixed bone, keyframe or byte budget, capture intermediate times outside training samples and score screen-space error and temporal changes. Track deformation in object space as a separate metric. This prevents a per-frame mesh dump from passing as compressed cloth animation.
