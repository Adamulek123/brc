"""Generate original cloth and feather snapshots in Blender 4.5. See docs/fabrics.md."""
import json
import sys
from math import cos, pi, radians, sin, sqrt, tan
from pathlib import Path
from random import Random

import bpy

SAMPLES = (1, 8, 16, 24, 32)


def scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.frame_end = SAMPLES[-1]
    s.render.engine = 'CYCLES'
    from pathlib import Path as DevicePath
    import runpy
    runpy.run_path(str(DevicePath(__file__).resolve().parents[0] / 'cycles_device.py'))['configure'](s)
    s.cycles.samples = 32
    s.cycles.seed = 187
    s.cycles.use_adaptive_sampling = False
    s.cycles.use_denoising = False
    s.cycles.max_bounces = 1
    s.render.resolution_x = s.render.resolution_y = 256
    s.render.resolution_percentage = 100
    s.render.image_settings.file_format = 'PNG'
    s.render.image_settings.color_mode = 'RGB'
    s.render.image_settings.color_depth = '8'
    s.render.dither_intensity = 0
    s.view_settings.view_transform = 'Standard'
    s.world = bpy.data.worlds.new("Black")
    s.world.color = (0, 0, 0)
    bpy.ops.object.camera_add(location=(0, -8, 0), rotation=(pi/2, 0, 0))
    s.camera = bpy.context.object
    s.camera.data.angle = radians(36)
    return s


def emission(hex_rgb):
    def linear(v):
        return v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4

    mat = bpy.data.materials.new(hex_rgb)
    mat.diffuse_color = (*[linear(v/255) for v in bytes.fromhex(hex_rgb)], 1)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    shader = nodes.new("ShaderNodeEmission")
    shader.inputs["Color"].default_value = mat.diffuse_color
    mat.node_tree.links.new(shader.outputs[0], nodes["Material Output"].inputs[0])
    return mat


class Surface:
    def __init__(self):
        self.vertices, self.faces, self.slots = [], [], []

    def row(self, *points):
        start = len(self.vertices)
        self.vertices.extend(points)
        return range(start, len(self.vertices))

    def bridge(self, a, b, slots):
        for i, slot in enumerate(slots):
            self.faces.append((a[i], a[i+1], b[i+1], b[i]))
            self.slots.append(slot)

    def mesh(self, name, palette):
        data = bpy.data.meshes.new(name)
        data.from_pydata(self.vertices, [], self.faces)
        for color in palette.split():
            data.materials.append(emission(color))
        data.polygons.foreach_set("material_index", self.slots)
        obj = bpy.data.objects.new(name, data)
        bpy.context.collection.objects.link(obj)
        return obj


def obstacle(dropped):
    # A turned brass stand, or a faceted coral sphere. Bands make the depth
    # ordering against the descending fabric visible without lighting.
    if dropped:
        profile = [(.01, -1.97), (.91, -1.97), (.97, -1.88), (.97, -1.80),
                   (.82, -1.74), (.60, -1.70), (.30, -1.45), (.24, -1.04),
                   (.31, -.81), (.47, -.68), (.78, -.55), (.91, -.42),
                   (.91, -.31), (.82, -.21), (.01, -.21)]
        bands = [0, 1, 2, 3, 0, 2, 1, 2, 3, 0, 1, 2, 3, 1]
        sides = 24
        palette = "723840 b96136 f69840 ffde92"
    else:
        profile = [(.86*sin(pi*i/20), -.92-.86*cos(pi*i/20))
                   for i in [.08, *range(1, 20), 19.92]]
        bands = [0, 0, 0, 1, 0, 0, 1, 2, 1, 3, 1, 2, 1, 1, 2, 2, 2, 3, 3, 3]
        sides = 32
        palette = "932d48 d94b43 ff824e ffd483"
    surf = Surface()
    for j, (r, z) in enumerate(profile):
        ring = list(surf.row(*[(r*cos(2*pi*i/sides), r*sin(2*pi*i/sides), z)
                               for i in range(sides)]))
        ring.append(ring[0])
        if j:
            surf.bridge(previous, ring, [bands[j-1]] * sides)
        else:
            bottom = ring[:-1]
        previous = ring
    surf.faces.extend([bottom[::-1], ring[:-1]])
    surf.slots.extend([bands[0], bands[-1]])
    obj = surf.mesh("Stand" if dropped else "Orb", palette)
    obj.location = (0, 0, .50) if dropped else (.38, -.40, 0)
    obj.modifiers.new("Contact", 'COLLISION')
    obj.collision.thickness_outer = .026
    obj.collision.cloth_friction = 16
    return obj


