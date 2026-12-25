"""Translate the active surface to padded color, normal, metal and roughness tiles."""

import math
import runpy
from pathlib import Path

import bpy
import numpy as np


def surface(mat):
    if mat and mat.use_nodes:
        for node in mat.node_tree.nodes:
            if node.type == "OUTPUT_MATERIAL" and node.is_active_output:
                links = node.inputs["Surface"].links
                if links:
                    return node, links[0].from_node
    return None, None


def simplify_material(mat, issues):
    """Reduce only exact constant Mix Shader cases before auditing a graph."""
    output, node = surface(mat)
    if not node or node.type != "MIX_SHADER" or mat.node_tree.animation_data:
        return
    inputs = node.inputs
    if node.mute or not all(s.is_linked for s in list(inputs)[1:]):
        return
    a, b = [s.links[0].from_socket for s in list(inputs)[1:]]
    if a == b:
        selected, reason = a, "identical_branch"
    elif inputs[0].is_linked:
        return
    elif inputs[0].default_value in (0, 1):
        selected, reason = (a, b)[int(inputs[0].default_value)], "endpoint"
    else:
        # With uncolored dielectric reflection and no other lobes, the
        # diffuse term is linear in scene-linear base color at every angle.
        pair = (a.node, b.node)
        if any(
            n.type != "BSDF_PRINCIPLED" or n.mute or any(s.is_linked for s in n.inputs)
            for n in pair
        ):
            return
        if pair[0].distribution != pair[1].distribution:
            return
        for key in (
            "Metallic",
            "Sheen Weight",
            "Coat Weight",
            "Transmission Weight",
            "Subsurface Weight",
            "Thin Film Thickness",
        ):
            if any(n.inputs[key].default_value != 0 for n in pair):
                return

        def value(socket):
            v = socket.default_value
            return tuple(v) if hasattr(v, "__len__") else v

        if any(
            value(x) != value(y)
            for x, y in zip(pair[0].inputs, pair[1].inputs)
            if x.name != "Base Color"
        ):
            return
        if pair[0].inputs["Alpha"].default_value != 1:
            return
        if any(n.inputs["Emission Strength"].default_value != 0 for n in pair):
            return
        # A fresh node avoids changing a branch used by another output.
        merged = mat.node_tree.nodes.new("ShaderNodeBsdfPrincipled")
        merged.distribution = pair[0].distribution
        for src, dst in zip(pair[0].inputs, merged.inputs):
            dst.default_value = src.default_value
        weight = inputs[0].default_value
        colors = [n.inputs["Base Color"].default_value for n in pair]
        merged.inputs["Base Color"].default_value = [
            x + (y - x) * weight for x, y in zip(*colors)
        ]
        selected, reason = merged.outputs[0], "dielectric_color"
    mat.node_tree.links.new(selected, output.inputs["Surface"])
    issues.append({"code": "simplified_pbr", "material": mat.name, "rule": reason})


