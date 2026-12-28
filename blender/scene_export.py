"""Headless Blender 4.5 scene bridge. No model-specific extraction code."""

import hashlib
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).parent))
from material_audit import (
    StaticExportError,
    audit,
    audit_issues,
    check_static_export,
    source_blockers,
)
from scene_dynamics import (
    bone_key,
    cloth,
    collider_sample,
    collider_tracks,
    matrix,
    skin,
    verify_skin,
)
from scene_lamps import finish_lamps, sample_lamp
from scene_materials import (
    ProfileImages,
    atlas,
    full_atlas_tiles,
    simplify_material,
    surface,
)

BASIS = Matrix.Rotation(math.radians(18), 4, "X") @ Matrix.Rotation(
    math.radians(-28), 4, "Z"
)
BASIS = Matrix.Rotation(math.radians(-90), 4, "X") @ BASIS


def load(path, clip):
    if path.suffix.lower() == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=str(path), disable_bone_shape=True)
    scene = bpy.context.scene
    for image in bpy.data.images:
        if (
            image.source == "FILE"
            and not image.packed_file
            and not Path(bpy.path.abspath(image.filepath)).is_file()
        ):
            raise ValueError(f"Missing image {image.filepath}")
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    if clip:
        action = bpy.data.actions[clip]
        rigs = [obj for obj in scene.objects if obj.type == "ARMATURE"]
        if len(rigs) != 1 or len(action.slots) != 1:
            raise ValueError("--clip requires a single rig and action slot")
        anim = rigs[0].animation_data_create()
        anim.use_nla = False
        anim.action = action
        anim.action_slot = action.slots[0]
    return scene


def array(collection, key, width, dtype=np.float32):
    data = np.empty(len(collection) * width, dtype=dtype)
    collection.foreach_get(key, data)
    return data.reshape(-1, width)


def uses_image(mat):
    """Follow shader inputs from the exported surface, ignoring orphan nodes."""
    _, shader = surface(mat)
    stack = [shader] if shader else []
    seen = set()
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        if node.type == "TEX_IMAGE" and not node.mute:
            return True
        for socket in node.inputs:
            if socket.enabled and socket.is_linked:
                stack.extend(link.from_node for link in socket.links if not link.is_muted)
    return False


def unwrap_repeats(materials, issues):
    """Keep the original render UVs for shader lookups and bake into a second UV set."""
    bounds = {}
    for mat, objects in materials.items():
        if not uses_image(mat):
            continue
        if any(o.type != "MESH" or not o.data.uv_layers for o in objects):
            continue
        lo, hi = np.full(2, np.inf), np.full(2, -np.inf)
        for obj in objects:
            data = obj.data
            slots = [i for i, s in enumerate(obj.material_slots) if s.material == mat]
            which = np.isin(
                array(data.polygons, "material_index", 1, np.int32).ravel(), slots
            )
            mask = np.repeat(
                which, array(data.polygons, "loop_total", 1, np.int32).ravel()
            )
            uv = array(data.uv_layers.active.data, "uv", 2)[mask]
            if len(uv):
                lo, hi = np.minimum(lo, uv.min(0)), np.maximum(hi, uv.max(0))
        if np.any(lo < -0.0001) or np.any(hi > 1.0001):
            span = np.maximum(hi - lo, 0.0001)
            bounds[mat] = (lo, span)
            issues.append(
                {"code": "tiled_uv", "material": mat.name, "extent": span.tolist()}
            )
    layer = "__brc_bake"
    affected = {o for mat in bounds for o in materials[mat]}
    while any(layer in o.data.uv_layers for o in affected):
        layer += "_"
    for obj in affected:
        if obj.data.users > 1:
            obj.data = obj.data.copy()
        data = obj.data
        original = data.uv_layers.active.name
        render = next((uv.name for uv in data.uv_layers if uv.active_render), original)
        uv = array(data.uv_layers.active.data, "uv", 2)
        ids = np.repeat(
            array(data.polygons, "material_index", 1, np.int32).ravel(),
            array(data.polygons, "loop_total", 1, np.int32).ravel(),
        )
        for i, slot in enumerate(obj.material_slots):
            if slot.material in bounds:
                lo, span = bounds[slot.material]
                mask = ids == i
                uv[mask] = (uv[mask] - lo) / span
        dest = data.uv_layers.new(name=layer)
        dest.data.foreach_set("uv", uv.ravel())
        data.uv_layers.active = data.uv_layers[original]
        data.uv_layers[render].active_render = True
    return {m: layer for m in bounds}, {o: layer for o in affected}, bounds


