"""Audit source semantics that a fixed Roblox PBR map set cannot express."""

import json
import struct
from pathlib import Path

from scene_materials import active_link, surface


def gltf_features(source):
    path = Path(source)
    if path.suffix.lower() == ".blend":
        return set()
    if path.suffix.lower() == ".glb":
        with path.open("rb") as stream:
            header = stream.read(20)
            _, version, _, size, kind = struct.unpack("<4sIII4s", header)
            if version != 2 or kind != b"JSON":
                raise ValueError("Missing GLB 2.0 JSON chunk")
            data = json.loads(stream.read(size))
    else:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    # Blender may discard unsupported extensions before the node tree exists.
    blockers = {
        s for s in data.get("extensionsUsed", []) if s.startswith("KHR_materials_")
    }
    for m in data.get("materials", []):
        blockers.update(m.get("extensions", {}))
        if m.get("alphaMode") == "MASK":
            blockers.add("alpha cutoff")
        if "occlusionTexture" in m:
            blockers.add("occlusionTexture")
    return blockers


class StaticExportError(ValueError):
    """A known limitation of static GLB export, separate from evaluation errors."""


def check_static_export(objects, meshes, materials, issues):
    """Reject dynamic data and hidden opacity before sampling a single frame."""
    def check_animation(data):
        tracks = getattr(data, "animation_data", None)
        if tracks and (tracks.action or tracks.drivers or tracks.nla_tracks):
            raise StaticExportError(f"Static GLB cannot export animation on {data.name}")

    # Neither output can recover geometry omitted by the extractor. Check
    # this before any recoverable animation or material incompatibility.
    if any(issue["code"] == "unsupported_object" for issue in issues):
        raise ValueError("Static GLB requires realized mesh objects without hair, volumes or strokes")

    def drives_transform(child, driver):
        return child.parent_type in {"VERTEX", "VERTEX_3"} or (
            driver.type == "CURVE" and driver.data.use_path
        )

    def check_modifiers(obj, *, exported):
        for modifier in obj.modifiers:
            # to_mesh() reads the viewport and cannot include unrealized
            # instances. A module built from the same mesh would lose them too.
            if modifier.show_render != modifier.show_viewport:
                raise ValueError(f"Static GLB requires matching render and viewport modifiers on {obj.name}")
            if exported and modifier.show_viewport and modifier.type == "NODES":
                raise ValueError(f"Static GLB requires realizing instances and applying Geometry Nodes on {obj.name}")

    for obj in meshes:
        check_modifiers(obj, exported=True)
        # A hidden parent's evaluated geometry can move a visible descendant.
        child = obj
        while driver := child.parent:
            if drives_transform(child, driver):
                check_modifiers(driver, exported=False)
            child = driver

    # Inspect potentially animated visibility before using the saved frame's
    # filtered set. Hidden geometry can become visible later in the timeline.
    for obj in objects:
        if obj.type not in {"CAMERA", "LIGHT", "SPEAKER", "EMPTY"} or obj.is_instancer:
            check_animation(obj)

    def check_geometry(obj):
        check_animation(obj.data)
        if getattr(obj.data, "shape_keys", None) or obj.particle_systems or any(
            mod.show_viewport and mod.type in {
                "ARMATURE", "BUILD", "CLOTH", "SOFT_BODY", "DYNAMIC_PAINT", "FLUID",
                "WAVE", "OCEAN", "EXPLODE", "PARTICLE_INSTANCE", "MESH_DEFORM",
                "PARTICLE_SYSTEM", "NODES", "MESH_CACHE", "MESH_SEQUENCE_CACHE",
            }
            for mod in obj.modifiers
        ):
            raise StaticExportError(f"Static GLB requires applied static geometry on {obj.name}")
        for modifier in obj.modifiers:
            if not modifier.show_viewport:
                continue
            # A static-looking mesh can be driven by another object, e.g.
            # an animated Hook target. Require a self-contained modifier stack.
            for prop in modifier.bl_rna.properties:
                if prop.type == "POINTER" and prop.identifier != "rna_type":
                    target = getattr(modifier, prop.identifier, None)
                    if hasattr(target, "animation_data"):
                        raise StaticExportError(f"Static GLB requires applying {modifier.name} on {obj.name}")

    for obj in meshes:
        check_geometry(obj)
        parent = obj
        while parent:
            check_animation(parent)
            if any(not c.mute and c.influence > 0 for c in parent.constraints):
                raise StaticExportError(f"Static GLB requires applied constraints on {parent.name}")
            if parent.rigid_body or parent.type == "ARMATURE":
                raise StaticExportError(f"Static GLB cannot export a dynamic parent on {obj.name}")
            driver = parent.parent
            if driver and drives_transform(parent, driver):
                check_geometry(driver)
            elif driver and driver.type == "CURVE":
                # The path itself can be keyed off at the saved frame.
                check_animation(driver.data)
            parent = driver

    for mat in materials:
        if mat is None:
            continue
        check_animation(mat)
        if not mat.use_nodes:
            if mat.diffuse_color[3] < 1:
                raise StaticExportError(f"Static GLB requires an opaque material on {mat.name}")
            continue
        check_animation(mat.node_tree)
        outputs = [n for n in mat.node_tree.nodes
                   if n.type == "OUTPUT_MATERIAL" and n.is_active_output]
        if len(outputs) != 1 or outputs[0].target != "ALL":
            raise StaticExportError(f"Static GLB requires one material output for all renderers on {mat.name}")
        output, node = surface(mat)
        if not node or node.type != "BSDF_PRINCIPLED" or node.mute or active_link(output.inputs["Volume"]):
            raise StaticExportError(f"Static GLB requires a Principled surface without volume on {mat.name}")
        inputs = node.inputs
        alpha = inputs["Alpha"]
        transmission = inputs["Transmission Weight"]
        emission, strength = inputs["Emission Color"], inputs["Emission Strength"]
        if (active_link(alpha) or alpha.default_value < 1
                or active_link(transmission) or transmission.default_value > 0
                or ((active_link(strength) or strength.default_value > 0)
                    and (active_link(emission) or max(emission.default_value[:3]) > 0))):
            raise StaticExportError(f"Static GLB requires opaque, non-emissive materials on {mat.name}")
        if any(n.type == "TEX_IMAGE" and n.image and n.image.source in {"MOVIE", "SEQUENCE"}
               for n in mat.node_tree.nodes):
            raise StaticExportError(f"Static GLB cannot export animated textures on {mat.name}")


