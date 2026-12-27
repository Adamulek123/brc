"""Export rest data only for rigs whose skinning matches Blender's evaluated mesh."""

import numpy as np


def collider_sample(v, transform, topology=None):
    """Fit primitives in object space. A rotated cube also has equidistant corners."""
    lo, hi = v.min(0), v.max(0)
    local = (hi + lo) / 2
    half = (hi - lo) / 2
    matrix = np.asarray(transform.to_3x3())
    sizes = np.linalg.norm(matrix, axis=0)
    if min(sizes * half) < 1e-6 or not np.allclose(
        matrix.T @ matrix, np.diag(sizes**2), atol=1e-5
    ):
        return None
    center = matrix @ local + np.asarray(transform.translation)
    points = (v - local) * sizes
    extents = half * sizes
    if np.allclose(abs(points), extents, atol=np.minimum(extents * 0.01, 1e-5)):
        # UV and face splits can duplicate corners, but cannot replace one.
        if len(np.unique(points > 0, axis=0)) != 8:
            return None
        shape = "box"
    else:
        radius = np.linalg.norm(points, axis=1)
        outer = radius.max()
        if (
            len(v) < 12
            or radius.min() < 0.98 * outer
            # Equal-radius cylinder rims can have a cubic bounding box.
            # A sphere must reach its fitted radius along every axis.
            or min(extents) < 0.94 * outer
        ):
            return None
        # A tilted cylinder can reach all three axis bounds. Its caps or
        # sides lie within radius / sqrt(2) of the center, while even an
        # inscribed regular icosahedron's faces are beyond 0.79 * radius.
        if topology is not None:
            for start in range(0, len(topology.tri), 4096):
                loops = topology.tri[start : start + 4096]
                a, b, c = points[topology.ids[loops.T]]
                normal = np.cross(b - a, c - a)
                offset = np.abs(np.einsum("ij,ij->i", a, normal))
                if np.any(offset < 0.75 * outer * np.linalg.norm(normal, axis=1)):
                    return None
        shape = "sphere"
        extents = np.repeat(outer, 3)
    return shape, [*center, *transform.to_quaternion(), *extents]


def collider_tracks(samples, center, scale, count, issues, objects):
    result = []
    for name, rows in samples.items():
        if (
            len(rows) != count
            or not all(rows)
            or any(row[0] != rows[0][0] for row in rows)
        ):
            obj = objects.get(name)
            if (
                obj
                and len(rows) == count
                and not obj.get("cloth")
                and not obj.get("skin")
            ):
                obj["mesh_collider"] = True
            else:
                issues.append({"code": "unsupported_collider", "object": name})
            continue
        keys = []
        for _, p in rows:
            keys.append(
                [
                    *((np.array(p[:3]) - center) * scale),
                    *p[3:7],
                    *(np.array(p[7:]) * scale),
                ]
            )
        if all(row == keys[0] for row in keys):
            keys = keys[:1]
        result.append({"name": name, "shape": rows[0][0], "keys": keys})
    return result


def matrix(value, precision=8):
    return [round(x, precision) for row in list(value)[:3] for x in row]


def bone_key(owners, rig, name):
    key = rig.name + "/" + name
    if owners.setdefault(key, rig) != rig:
        raise ValueError(f"Ambiguous bone track {key}")
    return key


def skin(obj, transform, selected, loops, basis, issues, owners):
    modifiers = [m for m in obj.modifiers if m.show_viewport]
    rigs = [m for m in modifiers if m.type == "ARMATURE" and m.object]
    if not rigs:
        return None

    def fallback(reason):
        issues.append({"code": "sampled_rig", "object": obj.name, "reason": reason})

    rig = rigs[0].object
    if len(modifiers) != 1 or obj.type != "MESH" or not rigs[0].use_vertex_groups:
        return fallback("modifier_stack")
    if not 1 <= len(rig.data.bones) <= 200:
        return fallback("bone_budget")
    names = [bone_key(owners, rig, b.name) for b in rig.data.bones]
    groups = {g.index: rig.data.bones.find(g.name) for g in obj.vertex_groups}
    normals = transform.to_3x3().inverted_safe().transposed()
    weights, vertices = [], []
    for vertex, loop in zip(selected, loops):
        v = obj.data.vertices[int(vertex)]
        influences = sorted(
            (
                (groups[g.group], g.weight)
                for g in v.groups
                if groups.get(g.group, -1) >= 0 and g.weight > 1e-6
            ),
            key=lambda p: -p[1],
        )
        if not influences or len(influences) > 4:
            return fallback("influence_count")
        total = sum(w for _, w in influences)
        weights.append([[idx + 1, w / total] for idx, w in influences])
        norm = normals @ obj.data.corner_normals[int(loop)].vector
        vertices.append([*(transform @ v.co), *norm.normalized()])
    return {
        "names": names,
        "weights": weights,
        "vertices": vertices,
        "rest": [
            matrix(basis @ rig.matrix_world @ b.matrix_local) for b in rig.data.bones
        ],
    }