@dataclass
class Topology:
    ids: np.ndarray
    polygons: np.ndarray
    tri: np.ndarray
    slots: np.ndarray
    mirrored: bool
    first: np.ndarray
    remap: np.ndarray

    def check(self, mesh, transform, name, t):
        if (transform.to_3x3().determinant() < 0) != self.mirrored:
            raise ValueError(f"Changing winding on {name} at {t}")
        mesh.calc_loop_triangles()
        # Retain bind diagonals on deformed quads, but not changed face boundaries.
        if (
            not np.array_equal(
                self.ids, array(mesh.loops, "vertex_index", 1, np.int32).ravel()
            )
            or not np.array_equal(
                self.polygons, array(mesh.polygons, "loop_total", 1, np.int32)
            )
            or not np.array_equal(
                self.slots,
                array(mesh.loop_triangles, "material_index", 1, np.int32).ravel(),
            )
        ):
            raise ValueError(f"Changing topology on {name} at {t}")

    def split_normals(self, normals, record, targets):
        if len(self.first) == len(self.ids) or np.array_equal(
            normals, normals[self.first[self.remap]]
        ):
            return
        # A flat seam opened after bind. Switch this mesh to loop indices once,
        # including earlier samples, so later splits need no more rewrites.
        for group, slot in zip(record["groups"], np.unique(self.slots)):
            group["indices"] = self.tri[self.slots == slot].ravel().tolist()
        record["uv"] = [record["uv"][i] for i in self.remap]
        if record["skin"]:
            for key in ("vertices", "weights"):
                record["skin"][key] = [record["skin"][key][i] for i in self.remap]
        for j, k in record["samples"]:
            filename = f"{j}-{k}.bin"
            sample = np.fromfile(targets[0][0] / filename, dtype="<f4").reshape(-1, 6)
            expanded = sample[self.remap]
            for directory, _ in targets:
                expanded.tofile(directory / filename)
        self.first = np.arange(len(self.ids))


def extract(obj, mesh, transform, mat_ids, issues, layer):
    mesh.calc_loop_triangles()
    triangles = mesh.loop_triangles
    if not triangles:
        return None
    ids = array(mesh.loops, "vertex_index", 1, np.int32).ravel()
    tri = array(triangles, "loops", 3, np.int32)
    slots = array(triangles, "material_index", 1, np.int32).ravel()
    mirrored = transform.to_3x3().determinant() < 0
    if mirrored:
        tri = tri[:, ::-1]
    source = mesh.uv_layers[layer] if layer else mesh.uv_layers.active
    uv = array(source.data, "uv", 2) if source else np.zeros((len(ids), 2), np.float32)
    uv[:, 1] = 1 - uv[:, 1]
    normals = array(mesh.corner_normals, "vector", 3)
    # Share vertices only when both split normals and UVs agree.
    keys = np.column_stack((ids, uv.view(np.int32), normals.view(np.int32)))
    _, first, remap = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    groups = []
    for slot in np.unique(slots):
        mat = (
            obj.material_slots[slot].material
            if slot < len(obj.material_slots)
            else None
        )
        if mat not in mat_ids:
            raise ValueError(f"Generated material missing on {obj.name}")
        loops = tri[slots == slot]
        if uses_image(mat):
            coords = uv[loops]
            if np.any((coords < -0.0001) | (coords > 1.0001)):
                issues.append(
                    {"code": "uv_clamped", "object": obj.name, "material": mat_ids[mat]}
                )
            del coords
        faces = remap.ravel()[loops]
        groups.append({"material": mat_ids[mat], "indices": faces.ravel().tolist()})
    return {
        "name": obj.name,
        "groups": groups,
        "uv": uv[first].clip(0, 1).round(7).tolist(),
        "samples": [],
    }, Topology(
        ids, array(mesh.polygons, "loop_total", 1, np.int32),
        tri, slots, mirrored, first, remap.ravel(),
    )


