# Investigate the first mount on Windows

[Studio measurements](measurements/mount-windows.json) from a single desktop PC point to time spent waiting for Roblox mesh APIs during startup. The first unmodified brass lantern mount took 2,275 ms. Moving the drill to the front of a fresh instrumented run moved the delay with it. The drill took 2,787 ms, including 1,346 ms converting static mesh content and 1,373 ms creating the mesh part. Packet decoding took 25 ms. The same lantern later took 228 ms.

With a four-second wait before the first request in a fresh session the drill took 111 ms, or at least 4,111 ms including the wait. The helmet took 323 ms when it went first after the same wait in another session. These are isolated samples. They do not identify a particular engine subsystem or a guaranteed speedup. Do not insert sleeps into the runtime. If the game already has a loading screen, start preparing the required props during it. Include the full time until interactive in performance reports.

## Reproduce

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