def verify_skin(track, bones, center, scale, out, issues):
    skin = track.get("skin")
    if not skin:
        return

    def rigid(row):
        m = np.eye(4)
        m[:3] = np.asarray(row).reshape(3, 4)
        # Match the orthonormal basis reconstructed by CFrame.fromMatrix.
        a, b = m[:3, 0], m[:3, 1]
        a /= max(np.linalg.norm(a), 1e-12)
        b /= max(np.linalg.norm(b), 1e-12)
        m[:3, 2] = np.cross(a, b)
        return m

    def reject(reason):
        track.pop("skin")
        issues.append(
            {"code": "sampled_rig", "object": track["name"], "reason": reason}
        )

    if any(n not in bones for n in skin["names"]):
        return reject("missing_armature")
    rest = np.array([rigid(r) for r in skin["rest"]])
    if np.min(np.linalg.det(rest)) < 0.99999:
        return reject("non_rigid_bind")
    inv = np.linalg.inv(rest)
    v = np.asarray(skin["vertices"])
    vertex = np.column_stack((v[:, :3], np.ones(len(v))))
    ids = np.zeros((len(v), 4), np.int32)
    weights = np.zeros_like(ids, dtype=np.float32)
    for i, links in enumerate(skin["weights"]):
        for j, (index, w) in enumerate(links):
            ids[i, j] = index - 1
            weights[i, j] = w
    # Rust packs positive f32 weights with ties rounded up, then Luau
    # renormalizes the packed integers. Add the half in double precision.
    weights = np.floor((weights * np.float32(65535)).astype(float) + 0.5)
    weights /= weights.sum(axis=1, keepdims=True)
    maximum = 0.0
    for i, (obj, k) in enumerate(track["samples"]):
        posed = np.array([rigid(bones[n]["poses"][i]) for n in skin["names"]])
        if np.min(np.linalg.det(posed)) < 0.99999:
            return reject("non_rigid_pose")
        transforms = (posed @ inv)[:, :3, :]
        result = np.zeros((len(v), 3))
        for j in range(4):
            result += weights[:, j, None] * np.einsum(
                "ijk,ik->ij", transforms[ids[:, j]], vertex
            )
        expected = np.fromfile(out / f"{obj}-{k}.bin", dtype="<f4").reshape(-1, 6)[
            :, :3
        ]
        maximum = max(
            maximum, float(np.linalg.norm(result - expected, axis=1).max() * scale)
        )
        if maximum > 0.001:
            return reject("bind_error")
    skin["max_error"] = maximum
    v[:, :3] = (v[:, :3] - center) * scale
    skin["vertices"] = v.tolist()


def cloth(obj, selected, issues):
    sim = next(
        (m for m in obj.modifiers if m.type == "CLOTH" and m.show_viewport), None
    )
    if not sim:
        return None
    stack = [
        m
        for m in obj.modifiers
        if m.show_viewport and m.type not in ("PARTICLE_SYSTEM", "COLLISION")
    ]
    if (
        obj.type != "MESH"
        or stack[-1] != sim
        or any(m.type != "ARMATURE" for m in stack[:-1])
        or any(i >= len(obj.data.vertices) for i in selected)
    ):
        issues.append(
            {"code": "sampled_cloth", "object": obj.name, "reason": "topology"}
        )
        return None
    pins = obj.vertex_groups.get(sim.settings.vertex_group_mass)

    def weight(index):
        if pins:
            return next(
                (
                    g.weight
                    for g in obj.data.vertices[int(index)].groups
                    if g.group == pins.index
                ),
                0.0,
            )
        return 0.0

    return [[int(i), weight(i)] for i in selected]