def camera_basis(meshes, materials):
    # A one-sided sheet can face away from the inspection camera. Pick the side
    # using only the source normals, before sampling geometry or rendering.
    if any(not m or not m.use_backface_culling for m in materials):
        return BASIS
    for obj in meshes:
        if obj.type != "MESH" or not obj.data.polygons:
            return BASIS
        axis = (BASIS @ obj.matrix_world).to_3x3().inverted_safe().col[2]
        if np.any(array(obj.data.polygons, "normal", 3) @ np.array(axis) > 1e-6):
            return BASIS
    return Matrix.Diagonal((-1, 1, -1, 1)) @ BASIS


def unwrap_static(meshes, side, fit=False):
    """Pack a second UV set across objects, preserving material input coordinates."""
    layer = "__brc_combined"
    if any(o.type != "MESH" or not o.data.polygons for o in meshes):
        raise ValueError("Combined lighting requires polygon meshes")
    while any(layer in o.data.uv_layers for o in meshes):
        layer += "_"
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
        if o.data.users > 1:
            o.data = o.data.copy()
        layers = o.data.uv_layers
        # On a reloaded mesh, adding a layer can relocate the UV collection.
        # Keep the name so the render flag is written through a live RNA handle.
        render = next((uv.name for uv in layers if uv.active_render), layers.active.name)
        layers.active = layers.new(name=layer)
        layers[render].active_render = True
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    if fit:
        bpy.ops.uv.smart_project(
            angle_limit=math.radians(48), island_margin=0.006, correct_aspect=False
        )
    else:
        bpy.ops.uv.smart_project(island_margin=0.015)
    bpy.ops.object.mode_set(mode="OBJECT")
    for obj in meshes:
        dest = obj.data.uv_layers[layer]
        uv = array(dest.data, "uv", 2)
        # Roblox wraps at the atlas boundary, even for the outermost islands.
        uv = uv * (1 - 4 / side) + 2 / side
        dest.data.foreach_set("uv", uv.ravel())
    return layer


