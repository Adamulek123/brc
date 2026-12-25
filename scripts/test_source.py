"""Check direct GLB source digests through the CLI and a persistent JSONL worker."""

import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib


def png(r, g, b):
    """Make a one-pixel RGB8 PNG without external fixtures or dependencies."""
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes([0, r, g, b])))
        + chunk(b"IEND", b"")
    )


def triangle(embedded=None, multiple=False):
    binary = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    binary += struct.pack("<9f", *(0, 0, 1) * 3)
    binary += struct.pack("<6f", 0, 0, 1, 0, 0, 1)
    views = [
        dict(buffer=0, byteOffset=0, byteLength=36),
        dict(buffer=0, byteOffset=36, byteLength=36),
        dict(buffer=0, byteOffset=72, byteLength=24),
    ]
    images = [{"uri": "foo.png"}]
    textures = [{"source": 0}]
    pbr = {"baseColorTexture": {"index": 0}}
    if embedded is not None:
        images = [dict(bufferView=len(views), mimeType="image/png")]
        views.append(dict(buffer=0, byteOffset=len(binary), byteLength=len(embedded)))
        binary += embedded
    elif multiple:
        # Visit image 2 before 0. Image 1 is unused and intentionally absent.
        images.extend([{"uri": "unused.png"}, {"uri": "bar.png"}])
        textures.insert(0, {"source": 2})
        pbr["metallicRoughnessTexture"] = {"index": 1}
    scene = {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{
            "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2}, "material": 0,
        }]}],
        "materials": [{"pbrMetallicRoughness": pbr}],
        "textures": textures,
        "images": images,
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": views,
        "accessors": [
            dict(bufferView=0, componentType=5126, count=3, type="VEC3",
                 min=[0, 0, 0], max=[1, 1, 0]),
            dict(bufferView=1, componentType=5126, count=3, type="VEC3"),
            dict(bufferView=2, componentType=5126, count=3, type="VEC2"),
        ],
    }
    data = json.dumps(scene).encode()
    data += b" " * (-len(data) % 4)
    binary += b"\0" * (-len(binary) % 4)
    return (
        struct.pack("<4sIII4s", b"glTF", 2, 28 + len(data) + len(binary), len(data), b"JSON")
        + data + struct.pack("<I4s", len(binary), b"BIN\0") + binary
    )


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(root, job, row, images=()):
    folder = root / "runs" / job["name"]
    expected = digest(root / job["input"])
    external = [dict(index=i, uri=uri, sha256=digest(root / uri)) for i, uri in images]
    manifest = json.loads((folder / "manifest.json").read_bytes())
    for report in (row, manifest):
        assert report["source_sha256"] == expected, report
        if external:
            assert report["external_images"] == external, report
        else:
            assert "external_images" not in report, report
        if "resource_limits" in job:
            assert report["resources"]["passed"] is False, report
            assert report["resources"]["violations"] == list(job["resource_limits"]), report
            assert "game_module" not in report, report
        else:
            assert (root / report["game_module"]).is_file(), report
    if not job["module_only"]:
        scores = json.loads((folder / "scores.json").read_bytes())
        assert scores["frames"]["model/1"]["fixture"] == expected, scores
    return row