def tapestry(i, j):
    x, y = abs(i-21.5), abs(j-23.5)
    border = min(21.5-x, 23.5-y)
    if border <= 3:
        return [1, 5, 3 if (i+j) % 2 else 4, 1][int(border)]
    if y > 16:
        return [5, 2, 1, 4][int(y)-16]
    diamond = x+y
    if diamond <= 16:
        return [1, 5, 4, 4, 3, 1, 2, 2, 5, 1, 4, 4, 3, 3, 5, 1][int(diamond)-1]
    if abs(x-13.5)+abs(y-12.5) <= 3:
        return 4 if x == 13.5 or y == 12.5 else 5
    return 2 if (i+j) % 5 == 0 else 0


def plaid(i, j):
    edge = min(i, j, 43-i, 47-j)
    if edge < 3:
        return [0, 4, 0][edge]
    u, v = (i-2) % 10, (j-4) % 10
    if 0 in (u, v):
        return 5 if max(u, v) < 5 else 4
    return 1 + (u < 5) + (v < 5)


def cloth(dropped):
    surf = Surface()
    for j in range(49):
        row = []
        for i in range(45):
            x, v = (i-22)/22, (j-24)/24
            if dropped:
                row.append((1.48*x-.38*v, .38*x+1.48*v,
                            1.31-.60*v+.09*x+.036*cos(9*x+v)))
            else:
                row.append((1.54*x, -.31+1.36*v,
                            .78+.98*v+.06*cos(8*x)*(1-v)))
        ids = surf.row(*row)
        if j:
            pattern = plaid if dropped else tapestry
            surf.bridge(prev, ids, [pattern(i, j-1) for i in range(44)])
        prev = ids
    palette = ("482459 852d67 dd4661 fc8c72 ffb744 fff1be" if dropped else
               "087b83 143354 11999a d04339 f89d42 ffebae")
    obj = surf.mesh("Scarf" if dropped else "Tapestry", palette)
    mod = obj.modifiers.new("Cloth", 'CLOTH')
    if not dropped:
        pin = obj.vertex_groups.new(name="Two corners")
        pin.add([ids[0], ids[1], ids[-2], ids[-1]], 1, 'REPLACE')
        mod.settings.vertex_group_mass = pin.name
    mod.settings.quality = 8
    mod.settings.bending_stiffness = .24
    mod.settings.mass = .17
    mod.collision_settings.collision_quality = 5
    mod.collision_settings.distance_min = .016
    mod.point_cache.frame_end = SAMPLES[-1]
    return obj


# Indexed color bands, from shadow to edge highlights.
PLUME = ("122040 125085 087d93 12b9bc 7bedcd 156854 52a35e b0cf56 "
         "d0772f fbbb4b ffe69d fff1ce 95571f")


