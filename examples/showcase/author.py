"""Original Beacon Reach assets. Run in factory Blender 4.5 via build.py."""

import sys
from math import cos, pi, sin, tau
from pathlib import Path

import bpy

# Linear RGB. The glTF exporter reads the node and BRC reads the same node in .blend.
PALETTE = {
    "slate": (0.055, 0.095, 0.155),
    "stone": (0.16, 0.23, 0.29),
    "lichen": (0.27, 0.53, 0.29),
    "pine": (0.016, 0.20, 0.17),
    "mint": (0.035, 0.36, 0.28),
    "ivory": (0.98, 0.86, 0.63),
    "iron": (0.016, 0.037, 0.064),
    "brass": (0.95, 0.44, 0.065),
    "light": (1.0, 0.79, 0.20),
    "paint": (0.85, 0.061, 0.035),
    "cedar": (0.39, 0.15, 0.065),
}


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for name, color in PALETTE.items():
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (*color, 1)


def finish(obj, material):
    obj.name = material
    obj.data.materials.append(bpy.data.materials[material])
    return obj


def mesh(name, vertices, faces):
    data = bpy.data.meshes.new(name)
    data.from_pydata(vertices, [], faces)
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    return finish(obj, name)


def lathe(name, x, y, profile, n=64):
    # Closed solid of revolution. Keep the end caps flat.
    vertices = [(x + r * cos(i * tau / n), y + r * sin(i * tau / n), z)
                for z, r in profile for i in range(n)]
    faces = []
    for row in range(len(profile) - 1):
        for i in range(n):
            a, b = row * n + i, row * n + (i + 1) % n
            faces.append((a, b, b + n, a + n))
    end = len(vertices) - n
    faces.extend([list(reversed(range(n))), list(range(end, end + n))])
    obj = mesh(name, vertices, faces)
    if n > 12:
        for face in obj.data.polygons[:-2]:
            face.use_smooth = True


def box(name, xyz, size):
    bpy.ops.mesh.primitive_cube_add(size=1, location=xyz)
    bpy.context.object.dimensions = size
    return finish(bpy.context.object, name)


def ring(name, radius, z, thickness):
    bpy.ops.mesh.primitive_torus_add(major_segments=72, minor_segments=10,
                                    major_radius=radius, minor_radius=thickness,
                                    location=(0, 0, z))
    obj = finish(bpy.context.object, name)
    for face in obj.data.polygons:
        face.use_smooth = True


def beacon(out, revision):
    reset()
    # Broken basalt shelf and a small evergreen windbreak.
    lathe("stone", 0, 0, [(-0.45, 2.45), (0.13, 2.65), (0.39, 2.23)], 11)
    lathe("lichen", 0, 0, [(0.32, 2.29), (0.46, 2.18)], 11)
    for i in range(17):
        angle = tau * i / 17
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=1,
            location=(2.54 * cos(angle), 2.54 * sin(angle), -0.07))
        rock = finish(bpy.context.object, "slate" if i % 3 else "stone")
        rock.scale = (0.42 + i % 3 * 0.09, 0.48, 0.3 + i % 5 * 0.06)
        rock.rotation_euler.z = i * 0.73
    for x, y, h in [(-1.65, 0, 1.36), (-1.42, 0.84, 1.98), (1.23, 1.12, 1.18)]:
        lathe("cedar", x, y, [(0.35, 0.08), (0.84, 0.08)], 7)
        for i, leaf in enumerate(["pine", "mint", "pine"]):
            z = 0.63 + i * h * 0.24
            lathe(leaf, x, y, [(z, h * (0.29 - i * 0.04)), (z + 0.53 * h, 0.018)], 9)
    # Tapered bands, brass rims, portholes and entry steps.
    lathe("slate", 0, 0, [(0.41, 1.13), (0.58, 1.13), (0.7, 0.99)])
    for i, color in enumerate(["ivory", "paint", "ivory", "paint", "ivory"]):
        z, radius = 0.68 + i * 0.69, 0.985 - i * 0.077
        lathe(color, 0, 0, [(z, radius), (z + 0.69, radius - 0.077)], 120)
    box("iron", (0, -0.932, 1.08), (0.49, 0.14, 0.94))
    box("brass", (0, -1.02, 1.34), (0.29, 0.04, 0.21))
    for i in range(3):
        box("stone", (0, -1.16 - i * 0.19, 0.65 - 0.07 * i), (0.8, 0.27, 0.16))
    for z, r in [(2.42, 0.78), (3.77, 0.63)]:
        for i in range(4):
            angle = i * pi / 2
            for name, depth, radius in [("brass", 0.10, 0.163), ("iron", 0.13, 0.119)]:
                bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=radius, depth=depth,
                    location=(r * sin(angle), -r * cos(angle), z), rotation=(pi / 2, 0, angle))
                finish(bpy.context.object, name)
    lathe("iron", 0, 0, [(4.1, 0.61), (4.27, 0.956), (4.36, 0.956)])
    ring("brass", 0.923, 4.39, 0.033)
    ring("iron", 0.92, 4.76, 0.026)
    lathe("light", 0, 0, [(4.33, 0.55), (5.18, 0.55)], 12)
    for i in range(12):
        a = i * tau / 12
        for r, h, width in [(0.92, 4.76, 0.026), (0.55, 5.19, 0.048)]:
            lathe("iron", r * cos(a), r * sin(a), [(4.33, width), (h, width)], 6)
    ring("iron", 0.62, 5.17, 0.065)
    lathe("paint", 0, 0, [(5.17 + 0.54 * sin(i * 0.15), 0.70 * cos(i * 0.15))
                          for i in range(11)], 84)
    lathe("brass", 0, 0, [(5.67, 0.105), (5.77, 0.088), (6.14, 0.016)], 20)

    for folder in ("original", "update"):
        if folder == "update":
            paint = bpy.data.materials["paint"].node_tree.nodes["Principled BSDF"]
            paint.inputs["Base Color"].default_value = (*revision, 1)
        path = out / folder / "Beacon.glb"
        path.parent.mkdir()
        bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB",
                                  export_animations=False, export_texcoords=False)


