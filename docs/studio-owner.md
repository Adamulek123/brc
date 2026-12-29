# One Studio operator per batch

The coordinator names one operator and one thread. Keep that thread and its existing connector for the entire [Studio queue](workflow.md). All other workers stay offline, including for metadata, instance lists and skill discovery. Send the operator the commit, checkout, preview run, requested cases, rendering profile and evidence path. Group compatible cases in one preview. Never start a connector to check availability.

## Inspect without connecting

Run from PowerShell 7.2+ on Windows.

```powershell
./scripts/studio-resources.ps1 -SampleMs 1500 | ConvertTo-Json -Depth 4
```

This reads local process counters and parent names only. It never writes the session registry or calls Studio. `-SampleMs 0` skips CPU sampling. Each group reports the final readable process count, summed working set in MiB and CPU seconds for processes with matching IDs and start times in both samples. Shared pages may count more than once. Zero measured CPU says nothing about whether a connection can be closed.

A tool host can start `StudioMCP.exe` under a command interpreter when a thread starts, even if nobody calls a Studio tool. Those transports belong to the host. BRC cannot pool them across threads or stop them. Prefer fewer long-lived workers and reuse the operator. Report excess host processes with the grouped sample. Never launch another bridge, change global settings or terminate by process name.

## Run and release

1. Follow [Studio capture](studio.md) for a disposable benchmark. Start once with `pwsh -NoProfile -File scripts/studio-session.ps1 Start -Run candidate -Owner compiler`. Keep its exact RunId. A busy slot means queue the work. Do not bypass the lock with `-Parallel`.
2. Only the operator lists instances and loads applicable guidance for authorized live work. Match the exact local file, mode and Studio ID before capture. The existing managed adapter serializes frames in that run. Use a fresh registered run for each different build. Client probes use `scripts/client-session.ps1` and share the slot.
3. Save evidence and use `Status -RunId <id>` immediately after starting clients so their ancestry is recorded. Renew before expiry. The managed capture wrapper stops its verified benchmark in `finally`. For manual steps or failure before that wrapper takes ownership, use the matching launcher in cleanup with `Stop -RunId <id>`. End play and reset devices first for client probes. After a timeout, check the exact run and current mode before retrying.
4. If interrupted, hand the coordinator the RunId and launcher. The existing watcher expires benchmark leases after 45 minutes by default and client probes after 20. `studio-session.ps1 Reap` handles expired benchmarks only. Never renew an expired lease. Keep evidence and investigate any ownership error before retrying cleanup.

The watcher samples editor and player ancestry every 30 seconds under the shared lock. It writes changed identities to the existing registration. A previously observed client remains identifiable after its parent exits. A child born and detached between observations can escape detection. Leave it alone if ownership is uncertain. Editors need the exact disposable launch path. Changed windows or missing launch proof on a known editor block cleanup. The runtime checks the open process handle, session, executable and creation time, requests window closure when possible and falls back to termination of that verified process only. It never follows arbitrary descendants or targets MCP transports.

The window title must identify the registered file by its exact filename or by its exact managed path followed by ` - Roblox Studio`. The filename alone can also carry that suffix. If the title is blank or just `Roblox Studio` during startup, wait for the place to load before requesting status or cleanup. A different directory with the same filename fails the check.

If discovery fails at expiry, the watcher releases the lock and retries up to twice at 30-second intervals. This does not renew the lease. Persistent failures leave the registration in place for manual inspection. Check the exact RunId with the matching launcher before retrying cleanup.

Run `pwsh -NoProfile -File tests/test-studio-owner.ps1` for Windows fixtures and an isolated Node 20+ process tree. The test uses no Studio connector or editor.
