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
