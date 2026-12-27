import base64
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from PIL import Image
import capture_cache as cache


def check_ingest(scripts, root, selected):
    command = [sys.executable, "-B", scripts / "ingest.py", root]
    target = selected.with_suffix(".png")
    converted = subprocess.check_output(command, text=True)
    assert "Converted 1 of 3" in converted and target.is_file()
    target.unlink()
    replacement = io.BytesIO()
    Image.new("RGB", (512, 256), "red").save(replacement, "PNG")
    selected.write_bytes(base64.b64encode(replacement.getvalue()))
    failed = subprocess.run(command, capture_output=True, text=True)
    assert failed.returncode and "managed capture changed" in failed.stderr
    assert not target.exists()
    (root / "captures/verified.json").unlink()
    failed = subprocess.run(command, capture_output=True, text=True)
    assert failed.returncode and "has not finished" in failed.stderr
    (root / "captures/plan.json").unlink()
    subprocess.run(command, check=True)  # Manual captures have no manifest.
    with Image.open(target) as image:
        assert image.getpixel((0, 0)) == (255, 0, 0)


def test():
    scripts = Path(__file__).resolve().parent
    temp = scripts.parent / ".local"
    temp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temp) as work, contextlib.chdir(work):
        Path("scripts").mkdir()
        for name in ("studio-capture.js", "managed-capture.js"):
            shutil.copy(scripts / name, "scripts")
        image = io.BytesIO()
        Image.new("RGB", (512, 256)).save(image, "PNG")
        for run, version, profile, expected in [
            ("first", "1", "high", []), ("second", "1", "high", ["case/1"]),
            ("version", "2", "high", []), ("settings", "1", "low", []),
            ("partial", "1", "high", []),
            ("renderer", "1", "high", []), ("adapter", "1", "high", []),
            ("corrupt", "1", "high", []),
        ]:
            root = cache.folder(run)
            root.mkdir(parents=True)
            (root / "Benchmark.rbxlx").write_text(("new" if run == "renderer" else "old") + "]]></ProtectedString>")
            if run == "adapter":
                Path("scripts/studio-capture.js").write_text("changed")
            if run == "corrupt":
                shutil.copy(scripts / "studio-capture.js", "scripts")
                next(Path("runs/first/captures/case").glob("1-*.b64")).write_text("bad")
            frames = {}
            for key in ["case/1", "case/2", "Mixed/3"]:
                packet = root / (key + ".json")
                packet.parent.mkdir(exist_ok=True)
                packet.write_text(run if key == "case/2" else key)
                frames[key] = dict(packet=cache.digest(packet), fixture=run if key == "Mixed/3" else "same")
            (root / "scores.json").write_text(json.dumps(dict(backend="preview", frames=frames)))
            args = SimpleNamespace(action="plan", run=run, version=version, profile=profile,
                                   reuse=None if run == "first" else "first",
                                   only="Mixed" if run == "partial" else None)
            cache.main(args)
            captures = root / "captures"
            plan = json.loads((captures / "plan.json").read_bytes())
            selected = {"Mixed/3"} if run == "partial" else set(frames)
            assert plan["inputs"].keys() == selected, run
            assert plan["hits"] == expected, run
            copied = {path.relative_to(captures).as_posix() for path in captures.rglob("*.b64")}
            assert copied == {f"{key}-{frames[key]['packet']}.b64" for key in expected}, (run, copied)
            for key, frame in frames.items():
                if args.only and not key.startswith(args.only + "/"):
                    continue
                target = root / "captures" / (key + "-" + frame["packet"] + ".b64")
                target.parent.mkdir(exist_ok=True)
                if not target.exists():
                    target.write_bytes(base64.b64encode(image.getvalue()))
            args.action = "finish"
            cache.main(args)
            verified = json.loads((captures / "verified.json").read_bytes())["frames"]
            assert verified.keys() == selected, run
            sources = {key: frame["from"] for key, frame in verified.items() if "from" in frame}
            assert sources == {key: "first" for key in expected}, (run, sources)
            if run == "partial":
                check_ingest(scripts, root, next((root / "captures/Mixed").glob("3-*.b64")))
    print("Capture cache tests passed")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Capture cache tests require assertions. Run without -O.")
    test()
