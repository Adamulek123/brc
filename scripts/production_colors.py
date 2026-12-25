"""Independent static GLB vs packed ColorMap checks, executed by Blender 4.5."""

import argparse
import base64
import hashlib
import io
import json
import math
import struct
import sys
import xml.etree.ElementTree as ET
import zlib
from functools import lru_cache
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mobile_views as mobile
import production_views as geometry

W = mobile.SIZE
COLOR_LIMIT = 0.06
x = np.arange(256, dtype=np.float32) / 255
LINEAR = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def srgb(rgb):
    rgb = np.clip(rgb, 0, 1)
    return np.where(rgb <= 0.0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - 0.055)


def read_array(collection, field, width, dtype=np.float32):
    buf = np.empty(len(collection) * width, dtype=dtype)
    collection.foreach_get(field, buf)
    return buf.reshape(-1, width)


def linked(socket, kind, output):
    if not socket.is_linked or len(socket.links) != 1:
        raise ValueError(f"expected a connected {kind} input")
    link = socket.links[0]
    if link.from_node.type != kind or link.from_socket.name != output:
        raise ValueError(
            f"unsupported input {link.from_node.type}.{link.from_socket.name}"
        )
    return link.from_node


def color_node(mat):
    if mat is None:
        return np.ones(3), None, None
    (node,) = (n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    socket = node.inputs["Base Color"]
    if not socket.is_linked:
        return np.asarray(socket.default_value[:3]), None, None
    factor = np.ones(3)
    tint = None
    if socket.links[0].from_node.type == "MIX":
        mix = linked(socket, "MIX", "Result")
        inputs = {s.name: s for s in mix.inputs if s.enabled}
        if (
            mix.blend_type != "MULTIPLY"
            or inputs["Factor"].is_linked
            or inputs["Factor"].default_value != 1
        ):
            raise ValueError("unsupported base color multiply")
        if inputs["B"].is_linked:
            tint = linked(inputs["B"], "VERTEX_COLOR", "Color").layer_name
        else:
            factor = np.asarray(inputs["B"].default_value[:3])
        socket = inputs["A"]
    if not socket.is_linked:
        return factor * np.asarray(socket.default_value[:3]), None, tint
    if socket.links[0].from_node.type == "VERTEX_COLOR" and tint is None:
        return factor, None, linked(socket, "VERTEX_COLOR", "Color").layer_name
    tex = linked(socket, "TEX_IMAGE", "Color")
    if (
        tex.interpolation not in ("Linear", "Closest")
        or tex.extension != "REPEAT"
        or tex.projection != "FLAT"
        or tex.image is None
        or tex.image.colorspace_settings.name != "sRGB"
    ):
        raise ValueError("expected repeating sRGB base color texture")
    return factor, tex, tint


def coordinates(mesh, tex):
    if tex is None:
        return np.zeros((len(mesh.loops), 2))
    vector = tex.inputs["Vector"]
    mapping = None
    if vector.is_linked and vector.links[0].from_node.type == "MAPPING":
        mapping = linked(vector, "MAPPING", "Vector")
        if mapping.vector_type != "POINT" or any(
            s.is_linked for s in list(mapping.inputs)[1:]
        ):
            raise ValueError("unsupported source mapping")
        vector = mapping.inputs["Vector"]
    layer = (
        mesh.uv_layers[linked(vector, "UVMAP", "UV").uv_map]
        if vector.is_linked
        else mesh.uv_layers[0]
    )
    uv = read_array(layer.data, "uv", 2).astype(float)
    if mapping:
        rx, ry, angle = mapping.inputs["Rotation"].default_value
        if rx or ry:
            raise ValueError("expected a planar UV transform")
        c, s = math.cos(angle), math.sin(angle)
        uv *= mapping.inputs["Scale"].default_value[:2]
        uv = (
            uv @ np.array([[c, s], [-s, c]])
            + mapping.inputs["Location"].default_value[:2]
        )
    if not np.isfinite(uv).all():
        raise ValueError("invalid source UVs")
    return uv


def decode_image(image):
    if image.is_float or image.channels != 4 or image.alpha_mode == "PREMUL":
        raise ValueError("expected byte RGB(A) source")
    w, h = image.size
    if w * h > 4096**2 or min(w, h) < 1:
        raise ValueError("unsupported texture size")
    # Byte images in bpy expose encoded texels, starting at the bottom.
    rgba = np.empty(w * h * 4, dtype=np.float32)
    image.pixels.foreach_get(rgba)
    # Reuse the private, contiguous readback buffer. Separate multiply and
    # round results for a 4096² RGB image would each occupy another 192 MiB.
    rgba *= 255
    np.rint(rgba, out=rgba)
    return rgba.reshape(h, w, 4)[..., :3].astype(np.uint8)


def interpolate(image, uv, repeat, nearest):
    h, w = image.shape[:2]
    t = uv * (w, h)

    def texels(index):
        if repeat:
            index = index % (w, h)
        else:
            index = np.clip(index, 0, (w - 1, h - 1))
        return LINEAR[image[index[:, 1], index[:, 0]]]

    if nearest:
        return texels(np.floor(t).astype(int))
    base = np.floor(t - 0.5).astype(int)
    u, v = (t - base - 0.5).T[..., None]
    return (1 - v) * ((1 - u) * texels(base) + u * texels(base + (1, 0))) + v * (
        (1 - u) * texels(base + (0, 1)) + u * texels(base + 1)
    )


def spans(xy):
    # Bound expanded samples even for triangles covering the whole screen.
    low = np.maximum(np.ceil(xy.min(axis=1)).astype(int), 0)
    high = np.minimum(np.floor(xy.max(axis=1)).astype(int), W - 1)
    size = (high - low + 1).clip(min=0)
    counts = size[:, 0] * size[:, 1]
    if counts.sum() > W * W:
        mid = len(xy) // 2
        for start, end in ((0, mid), (mid, len(xy))):
            for face, x, y in spans(xy[start:end]):
                yield face + start, x, y
        return
    face = np.repeat(np.arange(len(counts)), counts)
    position = np.arange(len(face)) + (counts - counts.cumsum())[face]
    y, x = np.divmod(position, size[face, 0])
    yield face, x + low[face, 0], y + low[face, 1]


def draw(
    target,
    projection,
    vertices,
    indices,
    uv,
    texture,
    factor,
    repeat=True,
    nearest=False,
    tint=None,
):
    depth, rgb = target
    axes, direction = projection
    screen = vertices @ axes + (W - 1) / 2
    distance = vertices @ direction
    for start in range(0, len(indices), 8192):
        chunk = indices[start : start + 8192]
        xy = screen[chunk]
        a, b, c = xy.transpose(1, 0, 2)
        u, v = b - a, c - a
        area = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
        for face, x, y in spans(xy):
            dx = x - a[face, 0]
            dy = y - a[face, 1]
            determinant = area[face]
            denom = np.where(determinant != 0, determinant, 1)
            s = (dx * v[face, 1] - dy * v[face, 0]) / denom
            t = (dy * u[face, 0] - dx * u[face, 1]) / denom
            inside = (s >= 0) & (t >= 0) & (s + t <= 1) & (area[face] != 0)
            if not inside.any():
                continue
            idx = (y * W + x)[inside]
            face = face[inside]
            weights = np.column_stack(((1 - s - t)[inside], s[inside], t[inside]))
            z = np.einsum("ij,ij->i", distance[chunk[face]], weights)
            # Strict depth test across chunks. First fragment wins exact ties.
            closer = z > depth[idx]
            np.maximum.at(depth, idx, z)
            wins = closer & (z == depth[idx])
            if not wins.any():
                continue
            pixels, first = np.unique(idx[wins], return_index=True)
            rows = np.flatnonzero(wins)[first]
            scale = factor
            if tint is not None:
                # Blender exposes linear vertex colors. Interpolate the original
                # face corners independently of the compiler's baked atlas.
                scale = factor * np.einsum(
                    "ijk,ij->ik", tint[start + face[rows]], weights[rows]
                )
            if texture is None:
                rgb[pixels] = scale
                continue
            hit = np.einsum("ijk,ij->ik", uv[start + face[rows]], weights[rows])
            rgb[pixels] = scale * interpolate(texture, hit, repeat, nearest)


def render(blocks, directions):
    targets = [
        (np.full(W * W, -np.inf), np.zeros((W * W, 3), np.float32)) for _ in directions
    ]
    axes = [(mobile.projection(d), np.asarray(d, float)) for d in directions]
    for block in blocks:
        for target, projection in zip(targets, axes, strict=True):
            draw(target, projection, *block)
    return [(np.isfinite(z), srgb(rgb)) for z, rgb in targets]


def sources(meshes):
    objects = [
        o
        for o in bpy.context.view_layer.objects
        if o.type == "MESH" and o.visible_get()
    ]
    # Keep one decoded texture across adjacent instances of the same material.
    decode = lru_cache(maxsize=1)(decode_image)
    for obj, (vertices, faces) in zip(objects, meshes, strict=True):
        mesh = obj.data
        loops = read_array(mesh.loop_triangles, "loops", 3, np.int32)
        slots = read_array(mesh.loop_triangles, "material_index", 1, np.int32).ravel()
        for slot in np.unique(slots):
            mat = obj.material_slots[int(slot)].material if obj.material_slots else None
            factor, tex, layer = color_node(mat)
            if not np.isfinite(factor).all():
                raise ValueError("invalid base color")
            uv = coordinates(mesh, tex)
            mask = slots == slot
            tint = None
            if layer is not None:
                colors = mesh.color_attributes
                attr = colors.get(layer) if layer else colors.active_color
                if attr is None or attr.domain not in ("POINT", "CORNER"):
                    raise ValueError("missing vertex color layer")
                values = read_array(attr.data, "color", 4)[:, :3]
                if not np.isfinite(values).all():
                    raise ValueError("invalid vertex colors")
                tint = values[(loops if attr.domain == "CORNER" else faces)[mask]]
            yield (
                vertices,
                faces[mask],
                uv[loops[mask]],
                decode(tex.image) if tex else None,
                factor,
                True,
                tex is not None and tex.interpolation == "Closest",
                tint,
            )


def flags(path):
    with path.open("rb") as f:
        magic, version, _, size, kind = struct.unpack("<4sIII4s", f.read(20))
        if (magic, version, kind) != (b"glTF", 2, b"JSON"):
            raise ValueError("expected GLB 2.0")
        doc = json.loads(f.read(size))
    for kind in ("buffers", "images"):
        for item in doc.get(kind, []):
            if "uri" in item and not item["uri"].startswith("data:"):
                raise ValueError("expected self-contained GLB")
    notes = {x for x in doc.get("extensionsUsed", []) if x.startswith("KHR_materials_")}
    for mat in doc.get("materials", []):
        if mat.get("alphaMode", "OPAQUE") != "OPAQUE":
            notes.add("alpha")
        if "emissiveTexture" in mat or any(mat.get("emissiveFactor", [])):
            notes.add("emission")
        if "occlusionTexture" in mat:
            notes.add("occlusion")
    return sorted(notes)


@lru_cache(maxsize=1)
def reference(path, digest):
    notes = flags(path)
    meshes = geometry.indexed(path)
    if geometry.sha(path) != digest:
        raise ValueError("source changed during import")
    directions = list(mobile.DIRECTIONS)
    views = render(sources(meshes), directions)
    for i, (mask, _) in enumerate(views):
        if mask.any():
            continue
        if not geometry.edge_on(meshes, directions[i]):
            raise ValueError("empty non-edge-on reference")
        directions[i] = mobile.OBLIQUE[i]
        (views[i],) = render(sources(meshes), [directions[i]])
        if not views[i][0].any():
            raise ValueError("empty reference")
    return sum(len(f) for _, f in meshes), directions, views, notes


def parts(packet, texture):
    for part in packet["parts"]:
        (pose,) = part["poses"]
        points = np.frombuffer(
            base64.b64decode(pose, validate=True), dtype="<i2"
        ).reshape(-1, 6)
        indices = np.asarray(part["levels"][0]).reshape(-1, 3)
        uv = np.asarray(part["uv"], dtype=float)
        if uv.shape != (len(points), 2) or not np.all((uv >= 0) & (uv <= 1)):
            raise ValueError("invalid module UVs")
        # Module UVs and the packed map both start at the top.
        yield (
            points[:, :3] / 16383.0,
            indices,
            uv[indices],
            texture,
            np.ones(3),
            False,
            False,
        )


def evidence(path, source, actual):
    left, right = source, actual
    delta = np.abs(left - right) * 4

    def chunk(name, data):
        return (
            struct.pack(">I", len(data))
            + name
            + data
            + struct.pack(">I", zlib.crc32(name + data))
        )

    # The mobile camera basis points left and down from the observer.
    row = np.concatenate(
        [a.reshape(W, W, 3)[:, ::-1] for a in (left, right, delta)], axis=1
    )
    raw = np.rint(row.clip(0, 1) * 255).astype(np.uint8)
    with path.open("xb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", W * 3, W, 8, 2, 0, 0, 0)))
        f.write(
            chunk(b"IDAT", zlib.compress(b"".join(b"\0" + b.tobytes() for b in raw)))
        )
        f.write(chunk(b"IEND", b""))


