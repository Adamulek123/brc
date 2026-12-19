"""Original emissive effects. In Blender, pass an output directory after --."""
import json
from math import cos, pi, radians, sin, sqrt, tau
from pathlib import Path
from random import Random
import sys

import bpy
from mathutils import Vector

FRAMES = (2, 6, 10, 14, 18)
OUT = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
FRONT = Vector((0, -1, 0))


def polar(angle, radius):
    return Vector((radius * cos(angle), 0, radius * sin(angle)))


def linear(hex_color):
    for byte in bytes.fromhex(hex_color):
        c = byte / 255
        yield c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4


class Geometry:
    def __init__(self):
        self.vertices = []
        self.faces = []
        self.colors = []
        self.slots = {}

    def add(self, *points):
        start = len(self.vertices)
        self.vertices.extend(points)
        return range(start, start + len(points))

    def face(self, color, *indices):
        self.faces.append(indices)
        self.colors.append(self.slots.setdefault(color, len(self.slots)))

    def shard(self, p, axis, width, color, shade=None):
        """A split kite, with its longer tip pointing along axis."""
        side = FRONT.cross(axis).normalized() * width
        a, b, c, d = self.add(p + axis, p + side, p - axis * .57, p - side)
        self.face(color, a, b, c)
        self.face(shade or color, a, c, d)

    def ribbon(self, points, widths, colors):
        """Continuous bands along a path with a raised, camera-facing ridge."""
        previous = None
        for i, (p, width) in enumerate(zip(points, widths, strict=True)):
            tangent = points[min(i + 1, len(points) - 1)] - points[max(i - 1, 0)]
            normal = FRONT.cross(tangent).normalized()
            section = []
            for j in range(len(colors) + 1):
                u = 2 * j / len(colors) - 1
                section.append(p + width * (normal * u + FRONT * (.32 * (1 - abs(u)))))
            row = self.add(*section)
            if previous is not None:
                for j, color in enumerate(colors):
                    self.face(color, previous[j], row[j], row[j+1], previous[j+1])
            previous = row

    def arc(self, center, rx, rz, start, span, width, color, tilt=0):
        n = max(5, int(9 * abs(span)))
        angles = [start + span * i / n for i in range(n + 1)]
        x, z = polar(tilt, rx), polar(tilt + pi / 2, rz)
        self.ribbon([center + x*cos(a) + z*sin(a) for a in angles],
                    [width * (.1 + .9*max(0, sin(pi*i/n))**.6) for i in range(n+1)], [color])

    def build(self, scale):
        mesh = bpy.data.meshes.new("Effect")
        mesh.from_pydata([v*scale for v in self.vertices], [], self.faces)
        for color in self.slots:
            mat = bpy.data.materials.get(color)
            if mat is None:
                mat = bpy.data.materials.new(color)
                mat.diffuse_color = (*linear(color), 1)
                mat.use_nodes = True
                nodes = mat.node_tree.nodes
                shader = nodes.new("ShaderNodeEmission")
                shader.inputs["Color"].default_value = mat.diffuse_color
                mat.node_tree.links.new(shader.outputs[0], nodes["Material Output"].inputs[0])
            mesh.materials.append(mat)
        mesh.polygons.foreach_set("material_index", self.colors)
        obj = bpy.data.objects.new("Effect", mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj


def bolt(g, rng, start, end, width, colors, levels=4, taper=.2):
    # Split each section in its own local frame. Preserve endpoints at junctions.
    path = [start, end]
    for _ in range(levels):
        refined = [start]
        for a, b in zip(path, path[1:]):
            noise = FRONT.cross(b-a) * rng.uniform(-.26, .26)
            noise.y = (b-a).length * rng.uniform(-.06, .06)
            refined.extend([a.lerp(b, rng.uniform(.32, .68)) + noise, b])
        path = refined
    widths = [width * (1 - taper * i/(len(path)-1)) * rng.uniform(.79, 1.23)
              for i in range(len(path))]
    g.ribbon(path, widths, colors)
    return path


def flare(g, rng, p, size, colors, count):
    for i in range(count):
        a = i * tau/count + rng.uniform(-.2, .2)
        r = size * rng.uniform(.3, 1)
        g.shard(p + polar(a, r*.31) + FRONT*(.02*i/count), polar(a, r*.66), size*.11, rng.choice(colors))
    g.shard(p + FRONT*.03, polar(pi/2, size*.41), size*.27, colors[0])


def thunder(g, frame):
    rng = Random(1700 + frame)
    ice = ["efffff", "53dfff", "4882ff"]
    origin = Vector((.44*cos(frame*.33), 0, 1.99))
    impact = Vector((-.33 + .29*sin(frame*.33), 0, -1.69))
    knee = Vector((.52*sin(frame*.56), .04, .13))
    # Connect a crooked spine, then branch out and down to finer leaders.
    spine = [origin, knee - Vector((.36, 0, 0)), knee + Vector((.30, 0, .19)), impact]
    path = [origin]
    for i, (a, b) in enumerate(zip(spine, spine[1:])):
        path.extend(bolt(g, rng, a, b, .081, ["355bff", "eaffff", "68eaff"],
                         3 if i == 1 else 4)[1:])
    for side in (-1, 1):
        for j in range(5):
            p = path[j*6 + rng.randint(1, 5)]
            end = Vector((side * rng.uniform(1.38, 2.04), rng.uniform(.07, .28),
                          max(-1.59, p.z - rng.uniform(.35, 1.49))))
            branch = bolt(g, rng, p, end, rng.uniform(.026, .053),
                          ["6052ff", "8adfff"], 4, .94)
            for _ in range(rng.randint(2, 4)):
                q = rng.choice(branch[2:-3])
                tip = q + Vector((side*rng.uniform(.09, .43), .07, rng.uniform(-.48, .34)))
                bolt(g, rng, q, tip, .018, [rng.choice(["865aff", "37b9ff"])], 3, .92)
    for i in range(5):
        g.arc(impact - FRONT*(.01*i), .8 + .26*i, .125 + .063*i, frame*.54+i*2, 4.7,
              .022, ["6b47fc", "499cff", "82faff"][i % 3])
    flare(g, rng, origin, .35, ice, 12)
    flare(g, rng, impact + FRONT*.08, .68, ice, 25)
    for i in range(76):
        a = rng.uniform(.08, pi-.08)
        p = impact + polar(a, rng.uniform(.25, 1.91)) + FRONT*(.001*i)
        g.shard(p, polar(a, rng.uniform(.031, .16)), rng.uniform(.012, .038),
                rng.choice(["86faff", "3eaaff", "edb2ff", "ff7aff"]))


def chain(g, frame):
    rng = Random(8800 + frame)
    nodes = []
    for i in range(5):
        a = .35 + i*tau/5 + frame*.047
        nodes.append(Vector((1.68*cos(a), .28*sin(2*a), 1.55*sin(a+.12*cos(frame*.35+i)))))
    # Follow the star polygon. A pulse jumps one link per sample.
    for i in range(5):
        a, b = nodes[i*2 % 5], nodes[(i*2 + 2) % 5]
        hot = i == frame//4
        palette = ["ff5187", "ffffdc", "ffb028"] if hot else ["038ac2", "acfff2", "00dfb4"]
        path = bolt(g, rng, a, b, .068 if hot else .045, palette, 5)
        for _ in range(rng.randint(3, 6)):
            j = rng.randrange(3, 22)
            mid = path[j+3] + polar(rng.uniform(0, tau), rng.uniform(.17, .36))
            bolt(g, rng, path[j], mid, .019, [palette[2]], 3)
            bolt(g, rng, mid, path[j+7], .014, [palette[0]], 3, .9)
    for i, p in enumerate(nodes):
        p = p + FRONT*.16
        phase = frame*.39 + 2*i
        r = .32 + .054*sin(phase)
        for j in range(3):
            g.arc(p, r, r, phase + tau*j/3, 1.72, .033, ["0cbca2", "70fff9", "ffb558"][j])
        g.arc(p - FRONT*.02, r*1.52, r*.43, phase, 5.37, .019, "31dcc8", phase*.41)
        flare(g, rng, p + FRONT*.05, .345, ["fff7c0", "ffd136", "ff8a37"], 10)
        for _ in range(14):
            a = rng.uniform(0, tau)
            g.shard(p + polar(a, rng.uniform(.35, .59)), polar(a, rng.uniform(.03, .11)),
                    .019, rng.choice(["ffa849", "1fddcc", "6affff"]))


def vortex(g, frame):
    # Tilt a rotating three-arm spiral into depth. Faster inner orbits shear the arms.
    def spiral(arm, u, offset=0):
        r = .39 + 1.77*u
        a = arm*tau/3 + 5.9*u + frame*(.20 - .09*u)
        x, y = (r+offset)*cos(a), (r+offset)*sin(a)
        return Vector((x - .27*y, .51*y + .38*(1-u)**3, .28*x + .84*y))

    palettes = [["fff2a1", "ffab38", "ff5731"], ["ff6688", "fd347f", "b321ad"],
                ["da86ff", "9e46fa", "5524d2"]]
    for arm in range(3):
        for lane in range(4):
            rng = Random(400*arm + lane)
            offset = (.076*lane - .1)
            for segment in range(7):
                start = segment/7 + .016*sin(frame*.28+lane)
                length = rng.uniform(.071, .14)
                mid = start + length/2
                points = [spiral(arm, start+length*i/9, offset*(.3+mid))
                          for i in range(10)]
                colors = palettes[int(2.93*mid)]
                width = .059 if lane == 1 else .018
                g.ribbon(points, [width*(.05 + sin(pi*i/9)**.67) for i in range(10)],
                         colors[:2] if lane == 1 else [colors[lane % 3]])
    rng = Random(443)
    for i in range(630):
        u = (rng.random() - frame*.013) % 1
        scatter = rng.uniform(-.26, .26) * (.58 + u*.42)
        height = rng.uniform(-.23, .23)
        length = rng.uniform(.028, .161)
        width = rng.uniform(.012, .055)
        shade = rng.randrange(2)
        if u < .017 or u > .98:
            continue
        p = spiral(i % 3, u, scatter)
        axis = (spiral(i % 3, u+.001, scatter) - p).normalized()
        p.y += height
        colors = palettes[int(3*u)]
        g.shard(p, axis*length*(.45+u), width, colors[shade], colors[shade+1])
    for i in range(8):
        g.arc(Vector((0, .13-.008*i, 0)), .38+i*.022, .32+i*.018, i*2+frame*.27,
              2.95, .026, palettes[0][i % 3], .32)


def create_emitter(scene):
    scene.gravity = (0, 0, -2.8)
    # One vertex per birth. Alternate lanes across the shower.
    lanes = [-1.52, .23, 1.52, -.65, .69, -.2, 1.08, -1.06]
    mesh = bpy.data.meshes.new("Lanes")
    mesh.from_pydata([((1.45+x)/sqrt(2), 0, (1.45-x)/sqrt(2)) for x in lanes*3], [], [])
    obj = bpy.data.objects.new("Emitter", mesh)
    scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.particle_system_add()
    system = obj.particle_systems[0]
    system.seed = 37
    ps = system.settings
    ps.count, ps.frame_start, ps.frame_end, ps.lifetime = 24, 1, 46, 17
    ps.lifetime_random = .12
    ps.physics_type = 'NEWTON'
    ps.emit_from = 'VERT'
    ps.use_emit_random = False
    ps.normal_factor, ps.factor_random = 0, .19
    ps.object_align_factor = (-2.85, 0, -2.27)
    ps.render_type = 'NONE'
    obj.show_instancer_for_render = False
    return obj


def comet(g, frame, tracks):
    warm = ["6e21a9", "fa2163", "ff821a", "ffe263", "fffdd5"]
    cold = ["4625ac", "4155ff", "009efd", "44f5ff", "eaffff"]
    for index, trail in tracks.items():
        colors = cold if index % 3 == 0 else warm
        head = trail[-1]
        radius = [.098, .213, .115, .169, .116, .191, .087, .122][index % 8]
        radius *= min(1, .41 + len(trail)*.16)
        # Three nested ribbons taper back through the particle's history.
        for j in range(3):
            n = min(len(trail)-1, 12 - 3*j)
            if n:
                points = [p + FRONT*(j*.052) for p in trail[-n-1:]]
                widths = [radius*(1.15-.29*j)*(.035+(i/n)**.81) for i in range(n+1)]
                g.ribbon(points, widths, colors[j:j+2])
        rng = Random(320*index + frame)
        axis = (head-trail[0]).normalized() if len(trail) > 1 else polar(3.9, 1)
        normal = FRONT.cross(axis).normalized()
        for i, p in enumerate(reversed(trail[-12:])):
            for _ in range(3):
                pos = p + normal*rng.choice([-1, 1])*radius*rng.uniform(.85, 1.95)
                pos += axis*rng.uniform(-.13, .13)
                g.shard(pos, -axis*rng.uniform(.06, .25), radius*rng.uniform(.06, .24),
                        colors[rng.randint(0, 3) if i < 6 else rng.randint(0, 1)])
        for j in range(3):
            center = head + FRONT*(.135+j*.016)
            r = radius*(1.15-.32*j)
            rim = g.add(*(center + polar(tau*k/12, r) for k in range(12)))
            hub, = g.add(center)
            for k in range(12):
                g.face(colors[j+2], hub, rim[k], rim[(k+1) % 12])
        g.shard(head + FRONT*.18, normal*radius*1.76, radius*.19, colors[4])
    rng = Random(854)
    for i in range(92):
        p = Vector((rng.uniform(-2.2, 2.2), .48, rng.uniform(-2.2, 2.2)))
        scale = .56 + .4*sin(i*3+frame*.41)
        color = rng.choice(["6267fb", "9583fd", "ff9c6f"])
        g.shard(p, polar(pi/2, .085*scale), .024*scale, color)
        if i % 4 == 0:
            g.shard(p, polar(0, .08*scale), .022*scale, color)


def setup():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.engine = 'CYCLES'
    from pathlib import Path as DevicePath
    import runpy
    runpy.run_path(str(DevicePath(__file__).resolve().parents[0] / 'cycles_device.py'))['configure'](s)
    s.cycles.samples = 48
    s.cycles.use_adaptive_sampling = False
    s.cycles.use_denoising = False
    s.cycles.max_bounces = 0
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


def write_sample(scene, obj, stem):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    mesh.calc_loop_triangles()
    source = dict(colors=[list(mat.diffuse_color[:3]) for mat in mesh.materials],
                  vertices=[list(evaluated.matrix_world @ v.co) for v in mesh.vertices],
                  triangles=[[*t.vertices, t.material_index] for t in mesh.loop_triangles])
    evaluated.to_mesh_clear()
    data = json.dumps(dict(meshes=[source], lights=[], fov=36, distance=8),
                      allow_nan=False, separators=(",", ":")).encode()
    assert 0 < len(source["triangles"]) < 6000 and len(data) < 1_700_000, stem
    stem.with_suffix(".json").write_bytes(data)
    scene.render.filepath = str(stem.with_suffix(".png"))
    bpy.ops.render.render(write_still=True)
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def generate(effect, scale):
    folder = OUT / effect.__name__
    folder.mkdir(parents=True, exist_ok=True)
    scene = setup()
    emitter = create_emitter(scene) if effect is comet else None
    tracks = {}
    preroll = 18 if emitter else 0
    for frame in range(1-preroll, max(FRAMES)+1):
        scene.frame_set(frame+preroll)
        if emitter:
            deps = bpy.context.evaluated_depsgraph_get()
            ps = emitter.evaluated_get(deps).particle_systems[0]
            for i, p in enumerate(ps.particles):
                if p.alive_state == 'ALIVE':
                    tracks.setdefault(i, []).append(p.location.copy())
                else:
                    tracks.pop(i, None)
        if frame not in FRAMES:
            continue
        geometry = Geometry()
        if emitter:
            assert tracks, frame
            effect(geometry, frame, tracks)
        else:
            effect(geometry, frame)
        write_sample(scene, geometry.build(scale), folder / str(frame))


generate(thunder, .95)
generate(chain, 1)
generate(vortex, .94)
generate(comet, 1)