def plume(phase):
    surf = Surface()
    rng = Random(31)
    lean = .50+.30*sin(phase)
    tilt = .56*cos(phase-.4)

    def point(t, u, depth):
        # The shaft curves in depth and twists the plane of the vanes.
        twist = tilt + .42*sin(4*t-phase)
        x = -.29*sin(pi*t)+.21*t*t*sin(phase+2*t)+u*cos(twist)
        z = 4.52*(t-.5)
        y = depth + u*sin(twist) + .38*sin(pi*t+phase)
        return x*cos(lean)+z*sin(lean), y, z*cos(lean)-x*sin(lean)

    def barb(t, side, s, trim):
        v = (t-.125)/.875
        length = (.52+.61*v)*sin(pi*v)**.59
        sweep = .34*(1-v)*sin(pi*v)**.56
        u = length*(1.09 if side < 0 else .97)*s
        return t+sweep*(.23*s+.77*s*s)+trim*s**3, side*u

    for side in (-1, 1):
        for i in range(84):
            t = .134+.852*i/84
            # Interlocked upper vane, split edges and loose basal down.
            down = i < 16
            trim = rng.uniform(-.036, .015) if down else rng.uniform(-.009, .008)
            span = rng.uniform(.54, 1.22) if down else rng.uniform(.97, 1.05)
            if i in (19, 20, 33, 53) and side < 0:
                span *= .78
            shade = rng.random()
            for j in range(17):
                s = j/16
                h = .0052 * (1-.95*s**(1.2 if down else 6))
                low, high = [barb(t+d, side, s*span, trim) for d in (-h, h)]
                row = surf.row(point(*low, -.026*sin(s*pi)), point(*high, -.026*sin(s*pi)))
                if j:
                    v, u = barb(t, side, (s-1/32)*span, trim)
                    # Gold and jade rings surround a deep blue eccentric eye.
                    radius = sqrt((u/.48)**2+((v-.727)/.142)**2)
                    if down:
                        slot = [8, 9, 10, 6][i % 4]
                    elif (u/.21)**2 + ((v-.746)/.064)**2 < 1:
                        slot = 0
                    elif radius < .68:
                        slot = 1 if radius < .56 else 2
                    elif radius < .84:
                        slot = 4 if shade < .37 else 3
                    elif radius < 1.03:
                        slot = 9 if radius < .96 else 8
                    elif radius < 1.18:
                        slot = 5
                    elif j >= 15:
                        slot = 4 if shade < .18 else 3
                    elif j <= 3:
                        slot = 2 if shade < .4 else 5
                    else:
                        slot = 6 if shade < .45 else (7 if shade < .62 else 5)
                    surf.bridge(prev, row, [slot])
                prev = row

    # Separate, curled filaments below the broad, interlocking barbs.
    for side in (-1, 1):
        for i in range(13):
            t = .092+.014*i
            spread = rng.uniform(.14, .35)+.022*i
            rise = rng.uniform(.045, .12)
            for j in range(10):
                s = j/9
                u = side*spread*(s-.15*s**4)
                v = t+rise*s**1.5+.019*sin(s*pi*2+i)*s
                r = .0045*(1.08-s)
                row = surf.row(point(v-r, u, -.079), point(v+r, u, -.079))
                if j:
                    surf.bridge(prev, row, [[8, 10, 9, 6][i % 4]])
                prev = row

    for j in range(61):
        t = .996*j/60
        r = .047*(1-.98*t)**1.25 if t < .63 else .006*(1-t)
        row = surf.row(point(t, -r, -.048), point(t, 0, -.06), point(t, r, -.048))
        if j:
            surf.bridge(prev, row, [12 if j < 42 else 5, 11 if j < 40 else 4])
        prev = row
    return surf


WING = ("162549 203b79 215fa2 168abd 25c7d0 8deada fff0ba "
        "dc6d26 f9a420 ffda4b a52441 df3d38 ff6543 ff9963")


