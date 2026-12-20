import base64
import contextlib
import io
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
from PIL import Image
import capture_cache as cache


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
            ("first", "1", "high", 0), ("second", "1", "high", 1),
            ("version", "2", "high", 0), ("settings", "1", "low", 0),
            ("renderer", "1", "high", 0), ("adapter", "1", "high", 0),
            ("corrupt", "1", "high", 0),
        ]:
            root = cache.folder(run)
            (root / "case").mkdir(parents=True)
            (root / "Benchmark.rbxlx").write_text(("new" if run == "renderer" else "old") + "]]></ProtectedString>")
            if run == "adapter":
                Path("scripts/studio-capture.js").write_text("changed")
            if run == "corrupt":
                shutil.copy(scripts / "studio-capture.js", "scripts")
                next(Path("runs/first/captures/case").glob("1-*.b64")).write_text("bad")
            frames = {}
            for key in ["case/1", "case/2", "case/3"]:
                packet = root / (key + ".json")
                packet.write_text(run if key == "case/2" else key)
                frames[key] = dict(packet=cache.digest(packet), fixture=run if key == "case/3" else "same")
            (root / "scores.json").write_text(json.dumps(dict(backend="preview", frames=frames)))
            args = SimpleNamespace(action="plan", run=run, version=version, profile=profile,
                                   reuse=None if run == "first" else "first", only=None)
            cache.main(args)
            assert len(list((root / "captures").rglob("*.b64"))) == expected, run
            for key, frame in frames.items():
                target = root / "captures" / (key + "-" + frame["packet"] + ".b64")
                target.parent.mkdir(exist_ok=True)
                if not target.exists():
                    target.write_bytes(base64.b64encode(image.getvalue()))
            args.action = "finish"
            cache.main(args)
    print("Capture cache tests passed")


if __name__ == "__main__":
    test()
