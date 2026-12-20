# Scene bundle v1 validation

Local Windows run on 2026-12-13. Base b215b19, compiler candidate 3b405b64e42525d11bd0fcf4df36bf22545e0fde. The managed Studio scripts and device configuration changes in the shared working directory were preserved separately. The [scene guide](scenes.md) covers setup, commands and scope.

## Gates

- `cargo fmt --check`, `cargo test --release --locked` (18 passed), `cargo clippy --release --all-targets --locked -- -D warnings`, `python scripts/test_worker.py target/release/brc.exe` and `python scripts/test_scene.py target/release/brc.exe` passed. The deliberately shifted color reference returned exit 1, preserved packet identity and attributed the highest-error region to the woven cloth. A modified copy of a stage atlas failed integrity verification.
- `target/release/brc --all --no-cache --against baselines/preview.json --name v1-preview` passed 166 frames across 37 cases in 825 ms with zero preview reuse. `target/release/brc --all --captures runs/combined-captures --against baselines/studio.json --name v1-replay` passed the same 166 recorded Studio images in 3,780 ms. These timings cover the established evaluated-fixture path. Both baseline files are unchanged.
- Blender 4.5.17 with Cycles HIP extracted and rendered 60 development GLBs and 609 private GLBs into `.local/holdout/dev7` and `.local/holdout/blind7`. All passed in `runs/calib8/summary.json` and `runs/holdout05/summary.json`. Worst private IoU was 0.97231 and worst normalized color error was 0.01949. Rust compilation, packaging, preview and scoring of the private stages plus file checks took 23.844 s after Blender generation. The private key and per-model data stay local.
- The private set was evaluated repeatedly. Earlier runs guided general changes to camera sampling, transparency, backface handling and framing. It should now be treated as a regression suite. A new source pool is needed to measure generalization on completely unseen content.
- Direct imports of all 17 distinct local Khronos GLBs from the complex, library and rigs folders produced bundles. ToyCar went from 108,936 to 17,996 triangles. The sofa went from 46,492 to 17,865, 9,069 and 6,577 triangles. Independent direct imports of the sofa produced the same packet digest. The final direct import took 6.163 s including Blender. Look at individual manifests under `runs/v1-<lowercase source stem>` for unsupported shader lobes, lights and fallback surfaces. These imports check conversion and costs. They have no independent lit-image gate.

## Studio evidence

A fresh managed local Edit session for each scene used Studio 0.750.0.7502041. The adapter saved the first pose in each run's `captures/model` folder, with hashes in `captures/verified.json`. No capture reuse, publication or playtest. The operator closed each owned session.

- `runs/sofa06` verified six material parts with editable normal maps and mounting at level 3. Repeated UVs use a separate bake layer. The Studio capture shows the upholstery, wooden frame and trim. Fine patterns are visibly softer at 512 pixels.
- `runs/probe-5269a798` verified playback, seek, level 3 and a change from 1 to 32 live emitter samples. The separate `mid.jpg` shows the procedural checker cloth deforming around a translucent collider at 0.65 s. The triangle target was 1,000. The compiler reported 1,005 with a budget warning.
- `runs/probe-5269a798-rig` verified the Fox Walk action. A seek to 0.125 s between exported frames 2 and 4 moved the head joint by 0.047 studs. Heartbeat advanced playback, and stop returned the updated time.

The unlit corpus measures a single camera against Cycles. The Studio checks are local inspections and playback probes. Native skinning, live cloth physics, arbitrary shader parity, game integration, mobile memory limits and sustained playback throughput remain unverified.