class ProfileImages:
    """Gather smaller fit tiles while Blender's full float buffer is available."""

    def __init__(self, targets, count):
        grid = math.ceil(math.sqrt(count))
        self.widths = sorted({size // grid - 4 for _, size in targets if size // grid >= 8})
        self.pending = {}
        self.remaining = 8 * 1024 * 1024

    def read(self, image, side, mapping=None):
        # Only unmodified file textures remain stable across atlas builds.
        if image.source != "FILE" or image.is_dirty:
            return pixels(image, side, mapping)
        w, h = dimensions(image)
        key = (image, w, h, image.colorspace_settings.name, image.is_float, mapping)
        ready = self.pending.pop((key, side), None)
        if ready is not None:
            self.remaining += ready.nbytes
            return ready
        data = read_rgba(image, w, h)
        for width in self.widths:
            if width >= side or (key, width) in self.pending:
                continue
            if width * width * 16 <= self.remaining:
                tile = sample_pixels(image, data, w, h, width, mapping)
                self.remaining -= tile.nbytes
                self.pending[key, width] = tile
        return sample_pixels(image, data, w, h, side, mapping)


class TileImages(dict):
    """Reuse an image across the sockets of one material."""

    def __init__(self, side, profiles, users=(), bounds=None):
        super().__init__()
        self.side = side
        self.profiles = profiles
        self.users = users
        self.bounds = bounds
        self.sampled = False

    def __missing__(self, key):
        image, mapping = key if isinstance(key, tuple) else (key, None)
        if self.profiles is not None:
            tile = self.profiles.read(image, self.side, mapping)
        else:
            tile = pixels(image, self.side, mapping)
        self[key] = tile
        return tile

    def check_uv(self, name, *, plain=False):
        # Affine reconstruction is only valid for the UV set actually exported.
        if not self.users:
            raise NotImplementedError
        for obj in self.users:
            if obj.type != "MESH" or (obj.modifiers and not plain):
                raise NotImplementedError
            active = obj.data.uv_layers.active
            if not active or not (active.name == name if name else active.active_render):
                raise NotImplementedError

    def texture(self, node, filtered=False):
        image = node.image
        if node.mute or node.projection != "FLAT" or not image:
            raise NotImplementedError
        vector = node.inputs["Vector"]
        if self.bounds is None and not filtered and plain_uv(vector, self):
            return self[image]
        if (
            node.extension != "REPEAT"
            or node.interpolation not in ("Closest", "Linear")
            or image.source != "FILE"
            or image.is_dirty
            or image.is_float
            or image.alpha_mode != "CHANNEL_PACKED"
            or image.colorspace_settings.name not in ("sRGB", "Non-Color")
            or max(image.size) > 4096
        ):
            raise NotImplementedError
        # Invert the exporter's UV normalization, then apply Blender's Point
        # Mapping in scene order (scale, rotate around Z, translate).
        lo, span = self.bounds if self.bounds is not None else ((0, 0), (1, 1))
        tx, ty, angle, sx, sy = 0, 0, 0, 1, 1
        if vector.is_linked:
            src = vector.links[0].from_node
            if src.type == "MAPPING":
                if (
                    src.mute
                    or src.vector_type != "POINT"
                    or any(s.is_linked for s in list(src.inputs)[1:])
                    or not src.inputs[0].is_linked
                    or any(src.inputs[2].default_value[:2])
                ):
                    raise NotImplementedError
                tx, ty = src.inputs[1].default_value[:2]
                angle = src.inputs[2].default_value[2]
                sx, sy = src.inputs[3].default_value[:2]
                src = src.inputs[0].links[0].from_node
            if src.type != "UVMAP" or src.mute or src.from_instancer:
                raise NotImplementedError
            self.check_uv(src.uv_map)
        else:
            self.check_uv("")
        transform = (*lo, *span, tx, ty, angle, sx, sy)
        if not all(math.isfinite(x) for x in transform):
            raise NotImplementedError
        self.sampled = True
        return self[image, (transform, node.interpolation)]


def dimensions(image):
    w, h = image.size
    if not w or not h:
        raise ValueError(f"Missing image data in {image.name}")
    return w, h


def read_rgba(image, w, h):
    data = np.empty(w * h * 4, np.float32)
    image.pixels.foreach_get(data)
    return data


def pixels(image, side, mapping=None):
    w, h = dimensions(image)
    return sample_pixels(image, read_rgba(image, w, h), w, h, side, mapping)


def linearize(image, samples):
    # Byte images expose encoded values, float bake buffers expose scene linear.
    if not image.is_float and image.colorspace_settings.name == "sRGB":
        c = samples[..., :3]
        c[:] = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return samples


def sample_pixels(image, data, w, h, side, mapping=None):
    # Blender pixels have their origin in the lower left.
    source = data.reshape(h, w, 4)
    if mapping is None:
        x = ((np.arange(side) + 0.5) * w / side).astype(int)
        y = ((np.arange(side)[::-1] + 0.5) * h / side).astype(int)
        return linearize(image, source[y[:, None], x])
    transform, filter_mode = mapping
    u, v, du, dv, tx, ty, angle, sx, sy = transform
    c, s = math.cos(angle), math.sin(angle)
    # A single bilinear lookup aliases badly on repeating cloth and fine decals.
    # Average four subpixel samples in linear space for minified linear images.
    # Keep authored nearest-neighbor filtering and avoid a full mip pyramid.
    footprint = max(
        abs(du * sx) * math.hypot(w * c, h * s),
        abs(dv * sy) * math.hypot(w * s, h * c),
    )
    scale = 2 if filter_mode == "Linear" and footprint > 2 * side else 1
    axis = (np.arange(side * scale) + 0.5) / (side * scale)
    a = (u + du * axis) * sx
    b = (v + dv * axis[::-1, None]) * sy
    samples = np.empty((side, side, 4), np.float32)
    # Only gather at most 32 rows at a time. Never linearize an entire
    # source texture to sample a small tile. Wrap each neighbor at seams.
    for start in range(0, side * scale, 32):
        rows = slice(start, start + 32)
        x = (tx + c * a - s * b[rows]) % 1 * w
        y = (ty + s * a + c * b[rows]) % 1 * h
        if filter_mode == "Closest":
            samples[rows] = linearize(image, source[y.astype(int) % h, x.astype(int) % w])
            continue
        x -= 0.5
        y -= 0.5
        i, j = np.floor(x).astype(int), np.floor(y).astype(int)
        dx = (x - i).astype(np.float32)[..., None]
        dy = (y - j).astype(np.float32)[..., None]

        def line(row, i=i, dx=dx):
            left = linearize(image, source[row, i % w])
            right = linearize(image, source[row, (i + 1) % w])
            return left + dx * (right - left)

        bottom = line(j % h)
        values = bottom + dy * (line((j + 1) % h) - bottom)
        if scale == 1:
            samples[rows] = values
        else:
            samples[start // 2 : start // 2 + 16] = (
                values[::2, ::2] + values[::2, 1::2]
                + values[1::2, ::2] + values[1::2, 1::2]
            ) * 0.25
    return samples


def plain_uv(socket, images):
    if not socket.is_linked:
        images.check_uv("", plain=True)
        return True
    node = socket.links[0].from_node
    if node.mute:
        return False
    if node.type == "UVMAP":
        images.check_uv(node.uv_map, plain=True)
        return not node.from_instancer
    if (
        node.type != "MAPPING"
        or node.vector_type != "POINT"
        or not node.inputs[0].is_linked
        or any(s.is_linked for s in list(node.inputs)[1:])
    ):
        return False
    return (
        not any(node.inputs[1].default_value)
        and not any(node.inputs[2].default_value)
        and tuple(node.inputs[3].default_value) == (1, 1, 1)
        and plain_uv(node.inputs[0], images)
    )


def direct(socket, side, images, filtered=False):
    # Cap work per channel even when shared subgraphs expand exponentially.
    # Keeping all intermediate float tiles instead can exhaust atlas memory.
    sampled = images.sampled
    try:
        return _direct(socket, images, filtered, iter(range(128)))
    except NotImplementedError:
        # A partial expression discarded in favor of a bake doesn't count.
        images.sampled = sampled
        raise


def _direct(socket, images, filtered, budget):
    if next(budget, None) is None:
        raise NotImplementedError
    if not socket.is_linked:
        return np.atleast_1d(np.asarray(socket.default_value, np.float32))
    link = socket.links[0]
    node = link.from_node
    if node.mute:
        raise NotImplementedError
    if socket.type == "VALUE" and link.from_socket.type != "VALUE":
        raise NotImplementedError  # Cycles handles implicit RGB-to-value conversion.
    if node.type == "TEX_IMAGE":
        tile = images.texture(node, filtered)
        return tile[..., 3:] if link.from_socket.name == "Alpha" else tile
    if node.type == "SEPARATE_COLOR" and node.mode == "RGB":
        channel = list(node.outputs).index(link.from_socket)
        value = _direct(node.inputs[0], images, filtered, budget)
        if value.shape[-1] < 3:
            raise NotImplementedError
        return value[..., channel : channel + 1]
    if node.type == "MATH" and node.operation in ("MULTIPLY", "LESS_THAN", "SUBTRACT"):
        # A glTF alpha cutoff compares the filtered alpha channel to a threshold.
        filtered |= node.operation != "MULTIPLY"
        a = _direct(node.inputs[0], images, filtered, budget)
        b = _direct(node.inputs[1], images, filtered, budget)
        if a.shape[-1] != 1 or b.shape[-1] != 1:
            raise NotImplementedError
        if node.operation == "MULTIPLY":
            value = a * b
        else:
            value = a - b if node.operation == "SUBTRACT" else (a < b).astype(np.float32)
        return value.clip(0, 1) if node.use_clamp else value
    if (
        node.type == "MIX"
        and node.blend_type == "MULTIPLY"
        and node.data_type == "RGBA"
    ):
        a, b = [s for s in node.inputs if s.enabled and s.name in ("A", "B")]
        t = _direct(node.inputs[0], images, filtered, budget)
        if node.clamp_factor:
            t = t.clip(0, 1)
        left = _direct(a, images, filtered, budget)
        right = _direct(b, images, filtered, budget)
        value = left * (1 - t + t * right)
        return value.clip(0, 1) if node.clamp_result else value
    raise NotImplementedError(node.type)


def bake(mat, users, socket, side, normal, layer, combined=False):
    """Use Cycles for arbitrary upstream nodes. Always restore the original graph."""
    emit = not normal and not combined
    if emit:
        output, _ = surface(mat)
        if not output:
            raise ValueError(f"Missing surface for emission bake in {mat.name}")
        links = mat.node_tree.links
        previous = output.inputs["Surface"].links[0].from_socket
    if not layer:
        # A shader's implicit UV comes from its render layer. The bake must
        # still write into the active layer exported with the mesh.
        active = [o.data.uv_layers.active for o in users if o.type == "MESH"]
        if any(uv and not uv.active_render for uv in active):
            names = {uv.name for uv in active if uv}
            if len(names) != 1 or len(active) != len(users) or not all(active):
                raise ValueError("Material bake needs matching active UV layers")
            layer = names.pop()
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    runpy.run_path(str(Path(__file__).with_name("cycles_device.py")))["configure"](
        scene
    )
    scene.cycles.samples = 32 if combined else 1
    if combined:
        scene.cycles.use_denoising = False
    image = bpy.data.images.new("BRC bake", side, side, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    temporary = []
    sink = None
    try:
        # Blender requires an active texture on every used material.
        for m in {
            slot.material
            for obj in users
            for slot in obj.material_slots
            if slot.material and slot.material.use_nodes
        }:
            nodes = m.node_tree.nodes
            old = nodes.active
            node = nodes.new("ShaderNodeTexImage")
            if not combined and m != mat and not sink:
                sink = bpy.data.images.new("Unused bake target", side, side)
            node.image = image if combined or m == mat else sink
            nodes.active = node
            temporary.append((nodes, node, old))
        if emit:
            nodes = mat.node_tree.nodes
            old = nodes.active
            emission = nodes.new("ShaderNodeEmission")
            temporary.append((nodes, emission, old))
            source = socket.links[0].from_socket
            if socket.type == "VALUE" and source.type != "VALUE":
                # Route through a float socket so Cycles applies the original
                # color-to-value conversion before broadcasting to RGB.
                scalar = nodes.new("ShaderNodeMath")
                temporary.append((nodes, scalar, old))
                scalar.operation = "MULTIPLY"
                scalar.inputs[1].default_value = 1.0
                links.new(source, scalar.inputs[0])
                source = scalar.outputs[0]
            links.new(source, emission.inputs[0])
            links.new(emission.outputs[0], output.inputs["Surface"])
            nodes.active = old
        bpy.ops.object.select_all(action="DESELECT")
        for obj in users:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = users[0]
        if "FINISHED" not in bpy.ops.object.bake(
            type="COMBINED" if combined else "NORMAL" if normal else "EMIT",
            uv_layer=layer,
            margin=8,
            margin_type="EXTEND",
            use_clear=True,
            use_selected_to_active=False,
        ):
            raise ValueError("Cycles bake failed")
        return pixels(image, side)
    finally:
        if emit:
            links.new(previous, output.inputs["Surface"])
        for nodes, node, old in reversed(temporary):
            nodes.remove(node)
            nodes.active = old
        bpy.data.images.remove(image)
        if sink:
            bpy.data.images.remove(sink)


def evaluate(mat, node, users, side, issues, layer, images, depth=0):
    name = mat.name if mat else "<default>"
    shader = node.type if node and not node.mute else None

    def channel(s, count=1):
        try:
            if layer and images.bounds is None and s.is_linked:
                raise NotImplementedError
            return direct(s, side, images)[..., :count]
        except NotImplementedError:
            value = bake(mat, users, s, side, False, layer)
            issues.append({"code": "cycles_bake", "material": name, "channel": s.name})
            return value[..., :count]

    if (
        shader == "MIX_SHADER"
        and depth < 5
        and all(s.is_linked for s in list(node.inputs)[1:])
    ):
        a, b = [
            evaluate(
                mat, s.links[0].from_node, users, side, issues, layer, images, depth + 1
            )
            for s in list(node.inputs)[1:]
        ]
        factor = channel(node.inputs[0]).clip(0, 1)
        # Premultiply only for blending. SurfaceAppearance takes straight alpha.
        left = (1 - factor) * a[..., 3:4]
        right = factor * b[..., 3:4]
        alpha = left + right
        tile = (a * left + b * right) / np.maximum(alpha, 1e-8)
        tile[..., 3:4] = alpha
        issues.append({"code": "flattened_mix", "material": name})
        return tile
    tile = np.ones((side, side, 10), np.float32)
    tile[..., :4] = mat.diffuse_color if mat else (0.8, 0.8, 0.8, 1)
    tile[..., 4:7] = (0.5, 0.5, 1)
    tile[..., 7:9] = (mat.metallic, mat.roughness) if mat else (0, 0.5)
    tile[..., 9] = 0
    if shader == "BSDF_TRANSPARENT":
        tile[..., 3] = 0
    elif shader in (
        "BSDF_PRINCIPLED",
        "BSDF_DIFFUSE",
        "EMISSION",
        "BSDF_GLASS",
        "BSDF_ANISOTROPIC",
    ):
        for label, start, count in [
            ("Base Color" if node.type == "BSDF_PRINCIPLED" else "Color", 0, 3),
            ("Alpha", 3, 1),
            ("Normal", 4, 3),
            ("Metallic", 7, 1),
            ("Roughness", 8, 1),
        ]:
            s = node.inputs.get(label)
            if s is None or (label == "Normal" and not s.is_linked):
                continue
            try:
                if layer and images.bounds is None and s.is_linked:
                    raise NotImplementedError
                if label == "Normal":
                    nm = s.links[0].from_node
                    if (
                        nm.type != "NORMAL_MAP"
                        or nm.mute
                        or nm.space != "TANGENT"
                        or nm.inputs["Strength"].is_linked
                    ):
                        raise NotImplementedError
                    images.check_uv(nm.uv_map, plain=not layer and not nm.uv_map)
                    value = direct(nm.inputs["Color"], side, images)[..., :3] * 2 - 1
                    value[..., :2] *= nm.inputs["Strength"].default_value
                    value = 0.5 + 0.5 * value / np.maximum(
                        np.linalg.norm(value, axis=-1, keepdims=True), 1e-8
                    )
                else:
                    value = direct(s, side, images)
            except NotImplementedError:
                value = bake(mat, users, s, side, label == "Normal", layer)
                issues.append(
                    {"code": "cycles_bake", "material": name, "channel": label}
                )
            tile[..., start : start + count] = value[..., :count]
        if node.type == "EMISSION":
            tile[..., 9:10] = channel(node.inputs["Strength"])
        elif node.type == "BSDF_GLASS":
            tile[..., 3] *= 0.12
            issues.append({"code": "approximate_glass", "material": name})
        elif node.type == "BSDF_ANISOTROPIC":
            tile[..., 7] = 1
            issues.append({"code": "approximate_gloss", "material": name})
        elif node.type == "BSDF_PRINCIPLED":
            for key in (
                "Transmission Weight",
                "Coat Weight",
                "Sheen Weight",
                "Emission Strength",
            ):
                s = node.inputs[key]
                if s.is_linked or s.default_value:
                    weight = channel(s).clip(0, 1)
                    if key == "Transmission Weight":
                        tile[..., 3:4] *= 1 - 0.88 * weight
                    elif key == "Coat Weight":
                        rough = channel(node.inputs["Coat Roughness"])
                        tile[..., 8:9] += weight * (rough - tile[..., 8:9])
                    elif key == "Sheen Weight":
                        tint = channel(node.inputs["Sheen Tint"], 3)
                        tile[..., :3] += weight * 0.15 * (tint - tile[..., :3])
                    else:
                        color = channel(node.inputs["Emission Color"], 3)
                        peak = color.max(axis=-1, keepdims=True)
                        if not np.any(peak > 0):
                            continue
                        tile[..., 9:10] = weight * peak
                        tile[..., :3] += weight * (color - tile[..., :3] * peak)
                    issues.append(
                        {"code": "approximate_lobe", "material": name, "channel": key}
                    )
    elif mat and mat.use_nodes:
        issues.append(
            {
                "code": "fallback_surface",
                "material": name,
                "shader": node.type if node else None,
                **({"muted": True} if node and node.mute else {}),
            }
        )
    return tile


def encode(tile):
    c = tile[..., :3].clip(0, 1)
    tile[..., :3] = np.where(c <= 0.0031308, 12.92 * c, 1.055 * c ** (1 / 2.4) - 0.055)
    return (tile.clip(0, 1) * 255 + 0.5).astype(np.uint8)


def atlas(materials, side, out, issues, tiled, combined=False, profiles=None, bounds=None):
    if combined:
        users = list(
            dict.fromkeys(o for objects in materials.values() for o in objects)
        )
        mat = next(iter(materials))
        tile = np.zeros((side, side, 10), np.float32)
        tile[..., :3] = bake(mat, users, None, side, False, tiled[mat], True)[..., :3]
        tile[..., 3:] = [1, 0.5, 0.5, 1, 0, 1, 1]
        encode(tile).tofile(out / "atlas.bin")
        issues.append({"code": "static_combined", "samples": 32, "opaque": True})
        return [
            {
                "name": m.name,
                "rect": [0, 0, side],
                "double_sided": not m.use_backface_culling,
            }
            for m in materials
        ]
    grid = math.ceil(math.sqrt(len(materials)))
    stride = side // grid
    if stride < 8:
        raise ValueError("Increase --atlas-size for this many materials")
    w = stride - 4
    maps = np.empty((side, side, 10), np.uint8)
    tiles = []
    for i, (mat, users) in enumerate(materials.items()):
        x, y = i % grid * stride, i // grid * stride
        images = TileImages(w, profiles, users, bounds.get(mat) if bounds else None)
        tile = encode(
            evaluate(mat, surface(mat)[1], users, w, issues, tiled.get(mat, ""), images)
        )
        if images.sampled:
            issues.append({"code": "sampled_uv_texture", "material": mat.name})
        if not i:
            maps[:] = tile[0, 0]
        maps[y : y + stride, x : x + stride] = np.pad(
            tile, ((2, 2), (2, 2), (0, 0)), mode="edge"
        )
        tiles.append(
            {
                "name": mat.name if mat else "<default>",
                "rect": [x + 2, y + 2, w],
                "double_sided": not (mat and mat.use_backface_culling),
            }
        )
    maps.tofile(out / "atlas.bin")
    return tiles
