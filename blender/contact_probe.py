"""Original live solver fixtures. Run from Blender with -- <fresh directory>."""

import sys
from pathlib import Path

import bpy
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).parent))
from scene_export import BASIS

dest = Path(sys.argv[-1])
dest.mkdir(exist_ok=True, parents=True)


def material(name, color):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    p = mat.node_tree.nodes["Principled BSDF"]
    p.inputs["Base Color"].default_value = (*color, 1)
    p.inputs["Roughness"].default_value = 0.55
    return mat


def make_mesh(name, verts, faces):
    data = bpy.data.meshes.new(name)
    data.from_pydata(verts, [], faces)
    data.update()
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    obj.matrix_world = BASIS.inverted()
    return obj


def sheet(name, fold):
    # A single connected strip folds back over a fixed lower panel. Stagger
    # the upper panel so its vertices land inside faces of the lower layer.
    n = 10 if fold else 14
    if fold:
        rows = [(-1.35 + 2.7 * j / n, 0, 1.05) for j in range(n + 1)]
        rows.append((1.53, 0.21, 0.97))
        rows.extend((1.35 - 2.44 * j / n, 0.42, 0.89) for j in range(n + 1))
    else:
        rows = [(-1.4 + 2.8 * j / n, 0.6, 1.05) for j in range(n + 1)]
    verts = [
        (x, y, (2 * i / n - 1) * width) for x, y, width in rows for i in range(n + 1)
    ]
    w = n + 1
    faces = [(i, i + 1, i + 1 + w, i + w) for i in range(len(verts) - w) if i % w != n]
    obj = make_mesh(name, verts, faces)
    data = obj.data
    data.materials.append(material("Cobalt", (0.04, 0.16, 0.68)))
    data.materials.append(material("Gold", (0.98, 0.41, 0.035)))
    for f in data.polygons:
        f.material_index = (
            int(f.index >= n * (n + 1)) if fold else (f.index // n + f.index % n) % 2
        )
    pins = obj.vertex_groups.new(name="Pins")
    pins.add(list(range(w * w if fold else w)), 1, "REPLACE")
    sim = obj.modifiers.new("Sheet", "CLOTH")
    sim.settings.vertex_group_mass = pins.name
    sim.settings.quality = 4
    sim.collision_settings.use_self_collision = fold
    sim.collision_settings.self_distance_min = 0.04
    sim.point_cache.frame_end = 37
    return obj


def obstacle(box):
    if box:
        bpy.ops.mesh.primitive_cube_add(size=2)
    else:
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.53, segments=16, ring_count=12)
    p = bpy.context.object
    p.name = "Paddle" if box else "Roller"
    p.data.materials.append(material("Jade", (0.02, 0.62, 0.34)))
    p.modifiers.new("Obstacle", "COLLISION")
    for t, x, y, angle in [
        (1, -0.38, -0.55, 0),
        (19, 0.14, 0.12, 0.32),
        (37, 0.45, 0.34, -0.14),
    ]:
        m = Matrix.Translation((x, y, 0)) @ Matrix.Rotation(angle, 4, "Z")
        if box:
            m = m @ Matrix.Diagonal((0.65, 0.18, 0.77, 1))
        p.matrix_world = BASIS.inverted() @ m
        for key in ["location", "rotation_euler", "scale"]:
            p.keyframe_insert(data_path=key, frame=t)


if __name__ == "__main__":
    for name in ("fold_contact", "lift_sphere", "turn_box"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.render.fps = 30
        scene.frame_end = 37
        sheet(name, name == "fold_contact")
        if name != "fold_contact":
            obstacle(name == "turn_box")
        scene.frame_set(1)
        bpy.ops.wm.save_as_mainfile(filepath=str(dest / (name + ".blend")))