def exercise(root, ask):
    path = root / "triangle.glb"
    base = dict(input=path.name, direct_glb=True, module_only=True, atlas_size=32)

    def convert(name, images=(), **options):
        job = dict(base, name=name, **options)
        return verify(root, job, ask(job), images)

    red = png(255, 0, 0)
    valid = triangle(embedded=red)
    path.write_bytes(valid)
    plain = convert("embedded")
    # Cross a read-buffer boundary without changing the declared GLB length.
    path.write_bytes(valid + bytes(range(256)) * 513 + b"tail\0")
    suffix = convert("suffix", module_only=False)
    assert suffix["source_sha256"] != plain["source_sha256"]
    assert suffix["studio_key"] == plain["studio_key"]

    path.write_bytes(triangle())
    foo = root / "foo.png"
    foo.write_bytes(red)
    single = [(0, foo.name)]
    before = convert("external", single)
    foo.write_bytes(png(0, 255, 0))
    after = convert("changed", single)
    assert before["source_sha256"] == after["source_sha256"]
    assert before["external_images"] != after["external_images"]
    assert before["studio_key"] != after["studio_key"]

    (root / "bar.png").write_bytes(png(0, 0, 255))
    path.write_bytes(triangle(multiple=True) + b"suffix")
    images = single + [(2, "bar.png")]
    jobs = [
        dict(base, name="rejected", resource_limits={"triangles": 0}),
        dict(base, name="mobile", mobile=True, atlas_size=64),
        dict(base, name="next-desktop", atlas_size=128),
        dict(base, name="next-mobile", mobile=True),
    ]
    batch = ask({"batch": {"direct_glbs": jobs}}, 1)
    assert batch["resource_passed"] is False, batch
    for job, row in zip(jobs, batch["jobs"], strict=True):
        verify(root, job, row, images)
    foo.write_bytes(red)
    updated = [dict(job, name="new-" + job["name"]) for job in jobs]
    again = ask({"batch": {"direct_glbs": updated}}, 1)
    for job, row, old in zip(updated, again["jobs"], batch["jobs"], strict=True):
        verify(root, job, row, images)
        assert row["source_sha256"] == old["source_sha256"]
        assert row["external_images"] != old["external_images"]
        if "resource_limits" not in job:
            assert row["studio_key"] != old["studio_key"]
    rejected = dict(base, name="packet", resource_limits={"packet_bytes": 0})
    verify(root, rejected, ask(rejected, 1), images)

    def declared(length):
        return valid[:8] + struct.pack("<I", length) + valid[12:]

    bin_start = 20 + struct.unpack_from("<I", valid, 12)[0]
    # Only reach the huge declaration after verifying the new external_images
    # contract above. The old reader can allocate from the untrusted length.
    for name, data in [
        ("short-header", valid[:11]),
        ("magic", b"XXXX" + valid[4:]),
        ("version", valid[:4] + struct.pack("<I", 1) + valid[8:]),
        ("short-bin", valid[:-1]),
        ("no-bin", declared(bin_start)),
        ("huge", declared(0xFFFFFFFC)),
    ]:
        path.write_bytes(data)
        ask(dict(base, name=name), 2)
        assert not (root / "runs" / name / "manifest.json").exists(), name
    path.write_bytes(valid)
    recovered = convert("recovered")
    assert recovered["source_sha256"] == plain["source_sha256"]


def cli(exe, root):
    def ask(job, code=0):
        args = [exe]
        for key, value in job.items():
            if value is False:
                continue
            args.append("--" + key.replace("_", "-"))
            if key == "batch":
                (root / "jobs.json").write_text(json.dumps(value), encoding="utf-8")
                args.append("jobs.json")
            elif key == "resource_limits":
                args.append(json.dumps(value))
            elif value is not True:
                args.append(str(value))
        proc = subprocess.run(args, cwd=root, capture_output=True)
        assert proc.returncode == code, (job, proc.returncode, proc.stdout, proc.stderr)
        if code != 2:
            return json.loads(proc.stdout)

    exercise(root, ask)


def worker(exe, root):
    with subprocess.Popen([exe, "--worker"], cwd=root, text=True, encoding="utf-8",
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        def ask(job, code=0):
            print(json.dumps(job), file=process.stdin, flush=True)
            reply = json.loads(process.stdout.readline())
            assert reply["exit"] == code, (job, reply)
            if code == 2:
                assert reply["error"] and "result" not in reply, reply
            else:
                return reply["result"]

        try:
            exercise(root, ask)
        finally:
            process.stdin.close()
    assert process.returncode == 0


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run without -O to enable source checks")
    binary = Path(sys.argv[1]).resolve(strict=True)
    for run in (worker, cli):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            run(binary, Path(temp))
    print("Direct GLB source and external image digests passed on worker and CLI")
