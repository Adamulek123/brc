# Measure a Roblox client

The phone probe mounts all nine [edge cases](edge-sources.md) twice, including visual failures. It clears one instance and checks that the other keeps its static mesh content. Each model gets 30 warmup frames and a camera orbit over 120 measured frames by default. The probe records first and second mount times, client memory snapshots, viewport, mesh counts and frame-time percentiles. The test runs entirely on the client and exports no network telemetry.

## Rehearse locally

Use a trusted checkout, Python 3.11+, NumPy, Pillow and Blender 4.5. Run from the checkout root with the pinned sources installed. Use fresh names and keep the suite directory unchanged. The suite retains all failures. The probe needs all nine modules to have compiled, even if a visual check failed.

```sh
python scripts/edge_suite.py target/release/brc .local/edge-test --adaptive --bake-normals
python scripts/phone_probe.py .local/edge-test rehearsal
```

Open the dedicated `runs/rehearsal/ClientProbe.rbxlx` with the [managed client session](production-results.md) and run Play with a **touch** preset. For automated Studio collection pass `phone: true` to `scripts/relight_client.js`. It checks that the displayed text matches the exported report. The resulting preset file is a single report object. Leave the existing local probes and benchmark places unpublished.

```sh
python scripts/phone_probe.py .local/edge-test rehearsal --score runs/rehearsal/samsung_galaxy_a06.json --environment studio --device Galaxy_A06
```

## Measure on a phone

Use a separate, access-controlled Roblox test experience that you own. Review the asset licenses, attributions, testing permissions and [editable mesh and image requirements](https://create.roblox.com/docs/reference/engine/classes/EditableMesh) before making it available to testers. Get explicit permission before uploading anything. The example uses a placeholder place ID. The generator does not publish or change any experience.

```sh
python scripts/phone_probe.py .local/edge-test trial-phone --place-id 123456789 --samples 600
```

Only this purpose-built runner accepts the specified live place ID. A local rehearsal without `--place-id` refuses live clients. Keep the matching place and manifest under `runs/trial-phone`.

1. After an authorized owner deploys this test place privately, join it from the official Roblox client. Use landscape orientation, keep graphics settings fixed, and avoid background downloads. Record the phone, OS, graphics setting and thermal state separately.
2. Wait for the orbit through all nine models. Tap the report box, select all, copy and save the complete text as UTF-8 JSON. No account ID, device serial, external collection service or clipboard API is required.
3. Score it locally. Repeat in fresh sessions, including a warm phone. Use `--environment emulator` for a supported virtual Android client. An Expo app cannot execute the Roblox renderer or its Luau modules.

```sh
python scripts/phone_probe.py .local/edge-test trial-phone --score phone.json --environment phone --device "test phone, graphics 3"
```

Exit 0 means the supplied run passed the runtime checks. Exit 1 reports allocation, mesh storage or frame budget failures. Exit 2 indicates invalid or incomplete evidence. The target is p95 frame time at or below 33.33 ms per scene. A pass never overrides `visual_misses`. The client memory delta is the mounted total minus the pre-mount total, including other client activity. It can be negative and is neither peak asset allocation nor proof of free device memory.

The scorer checks the generated place hash, module hashes in the suite manifest, run identifier, place ID, sample count, Studio flag and complete scene list. The export is operator-supplied. A non-Studio client cannot reliably distinguish a phone from an emulator here, so the environment and hardware label are declarations. `hardware_verified` remains false. Keep original reports, build information and independent device evidence together.

## Investigate the first mount on Windows

[Studio measurements](measurements/mount-windows.json) from a single desktop PC point to time spent waiting for Roblox mesh APIs during startup. The first unmodified brass lantern mount took 2,275 ms. Moving the drill to the front of a fresh instrumented run moved the delay with it. The drill took 2,787 ms, including 1,346 ms converting static mesh content and 1,373 ms creating the mesh part. Packet decoding took 25 ms. The same lantern later took 228 ms.

With a four-second wait before the first request in a fresh session the drill took 111 ms, or at least 4,111 ms including the wait. The helmet took 323 ms when it went first after the same wait in another session. These are isolated samples. They do not identify a particular engine subsystem or a guaranteed speedup. Do not insert sleeps into the runtime. If the game already has a loading screen, start preparing the required props during it. Include the full time until interactive in performance reports.

### Reproduce

Use the nine compiled [edge cases](edge-sources.md) and a fresh name per trial. From the repository root in PowerShell run

```powershell
python scripts/mount_probe.py .local/edge-test drill-first --first ph-drill-press-01
./scripts/client-session.ps1 Start -Run drill-first
```

Open only the exact registered ClientProbe returned by the session manager. Call the function in `scripts/relight_client.js` with that Studio ID, the session RunId, the repository root relative to the tools workspace, `run: "drill-first"` and `presets: ["default"]`. Use a fresh desktop Studio process per trial and stop the owned session in a finally block with `./scripts/client-session.ps1 Stop -RunId $RunId`. Do not publish these test places.

```powershell
python scripts/mount_probe.py .local/edge-test drill-first --score
```

Repeat with a new name and `--settle 4`, then vary `--first`. The probe instruments disposable copies of verified modules. It measures the first call to create a handle after require. Each field sums wall time across calls to that API, including time yielded. The total includes other work and instrumentation overhead. The second handle uses already mounted resources. Results do not measure physical hardware outside the host PC.
