"""Prepare a selection-bound, offline GLB review for the Audit and Sync plugins."""

import argparse
from collections import Counter
import hashlib
import html
import json
import math
from pathlib import Path
import re
import stat
import subprocess
import sys


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate field {key!r}")
        result[key] = value
    return result


def read(path, limit):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, f"{path} exceeds {limit} bytes")
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)


def save(path, data, limit):
    raw = json.dumps(data, allow_nan=False, ensure_ascii=False, separators=(",", ":")).encode()
    require(len(raw) <= limit, f"{path} exceeds {limit} bytes")
    with path.open("xb") as stream:
        stream.write(raw)


def checked_hosts(snapshot):
    require(snapshot["schema"] == "brc.replacement-audit.v1", "Use Audit → Replacement")
    rows = snapshot["hosts"]
    require(isinstance(rows, list) and 1 <= len(rows) <= 1000, "Expected 1–1,000 hosts")
    seen = set()
    for host in rows:
        key = host["key"]
        require(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", key) and key not in seen, "Invalid or duplicate BRCPlacement")
        seen.add(key)
        for field in ("from", "content"):
            require(re.fullmatch(r"[0-9a-f]{64}", host[field]), f"Invalid {field} digest")
        pivot = host["pivot"]
        require(isinstance(pivot, list) and len(pivot) == 12 and
                all(type(n) in (float, int) and math.isfinite(n) for n in [host["scale"], *pivot])
                and .01 <= host["scale"] <= 100, f"Invalid pivot or scale on {key}")
    return rows


def check_runs():
    # Single-file optimize writes evidence here even with an explicit --out.
    path = Path("runs")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    require(stat.S_ISDIR(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and path.resolve(strict=True) == Path.cwd().resolve(strict=True) / "runs",
            "Expected a local runs directory without links or junctions")


def review(args):
    out = args.out
    require(re.fullmatch(r"[a-zA-Z0-9_-]+", out.name) and out.parent == Path(".")
            and out.name.lower() != "runs", "Choose a new top-level project folder")
    require(args.input.is_dir() and args.input.resolve() != Path.cwd(), "Choose a project input folder")
    snapshot = read(args.snapshot, 2 << 20)
    hosts = checked_hosts(snapshot)
    check_runs()
    out.mkdir()
    handoff = out / "studio.json"
    save(handoff, snapshot["handoff"], 2 << 20)

    def cli(label, *cmd):
        run = subprocess.run([args.brc, *cmd, "--json"], capture_output=True)
        log = out / f"{label}.json"
        log.write_bytes(run.stdout)
        if run.stderr:
            log.with_suffix(".log").write_bytes(run.stderr)
        reply = json.loads(run.stdout)
        require(run.returncode == reply["exit"] == 0, f"{log} failed · {reply.get('error', 'check gates')}")
        return reply["result"]

    audit = ("audit", handoff, "--input", args.input)
    joined = cli("join", *audit)
    inventory = {asset["id"]: asset for asset in joined["assets"]}
    selected = {}
    for host, row in zip(hosts, joined["placements"], strict=True):
        sku = host["id"]
        require(row["id"] == sku and row["source"], f"Missing or mismatched source for {sku}")
        asset = inventory[sku]
        require(asset["content_sha256"] == host["content"], f"Source changed for {sku}. Audit again.")
        selected[sku] = asset

    # Structure preservation is a single-file operation. Charge aliases per path
    # like a folder build, but never silently substitute a per-file group policy.
    policy = Path("brc.json")
    policy_hash = None
    if policy.exists():
        require(not read(policy, 1 << 20).get("groups"), "Grouped budgets require a grouped build")
        policy_hash = hashlib.sha256(policy.read_bytes()).hexdigest()
    flags = ("--profile", args.profile) if args.profile else ("--target", "roblox-mobile")
    assets, fits, index = {}, {}, ["brc-sync-1"]
    costs = Counter()
    budget = None
    for sku, asset in selected.items():
        content = asset["content_sha256"]
        if content not in fits:
            folder = out / sku
            folder.mkdir()
            src = args.input / asset["path"]
            cmd = ("optimize", src, *flags, "--format", "glb", "--preserve-structure",
                   "--multi-angle", "--out", folder / "GLB")
            plan = cli(f"{sku}/plan", *cmd, "--plan")
            check_runs()
            build = cli(f"{sku}/build", *cmd)
            fit = build["selected"]
            require(build["limits"] == plan["limits"] and build["policy"] == plan["policy"]
                    and build["policy"].get("sha256") == policy_hash
                    and build["gate_passed"] and build["resource_passed"] and fit["visual_passed"]
                    and not fit["violations"] and fit["multi_angle"]["passed"] and len(fit["multi_angle"]["views"]) == 5,
                    f"Missing fit evidence for {sku}")
            if budget is None:
                budget = build["limits"]
            require(budget == build["limits"], "Inconsistent project limits")
            manifest = build["delivery"]["manifest"]
            item, = build["delivery"]["items"].values()
            pin = fit["glb_sha256"]
            cli(f"{sku}/selected", "verify", fit["glb"], "--sha256", pin)
            require(item["sha256"] == pin and cli(f"{sku}/handoff", "handoff", manifest)["gate_passed"],
                    f"Rejected handoff for {sku}")
            check = cli(f"{sku}/verify", "verify", item["path"], "--sha256", pin)
            require(check["gate_passed"] and check["glb_sha256"] == pin and check["structure"] == fit["structure"],
                    f"Missing structured GLB evidence for {sku}")
            comparison = cli(f"{sku}/compare", "compare", src, item["path"], "--out", folder / "Views")
            require(comparison["gate_passed"] and comparison["source"]["sha256"] == asset["sha256"]
                    and comparison["output"]["sha256"] == pin and len(comparison["views"]) == 5
                    and all(view["passed"] for view in comparison["views"]), f"Comparison failed for {sku}")
            sync = cli(f"{sku}/sync", "sync", manifest, "--plan", "--studs-per-meter", str(args.studs_per_meter))
            version, sync_row = sync["rows"]
            require(version == index[0] and sync_row[1] == pin, "Unexpected Sync output")
            fits[content] = (sku, fit["actual"], sync_row, len(fit["issues"]), fit["decisions"]["visual_risks"])

        evidence, actual, row, issues, risks = fits[content]
        costs.update({key: actual[key] for key in budget})
        index.append([sku, *row[1:]])  # Use the project-relative ID even for nested files and aliases.
        assets[sku] = dict(path=asset["path"], content=content, sha256=row[1], evidence=evidence, issues=issues, risks=risks,
                           triangles=asset["triangles"], output_triangles=actual["triangles"])
    save(out / "costs.json", dict(actual=costs, limits=budget), 1 << 20)
    for key, cap in budget.items():
        require(costs[key] <= cap, f"Combined {key} {costs[key]} exceeds {cap}")
    require(cli("recheck", *audit) == joined, "Inventory changed during build. Audit again.")
    require((hashlib.sha256(policy.read_bytes()).hexdigest() if policy.exists() else None) == policy_hash,
            "Project limits changed during build")
    page = breakdown(assets, hosts)
    (out / "index.html").write_text(page, encoding="utf-8")
    save(out / "replacement.json", dict(schema="brc.replacement.v1", sync=index, hosts=hosts, sources=assets), 1 << 20)
    print(f"{out}/index.html | {len(hosts)} hosts | {len(assets)} IDs | {len(fits)} fits | review before applying")


def breakdown(assets, hosts):
    counts = Counter(host["id"] for host in hosts)
    source = sum(counts[sku] * asset["triangles"] for sku, asset in assets.items())
    output = sum(counts[sku] * asset["output_triangles"] for sku, asset in assets.items())
    span = max(source, output, 1)
    page = ['''<!doctype html><meta charset="utf-8"><title>Replacement review</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{font:16px/1.5 system-ui;color:#172e35;max-width:65rem;margin:3rem auto;padding:0 1rem}
div{overflow:auto}i{display:block;height:16px;background:#357585;margin:4px 0 12px}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:.6rem;border-bottom:1px solid #becdd0}
a{color:#006259}code,p,summary{overflow-wrap:anywhere}summary{cursor:pointer}</style>
<h1>Replacement review</h1>
<p>Triangle counts include all selected placements. Source estimates and verified GLB counts are separate from
Studio rendering costs. Open every comparison and review each build's limits and advisories before Sync.</p>
''', f'''Source · {source:,} triangles<i style="width:{100 * source / span:.2f}%"></i>
Optimized · {output:,} triangles<i style="width:{100 * output / span:.2f}%;background:#148261"></i>
<div><table><tr><th>Source</th><th>Hosts</th><th>Source tris</th><th>GLB tris</th><th>Evidence</th></tr>''']
    for sku, asset in assets.items():
        n, folder = counts[sku], asset["evidence"]
        page.append(f'''<tr><td>{html.escape(asset["path"])}<br><code>{sku}</code></td><td>{n}</td>
<td>{n * asset["triangles"]:,}</td><td>{n * asset["output_triangles"]:,}</td>
<td><a href="{folder}/Views/index.html">Five CPU views and heatmaps</a> ·
<a href="{folder}/build.json">Fit</a> · <a href="{folder}/verify.json">Verification</a>
<br>{asset["issues"]} issues · {len(asset["risks"])} visual risks</td></tr>''')
    page.append('</table></div><p><a href="costs.json">Combined per-source limits</a> · Check template provenance separately.</p>')
    for host in hosts:
        pin = assets[host["id"]]["sha256"]
        action = "KEEP" if host["from"] == pin else "REPLACE"
        page.append(f'''<details><summary>{action} · {host["key"]} · {host["id"]} ×{host["scale"]}</summary>
<code>{host["from"]} → {pin}</code><p>Pivot {host["pivot"]}</p></details>''')
    return "\n".join(page)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--input", type=Path, default=Path("Props"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--profile")
    parser.add_argument("--studs-per-meter", type=float, default=1)
    parser.add_argument("--brc", default="brc")
    try:
        review(parser.parse_args())
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError) as error:
        sys.exit(f"Replacement blocked · {error}")