def audit(source, materials, issues):
    return audit_issues(source_blockers(source, materials), issues)


def audit_issues(blockers, issues):
    """Merge a profile's diagnostics without modifying the shared source audit."""
    blockers = set(blockers)
    for issue in issues:
        if issue["code"] in {
            "fallback_surface",
            "flattened_mix",
            "approximate_lobe",
            "approximate_glass",
            "approximate_gloss",
            "static_combined",
            "studio_light_fit",
            "uv_clamped",
        }:
            blockers.add(issue["code"] + " " + issue.get("channel", ""))
    return sorted(b.strip() for b in blockers)


def source_blockers(source, materials):
    blockers = gltf_features(source)
    for m in materials:
        if not m or not m.use_nodes:
            continue
        output, node = surface(m)
        if not node:
            blockers.add(m.name + " missing surface")
            continue
        if node.mute:
            blockers.add(m.name + " muted " + node.type)
        elif node.type != "BSDF_PRINCIPLED":
            blockers.add(m.name + " " + node.type)
        else:
            for label, default in [
                ("IOR", 1.5),
                ("Specular IOR Level", 0.5),
                ("Subsurface Weight", 0),
                ("Anisotropic", 0),
                ("Anisotropic IOR Level", 0),
                ("Thin Film Thickness", 0),
                ("Diffuse Roughness", 0),
                ("Coat Weight", 0),
                ("Sheen Weight", 0),
                ("Transmission Weight", 0),
            ]:
                s = node.inputs.get(label)
                if s and (active_link(s) or abs(s.default_value - default) > 1e-5):
                    blockers.add(m.name + " " + label)
            tint = node.inputs.get("Specular Tint")
            emission = node.inputs["Emission Color"]
            strength = node.inputs["Emission Strength"]
            if (active_link(strength) or strength.default_value > 0) and (
                active_link(emission) or max(emission.default_value[:3]) > 0
            ):
                blockers.add(m.name + " Emission")
            if tint and (active_link(tint) or min(tint.default_value[:3]) < 0.99999):
                blockers.add(m.name + " Specular Tint")
        for label in ["Volume", "Displacement"]:
            if active_link(output.inputs[label]):
                blockers.add(m.name + " " + label)
        visited = set()
        stack = [node]
        while stack:
            n = stack.pop()
            if n in visited:
                continue
            visited.add(n)
            if n.type in {
                "FRESNEL",
                "LAYER_WEIGHT",
                "CAMERA",
                "LIGHT_PATH",
                "LIGHT_FALLOFF",
                "NEW_GEOMETRY",
                "TEX_ENVIRONMENT",
                "REFRACTION",
                "SHADER_TO_RGB",
                "GROUP",
                "SCRIPT",
            }:
                blockers.add(m.name + " " + n.type)
            for s in n.inputs:
                for link in s.links:
                    if link.is_muted:
                        continue
                    if link.from_node.type == "TEX_COORD" and link.from_socket.name in {
                        "Reflection",
                        "Camera",
                        "Window",
                        "Normal",
                    }:
                        blockers.add(m.name + " " + link.from_socket.name)
                    stack.append(link.from_node)
    return blockers