def signal(out):
    reset()
    for i in range(14):
        box("cedar", (0, 0.28 * i, 0), (1.0, 0.26, 0.13))
    for x in (-0.4, 0.4):
        for y in (0, 1.84, 3.64):
            lathe("slate", x, y, [(-0.4, 0.075), (0.21, 0.075)], 8)
    lathe("iron", -0.4, 0, [(0, 0.047), (2.68, 0.03)], 10)
    lathe("brass", -0.4, 0, [(2.62, 0.066), (2.73, 0.066)], 10)
    # One rigid mesh per material, separate from the writable sheet.
    for name in ("cedar", "slate"):
        bpy.ops.object.select_all(action="DESELECT")
        for obj in bpy.context.scene.objects:
            if obj.active_material.name == name:
                obj.select_set(True)
                bpy.context.view_layer.objects.active = obj
        bpy.ops.object.join()
    # Dovetail cut. The first column stays attached to the mast.
    cols, rows = 16, 8
    vertices = [(-0.4 + i * (1.36 + abs(j - 4) * 0.061) / cols, 0, 1.86 + j * 0.085)
                for j in range(rows + 1) for i in range(cols + 1)]
    faces = [(a, a + 1, a + cols + 2, a + cols + 1)
             for j in range(rows) for a in range(j * (cols + 1), j * (cols + 1) + cols)]
    cloth = mesh("brass", vertices, faces)
    pins = cloth.vertex_groups.new(name="mast")
    pins.add(list(range(0, len(vertices), cols + 1)), 1, "REPLACE")
    cloth.modifiers.new("Wind", "CLOTH").settings.vertex_group_mass = pins.name
    bpy.context.scene.frame_end = 1
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "Signal.blend"))


def flock(out):
    reset()
    scene = bpy.context.scene
    scene.render.fps = 24
    scene.frame_end = 49
    # One writable mesh. Each key affects only its own ten wing vertices.
    birds = [(-1.3, 0, 0), (0, 0.28, 0.38), (1.08, 0, -0.12)]
    verts = [(x + u * 0.48, y + v * (1.3 - abs(u)) - 0.13 * u * u,
              z + 0.22 * sin(abs(u) * 2.4))
             for x, y, z in birds for u in (-1, -0.45, 0, 0.45, 1) for v in (-0.08, 0.08)]
    faces = [(a, a + 2, a + 3, a + 1)
             for start in range(0, len(verts), 10) for a in range(start, start + 8, 2)]
    flock = mesh("ivory", verts, faces)
    flock.shape_key_add(name="Rest")
    for i, (x, _, _) in enumerate(birds):
        key = flock.shape_key_add(name=f"Downstroke {i}", from_mix=False)
        for p in key.data[i * 10:i * 10 + 10]:
            p.co.z -= 0.43 * (abs(p.co.x - x) / 0.48) ** 1.5
        for frame in range(1, 50, 3):
            key.value = 0.5 + 0.5 * sin((frame - 1) * tau / 24 + i * 2)
            key.keyframe_insert("value", frame=frame)
    scene.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "Flock.blend"))


if __name__ == "__main__":
    destination = Path(sys.argv[-2]).resolve()
    revision = {"lagoon": (0.008, 0.36, 0.44), "indigo": (0.16, 0.08, 0.57)}
    beacon(destination, revision[sys.argv[-1]])
    signal(destination)
    flock(destination)