def compare(row, folder):
    source, module = Path(row["source"]), Path(row["module"])
    if (
        not source.is_absolute()
        or not module.is_absolute()
        or source.suffix.lower() != ".glb"
    ):
        raise ValueError("expected absolute GLB and module paths")
    digest = geometry.check(row, "source_sha256", geometry.sha(source))
    count, directions, refs, notes = reference(source, digest)
    data = module.read_bytes()
    module_sha = geometry.check(row, "module_sha256", hashlib.sha256(data).hexdigest())
    # Existing packet reader checks the signed mesh layout, chunk order and checksum.
    n = len(mobile.candidate(io.BytesIO(data)))
    packet = mobile.packet(io.BytesIO(data))
    key = ET.fromstring(data).findtext(
        "./Item[@class='ModuleScript']/Item[@class='StringValue']/Properties/string[@name='Name']"
    )
    packet_sha = geometry.check(row, "packet_sha256", key.removeprefix("model/1-"))
    color = packet["maps"]["ColorMap"]
    size = color["size"]
    if type(size) is not int or not 1 <= size <= 1024:
        raise ValueError("invalid atlas size")
    rgba = np.frombuffer(
        base64.b64decode(color["rgba"], validate=True), np.uint8
    ).reshape(size, size, 4)
    if np.any(rgba[..., 3] != 255):
        notes = [*notes, "module_alpha"]
    images = render(parts(packet, rgba[..., :3]), directions)
    colors, ious = [], []
    if folder:
        folder.mkdir()
    for i, ((ref, a), (mask, b)) in enumerate(zip(refs, images, strict=True)):
        overlap = ref & mask
        colors.append(
            float(np.abs(a[overlap] - b[overlap]).mean(dtype=float))
            if overlap.any()
            else 1.0
        )
        ious.append(np.count_nonzero(overlap) / np.count_nonzero(ref | mask))
        if folder:
            evidence(folder / f"{i + 1}.png", a, b)
    return {
        "source_sha256": digest,
        "module_sha256": module_sha,
        "packet_sha256": packet_sha,
        "source_triangles": count,
        "module_triangles": n,
        "directions": directions,
        "scope": "opaque_base_color",
        "flags": notes,
        "colors": colors,
        "ious": ious,
        "passed": min(ious) >= mobile.MIN_IOU and max(colors) <= COLOR_LIMIT,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jobs", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--images", type=Path, help="new folder for review triptychs")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    jobs = json.loads(args.jobs.read_bytes())
    if not isinstance(jobs, list) or not jobs or args.results.exists():
        raise ValueError("expected a nonempty job list and fresh results path")
    if args.images:
        args.images.mkdir()
    results = []
    for i, row in enumerate(jobs):
        result = {"id": None, "passed": False, "colors": [], "ious": []}
        try:
            result["id"] = row["id"]
            result.update(compare(row, args.images / str(i) if args.images else None))
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            IndexError,
            AttributeError,
            RuntimeError,
            ET.ParseError,
            struct.error,
        ) as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        results.append(result)
    with args.results.open("x", encoding="utf-8") as file:
        json.dump(results, file, indent=2, allow_nan=False)


if __name__ == "__main__":
    main()