def export(
    path,
    out,
    times,
    side,
    clip=None,
    combined=False,
    strict=False,
    fit=False,
    *,
    profiles=(),
    fit_search=False,
    fit_glb=False,
    prefer_glb=False,
):
    targets = [(out, side), *profiles]
    scene = load(path, clip)
    times = times or [scene.frame_current]
    # Selection must agree with the requested pose even if the file was saved
    # at a different frame. The sampling loop still steps through simulation.
    if scene.frame_current != times[0] or scene.frame_subframe:
        scene.frame_set(times[0])
    issues, materials = [], {}
    visible = [o for o in bpy.context.view_layer.objects if o.visible_get()]
    objects = [o for o in visible if not o.hide_render]
    light_objects = [] if combined or fit else [o for o in visible if o.type == "LIGHT"]
    mesh_types = {"MESH", "CURVE", "SURFACE", "FONT", "META"}
    meshes = [o for o in objects if o.type in mesh_types]
    visibility = {}
    uv_digests = {}
    if len(times) > 1:
        selected_meshes = set(meshes)
        visibility = {
            o: o in selected_meshes for o in bpy.context.view_layer.objects
            if o.type in mesh_types
        }
    for obj in meshes:
        if obj.type == "MESH" and not obj.data.uv_layers and obj.data.polygons:
            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.smart_project(island_margin=0.02)
            bpy.ops.object.mode_set(mode="OBJECT")
            issues.append({"code": "generated_uv", "object": obj.name})
        for mat in dict.fromkeys([s.material for s in obj.material_slots] or [None]):
            materials.setdefault(mat, []).append(obj)
    if not meshes:
        raise ValueError("No visible mesh or curve objects")
    if not combined and not fit:
        for m in materials:
            simplify_material(m, issues)
    if strict:
        blockers = audit(path, materials, issues)
        if blockers:
            (out / "material-blockers.json").write_text(json.dumps(blockers))
            raise ValueError("Unsupported native material inputs")
    for o in objects:
        if o.type in ("VOLUME", "GREASEPENCIL", "CURVES", "POINTCLOUD") or o.is_instancer:
            issues.append(
                {"code": "unsupported_object", "object": o.name, "kind": o.type}
            )
    glb_blocker = None
    if fit_glb:
        try:
            check_static_export(bpy.context.view_layer.objects, meshes, materials, issues)
        except StaticExportError as error:
            if not prefer_glb:
                raise ValueError(str(error)) from None
            glb_blocker = str(error)
    mat_ids = {m: i for i, m in enumerate(materials)}
    bounds = {}
    if combined or fit:
        if len(times) != 1 or any(not m or not m.use_nodes for m in materials):
            raise ValueError("Combined lighting requires one sample and node materials")
        layer = unwrap_static(meshes, side, fit)
        tiled, layers = {m: layer for m in materials}, {o: layer for o in meshes}
    else:
        tiled, layers, bounds = unwrap_repeats(materials, issues)
    basis = camera_basis(meshes, materials)
    if basis != BASIS:
        issues.append({"code": "reverse_view"})
    tracks, bones, particles, colliders = {}, {}, [], {}
    bone_owners = {}
    lamps = {}
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    previous = min(scene.frame_start, times[0]) - 1
    simulated = any(
        o.particle_systems
        or any(m.type in ("CLOTH", "SOFT_BODY", "FLUID") for m in o.modifiers)
        for o in objects
    )
    if simulated and times[-1] - previous > 10000:
        raise ValueError("Simulation exceeds 10000 steps")
    for k, t in enumerate(times):
        for frame in range(previous + 1 if simulated else t, t + 1):
            scene.frame_set(frame)
        previous = t
        graph = bpy.context.evaluated_depsgraph_get()
        # Playback has one mesh list and UV set. Report the first mismatch
        # per object, including objects hidden at the first sample.
        if k:
            for obj, included in list(visibility.items()):
                if (not obj.hide_render and obj.visible_get()) != included:
                    issues.append({
                        "code": "unsupported_animated_visibility", "object": obj.name, "frame": t
                    })
                    del visibility[obj]
        points = []
        for light in light_objects:
            evaluated = light.evaluated_get(graph)
            sample_lamp(lamps, evaluated, basis @ evaluated.matrix_world)
        for j, obj in enumerate(objects):
            if obj.type == "LIGHT":
                continue
            evaluated = obj.evaluated_get(graph)
            transform = basis @ evaluated.matrix_world
            if obj.type == "ARMATURE":
                for bone in evaluated.pose.bones:
                    key = bone_key(bone_owners, obj, bone.name)
                    record = bones.setdefault(
                        key,
                        {
                            "parent": obj.name + "/" + bone.parent.name
                            if bone.parent
                            else "",
                            "poses": [],
                        },
                    )
                    record["poses"].append(matrix(transform @ bone.matrix, 7))
            for s, system in enumerate(evaluated.particle_systems):
                if system.settings.type != "EMITTER":
                    if not k:
                        issues.append(
                            {"code": "unsupported_particles", "object": obj.name}
                        )
                    continue
                for p, particle in enumerate(system.particles):
                    if particle.alive_state == "ALIVE":
                        pos = np.array(basis @ particle.location)
                        lo, hi = (
                            np.minimum(lo, pos - particle.size),
                            np.maximum(hi, pos + particle.size),
                        )
                        points.append([f"{j}/{s}/{p}", *pos, particle.size])
            if obj not in meshes:
                continue
            mesh = evaluated.to_mesh()
            try:
                if k == 0:
                    part = extract(
                        obj, mesh, transform, mat_ids, issues, layers.get(obj)
                    )
                    if part is not None:
                        tracks[j] = part
                if j not in tracks:
                    if mesh.polygons:
                        raise ValueError(f"Changing topology on {obj.name} at {t}")
                    continue
                record, topology = tracks[j]
                if len(times) > 1 and (not k or j in uv_digests):
                    layer_uv = mesh.uv_layers.active
                    digest = (
                        hashlib.sha256(array(layer_uv.data, "uv", 2)).digest()
                        if layer_uv else None
                    )
                    if not k:
                        uv_digests[j] = digest
                    elif digest != uv_digests[j]:
                        issues.append({
                            "code": "unsupported_animated_uv", "object": obj.name, "frame": t
                        })
                        del uv_digests[j]
                ids = topology.ids
                if not k:
                    first = topology.first
                    record["cloth"] = cloth(obj, ids[first], issues)
                    record["skin"] = (
                        None
                        if record["cloth"]
                        else skin(obj, transform, ids[first], first, basis, issues, bone_owners)
                    )
                    if record["cloth"]:
                        settings = next(
                            m.collision_settings
                            for m in obj.modifiers
                            if m.type == "CLOTH" and m.show_viewport
                        )
                        if settings.use_self_collision:
                            record["self_distance"] = float(settings.self_distance_min)
                else:
                    topology.check(mesh, transform, obj.name, t)
                normals = array(mesh.corner_normals, "vector", 3)
                # Live cloth reduction uses the bind vertices to choose pins and
                # constraints. Keep sampling their original corners as folds form.
                if k and not record["cloth"]:
                    topology.split_normals(normals, record, targets)
                first = topology.first
                local = array(mesh.vertices, "co", 3)
                if any(
                    m.type == "COLLISION" and m.show_viewport for m in obj.modifiers
                ):
                    colliders.setdefault(obj.name, []).append(
                        collider_sample(local, transform, topology)
                    )
                v = local[ids[first]]
                del local
                v = v @ np.array(transform.to_3x3(), np.float32).T + np.array(
                    transform.translation, np.float32
                )
                n = normals[first] @ np.array(
                    transform.to_3x3().inverted_safe(), np.float32
                )
                n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-10)
                if not np.isfinite(v).all() or not np.isfinite(n).all():
                    raise ValueError(f"Nonfinite geometry on {obj.name} at {t}")
                lo, hi = np.minimum(lo, v.min(0)), np.maximum(hi, v.max(0))
                sample = np.column_stack((v, n))
                # Use source object and sample indices, never names, for local filenames.
                vertices = sample.astype("<f4", copy=False)
                for directory, _ in targets:
                    vertices.tofile(directory / f"{j}-{k}.bin")
                record["samples"].append([j, k])
                if k + 1 == len(times):
                    tracks[j] = record, None
            finally:
                evaluated.to_mesh_clear()
        particles.append(points)
    if not tracks or max(hi - lo) < 1e-9:
        raise ValueError("Empty or collapsed geometry")
    scene.frame_set(times[0])
    center, scale = (lo + hi) / 2, 3.65 / max(hi - lo)
    for record, _ in tracks.values():
        verify_skin(record, bones, center, scale, out, issues)
        if "self_distance" in record:
            record["self_distance"] *= scale
    obstacles = collider_tracks(
        colliders,
        center,
        scale,
        len(times),
        issues,
        {r["name"]: r for r, _ in tracks.values()},
    )
    samples = []
    if fit:
        from light_fit import probes

        samples = probes(
            scene, materials, meshes, layer, side, out, basis, center, scale
        )
        tiles = full_atlas_tiles(materials, side)
        issues.append(
            {"code": "studio_light_fit", "probes": len(samples), "opaque": True}
        )
    # finish_lamps consumes the sampled keys. Keep its diagnostics after
    # each target's atlas diagnostics, just as in an independent export.
    lamp_issues = []
    light_tracks = finish_lamps(lamps, float(scale), lamp_issues)
    if prefer_glb:
        # Match the stage checks even if no target atlas fits. A collider
        # can be represented as a track or as a flag on the extracted mesh.
        if not glb_blocker:
            if bones:
                glb_blocker = "Static GLB cannot include a rig"
            elif obstacles or any(r.get("mesh_collider") for r, _ in tracks.values()):
                glb_blocker = "Static GLB cannot include colliders"
            elif samples or any(particles) or any(
                r.get("skin") or r.get("cloth") for r, _ in tracks.values()
            ):
                glb_blocker = "Static GLB cannot include simulation, skinning or probes"
            elif light_tracks:
                glb_blocker = "Static GLB cannot include scene lights"
        # An empty marker confirms the bridge performed the automatic audit.
        (out / "glb-blocker").write_text(glb_blocker or "", encoding="utf8")
    elif fit_glb and light_tracks:
        lamp_issues.append({"code": "ignored_lights", "count": len(light_tracks)})
    if profiles:
        engine = scene.render.engine
        device, count = scene.cycles.device, scene.cycles.samples
        active = bpy.context.view_layer.objects.active
        selected = tuple(bpy.context.selected_objects)
    tiles_by_size = ProfileImages(targets, len(materials)) if fit_search and profiles else None
    source_issues = None
    result = None
    for index, (directory, size) in enumerate(targets):
        if fit_search and size // math.ceil(math.sqrt(len(materials))) < 8:
            (directory / "atlas-too-small").touch()
            continue
        diagnostics = issues.copy()
        if not fit:
            tiles = atlas(materials, size, directory, diagnostics, tiled, combined, tiles_by_size, bounds)
        diagnostics.extend(lamp_issues)
        if source_issues is None:
            source_issues = source_blockers(path, materials)
        result = {
            "lamps": light_tracks,
            "probes": samples,
            "material_audit": audit_issues(source_issues, diagnostics),
            "size": size,
            "obstacles": obstacles,
            "colliders": [
                [*o["keys"][0][:3], o["keys"][0][7]]
                for o in obstacles
                if o["shape"] == "sphere"
            ],
            "tiles": tiles,
            "objects": [r for r, _ in tracks.values()],
            "issues": diagnostics,
            "basis": [list(row) for row in basis],
            "center": center.tolist(),
            "scale": scale,
            "times": times,
            "fps": scene.render.fps / scene.render.fps_base,
            "bones": bones,
            "particles": particles,
            "clips": [a.name for a in bpy.data.actions],
        }
        if fit_glb and not glb_blocker:
            units = scene.unit_settings
            result["meters_per_unit"] = units.scale_length if units.system != "NONE" else 1.0
        (directory / "scene.brcstage").write_text(
            json.dumps(result, separators=(",", ":"), allow_nan=False), encoding="utf8"
        )
        # Cycles restores temporary nodes, but changes render settings and
        # selection. Restore the source state before the next atlas. An
        # exception exits the Blender child and discards the whole batch.
        if index + 1 < len(targets) and any(
            issue["code"] == "cycles_bake" for issue in diagnostics
        ):
            scene.render.engine = engine
            scene.cycles.device, scene.cycles.samples = device, count
            bpy.ops.object.select_all(action="DESELECT")
            for obj in selected:
                obj.select_set(True)
            bpy.context.view_layer.objects.active = active
            bpy.context.view_layer.update()
    return result


