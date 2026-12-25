"""Legacy four-profile helper. New agents should use brc fit with default visual scoring."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    root = Path(__file__).resolve().parents[1]
    binary = "brc.exe" if os.name == "nt" else "brc"
    bundled = root / binary
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    parser.add_argument("--brc", type=Path, default=bundled if bundled.is_file() else target / "release" / binary)
    parser.add_argument("--triangles", type=int, required=True)
    parser.add_argument("--texture-bytes", type=int, required=True)
    parser.add_argument("--packet-bytes", type=int, required=True)
    parser.add_argument("--parts", type=int)
    parser.add_argument("--reference", type=Path, help="opaque 256x256 PNG of the first lit view")
    parser.add_argument("--plan", action="store_true", help="check options and paths without generating files")
    args = parser.parse_args()
    if not 16 <= args.triangles <= 6000 or args.input.suffix.lower() != ".glb":
        raise ValueError("use a static GLB and a mobile triangle target between 16 and 6000")
    limits = dict(triangles=args.triangles, texture_rgba_bytes=args.texture_bytes,
                  packet_bytes=args.packet_bytes)
    if args.parts is not None:
        limits["mesh_parts"] = args.parts
    prefix = "fit-" + uuid.uuid4().hex[:12]
    sizes = [256, 128, 128, 64]
    targets = [args.triangles, args.triangles, max(16, args.triangles // 2), max(16, args.triangles // 4)]
    jobs = [dict(input=str(args.input.resolve(strict=True)), name=f"{prefix}-{i}", mobile=True,
                 budget=target, atlas_size=size, direct_glb=True, module_only=True, resource_limits=limits)
            for i, (size, target) in enumerate(dict.fromkeys(zip(sizes, targets)))]
    batch = {"direct_glbs": jobs}
    with subprocess.Popen([args.brc.resolve(strict=True), "--worker"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, encoding="utf-8") as worker:
        def ask(**request):
            print(json.dumps(request), file=worker.stdin, flush=True)
            reply = json.loads(worker.stdout.readline())
            if reply["exit"] not in (0, 1):
                raise ValueError(reply.get("error", "compiler request failed"))
            return reply["result"]

        try:
            caps = ask(capabilities=True)
            if not (caps.get("direct_glb_decode_plan") and caps.get("resource_limits")):
                raise ValueError("requires GLB profile planning and resource limits")
            plan = ask(batch=batch, check=True)
            views = []
            if args.reference:
                for job in jobs:
                    view = {k: v for k, v in job.items() if k not in ("module_only", "resource_limits")}
                    view["scene_views"] = {"1": str(args.reference.resolve(strict=True))}
                    views.append(view)
                ask(batch=views, verdict_only=True, check=True)
            if args.plan:
                return {"plan": plan, "limits": limits, "reference_checked": bool(views)}, 0
            result = ask(batch=batch, brief=True)
            candidates = []
            for i, (job, row) in enumerate(zip(jobs, result["jobs"], strict=True)):
                cost = row["resources"]
                candidates.append(dict(name=job["name"], budget=job["budget"], atlas_size=job["atlas_size"],
                                       evidence=row["evidence"], issues=row.get("issue_counts", {}),
                                       actual=cost["actual"], violations=cost["violations"],
                                       module=row.get("game_module") if cost["passed"] else None,
                                       visual_passed=None))
            eligible = [i for i, row in enumerate(candidates) if row["module"]]
            if views and eligible:
                scored = ask(batch=[views[i] for i in eligible], verdict_only=True)
                for i, row in zip(eligible, scored["jobs"], strict=True):
                    candidates[i].update(visual_passed=row["gate_passed"], metrics=row["views"]["1"]["metrics"])
            selected = next((c for c in candidates if c["module"] and
                             (not views or c["visual_passed"] is True)), None)
            return {"limits": limits, "selected": selected, "candidates": candidates}, 0 if selected else 1
        finally:
            worker.stdin.close()


if __name__ == "__main__":
    try:
        response, status = main()
    except (OSError, ValueError, KeyError) as error:
        response, status = {"error": str(error)}, 2
    print(json.dumps(response, ensure_ascii=True))
    sys.exit(status)