def wingbeat(phase):
    surf = Surface()

    def flap(x, z, depth):
        # Lag the outer primaries behind the shoulder and roll the wrist.
        u = (x+1.90)/4.18
        angle = phase-1.6*u
        roll = .86*sin(angle)
        y = depth+(z-.30)*sin(roll)+.45*u*cos(angle)
        lift = 1.31*u*sin(angle+.67)
        return x-.44*u*u*(1-cos(angle))+.05, y, (z-.30)*cos(roll)+.12+lift

    def feather(base, end, width, curve, depth, layer):
        x, z = base
        dx, dz = end[0]-x, end[1]-z
        length = sqrt(dx*dx+dz*dz)
        nx, nz = -dz/length, dx/length
        for j in range(13):
            t = j/12
            arc = curve*sin(t*pi)
            # Convex vanes on either side of a raised, tapering shaft.
            r = width*(.015+sin(pi*t)**(.75 if layer == 0 else .51))
            def vertex(u, relief):
                lateral = arc+r*u
                return flap(x+t*dx+lateral*nx, z+t*dz+lateral*nz, depth+relief*r)
            row = surf.row(vertex(-1.06, 0), vertex(-.055, -.16),
                           vertex(.035, -.19), vertex(.84, 0))
            if j:
                if layer == 0:
                    shades = (1, 5, 2)
                    if j == 7:
                        shades = (3, 5, 4)
                    elif j in (8, 9):
                        shades = (0, 3, 1)
                    elif j >= 11:
                        shades = (4, 6, 5)
                elif layer == 1:
                    shades = (2, 5, 3) if j < 10 else (3, 6, 4)
                elif layer == 2:
                    shades = (7, 9, 8) if j < 10 else (8, 6, 9)
                else:
                    shades = (10, 12, 11) if j < 10 else (11, 13, 12)
                surf.bridge(prev, row, shades)
            prev = row

    # Wrist to tip, then back toward the body. Stagger in depth so adjacent
    # feathers overlap like shingles. Each shorter row covers the quills below.
    tips = [(2.24, 1.88), (2.26, 1.42), (2.26, 1.01), (2.16, .51), (2.08, .03),
            (1.90, -.50), (1.66, -.86), (1.39, -1.16), (1.08, -1.37),
            (.76, -1.51), (.43, -1.58), (.12, -1.60), (-.18, -1.59),
            (-.45, -1.54), (-.72, -1.46), (-.99, -1.35), (-1.24, -1.18),
            (-1.47, -.98), (-1.68, -.75)]
    for i, (x, z) in enumerate(tips):
        t = i/(len(tips)-1)
        bx = -.08-1.80*t**1.8
        bz = .69-.98*t**3
        for layer, reach in enumerate((1, .66, .47, .32)):
            base = (bx-.27, bz-.09)
            end = (bx+reach*(x-bx), bz+reach*(z-bz))
            feather(base, end, .26-.065*t-.02*layer, -.34*(1-t)*reach,
                    .38-.023*i-.15*layer, layer)
    return surf


def read_mesh(obj, deps):
    evaluated = obj.evaluated_get(deps)
    mesh = evaluated.to_mesh()
    mesh.calc_loop_triangles()
    m = dict(colors=[list(mat.diffuse_color[:3]) for mat in mesh.materials],
             vertices=[list(evaluated.matrix_world @ v.co) for v in mesh.vertices],
             triangles=[[*t.vertices, t.material_index] for t in mesh.loop_triangles])
    evaluated.to_mesh_clear()
    return m


def projected_extent(x, y, z):
    depth = 8 + y
    if not depth > .01:
        raise ValueError(f"Vertex crosses camera plane at depth {depth}")
    return max(abs(x), abs(z)) / (depth * tan(radians(18)))


def capture(name, out):
    s = scene()
    folder = out / name
    folder.mkdir(parents=True, exist_ok=True)
    pose = {"plume": plume, "wingbeat": wingbeat}.get(name)
    if pose:
        bird = pose(0).mesh(name, PLUME if name == "plume" else WING)
        objects = [bird]
    else:
        dropped = name == "dropped"
        objects = [obstacle(dropped), cloth(dropped)]
    for obj in objects:
        obj.modifiers.new("Stable diagonals", 'TRIANGULATE').quad_method = 'FIXED'
    for frame in range(1, SAMPLES[-1]+1):
        s.frame_set(frame)
        if frame not in SAMPLES:
            continue
        if pose:
            geometry = pose(2*pi*(frame-1)/38)
            for vertex, co in zip(bird.data.vertices, geometry.vertices, strict=True):
                vertex.co = co
            bird.data.update()
        deps = bpy.context.evaluated_depsgraph_get()
        meshes = [read_mesh(obj, deps) for obj in objects]
        ids = [m["triangles"] for m in meshes]
        if frame == 1:
            first = ids
        assert first == ids
        count = sum(map(len, ids))
        data = json.dumps(dict(meshes=meshes, lights=[], fov=36, distance=8),
                          separators=(',', ':'), allow_nan=False)
        extent = max(projected_extent(*v) for m in meshes for v in m["vertices"])
        print(name, frame, count, len(data), extent, flush=True)
        assert 0 < extent < .95, (name, frame, "clipped or too close to edge", extent)
        assert count < 6500 and len(data) < 1_700_000
        stem = folder / str(frame)
        stem.with_suffix(".json").write_text(data)
        s.render.filepath = str(stem.with_suffix(".png"))
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    out = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    for case in ("weave", "dropped", "plume", "wingbeat"):
        capture(case, out)