def export_batch(path):
    requests = json.loads(Path(path).read_bytes())
    if isinstance(requests, dict):
        first, *others = requests["profiles"]
        source, directory, frames, side, clip = first
        profiles = []
        for other, dest, times, size, action in others:
            if (source, frames, clip) != (other, times, action):
                raise ValueError("Profiles must use one Blender evaluation")
            profiles.append((Path(dest), size))
        export(Path(source), Path(directory), frames, side, clip, profiles=profiles,
               fit_search=requests.get("fit_search", False), fit_glb=requests.get("fit_glb", False),
               prefer_glb=requests.get("prefer_glb", False))
        return
    for source, directory, frames, side, clip in requests:
        export(Path(source), Path(directory), frames, side, clip)


if __name__ == "__main__" and sys.argv[sys.argv.index("--") + 1] == "--stream":
    # One caller owns this process. A failed export terminates it via
    # --python-exit-code so no subsequent request inherits partial state.
    for line in sys.stdin.buffer:
        try:
            export_batch(json.loads(line))
        except Exception:
            import traceback

            traceback.print_exc(file=sys.stdout)
            sys.stdout.flush()
            raise
        print("\nBRC_BATCH_COMPLETE", flush=True)
elif __name__ == "__main__" and sys.argv[sys.argv.index("--") + 1] == "--batch":
    export_batch(sys.argv[sys.argv.index("--") + 2])
elif __name__ == "__main__" and sys.argv[sys.argv.index("--") + 1] == "--timeline":
    bpy.ops.wm.open_mainfile(filepath=sys.argv[-1], load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    print("\nBRC_TIMELINE " + json.dumps(dict(
        op="timeline", frame_start=scene.frame_start, frame_end=scene.frame_end,
        frame_step=scene.frame_step, saved_frame=scene.frame_current,
        fps=scene.render.fps / scene.render.fps_base,
    )), flush=True)
elif __name__ == "__main__":
    source, directory, frames, side, clip, *mode = sys.argv[sys.argv.index("--") + 1 :]
    export(
        Path(source),
        Path(directory),
        json.loads(frames),
        int(side),
        clip,
        mode == ["combined"],
        mode == ["strict"],
        mode == ["fit"],
    )
