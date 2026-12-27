"""Sample lights in the same basis as geometry. Positions stay in source units."""

import math


def srgb(linear):
    x = min(1, max(0, linear))
    return 12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055


def sample_lamp(tracks, obj, transform):
    data = obj.data
    track = tracks.setdefault(
        obj.name,
        {"name": obj.name, "kind": data.type, "shadows": data.use_shadow, "keys": []},
    )
    if track["kind"] != data.type:
        raise ValueError(f"Changing light type on {obj.name}")
    if not obj.hide_render:
        track["visible"] = True
    rotation = transform.to_quaternion().to_matrix().to_4x4()
    rotation.translation = transform.translation
    width = data.size if data.type == "AREA" else 0.1
    height = (
        data.size_y
        if data.type == "AREA" and data.shape in {"RECTANGLE", "ELLIPSE"}
        else width
    )
    angle = (
        data.spot_size
        if data.type == "SPOT"
        else data.spread
        if data.type == "AREA"
        else math.pi
    )
    track["keys"].append(
        {
            "frame": [x for row in list(rotation)[:3] for x in row],
            "color": [srgb(c) for c in data.color],
            "energy": max(0, data.energy) if not obj.hide_render else 0,
            "angle": math.degrees(angle),
            "size": [width, height],
            "range": data.cutoff_distance if data.use_custom_distance else 0,
        }
    )


def finish_lamps(tracks, scale, issues):
    lights = []
    for track in tracks.values():
        if not track.pop("visible", False):
            continue
        lights.append(track)
        sun = track["kind"] == "SUN"
        clipped = False
        for key in track["keys"]:
            energy = key.pop("energy")
            # Normalize distances to the exported mesh. Fit point intensity
            # at half range, with a fixed falloff radius for animated power.
            radius = key["range"] * scale or 12
            key["range"] = min(60, max(0.01, radius))
            if sun:
                power = energy / (math.pi * 0.5)
            else:
                # Empirical native falloff calibration, one gain per emitter
                # type. A cone and a rectangle direct energy into a smaller
                # solid angle than an isotropic point source.
                gain = {"POINT": 2, "SPOT": 13, "AREA": 14}[track["kind"]]
                power = energy * scale**2 * gain / (math.pi**2 * key["range"] ** 2)
            key["brightness"] = min(power, 1000)
            key["angle"] = min(180, key["angle"])
            size = [d * scale for d in key["size"]]
            key["size"] = [max(0.001, min(2048, d)) for d in size]
            clipped |= power > 1000 or radius != key["range"]
            if track["kind"] == "AREA":
                clipped |= size != key["size"]
        issues.append(
            {
                "code": "sun_metadata" if sun else "approximate_falloff",
                "object": track["name"],
                "clipped": clipped,
            }
        )
    return lights
