"""Camera-matched, scene-linear response and display-space appearance checks."""

import numpy as np

LIMITS = {"min_iou": 0.95, "max_rgb": 0.06, "max_response": 0.08, "max_unlit": 0.04}


def srgb(rgb):
    rgb = np.clip(rgb, 0, 1)
    return np.where(rgb <= 0.0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - 0.055)


def response(images, backgrounds):
    return (images["light"] - images["dark"]) / (backgrounds["light"] - backgrounds["dark"])


def validate(case, mask, images, config, *, source):
    size = config["size"]
    if mask.shape != (size, size) or mask.dtype != bool or mask.sum() < size or mask.all():
        raise ValueError("Invalid or blank silhouette")
    if set(images) != (
        {"light", "dark", "unlit"} if case in config["unlit_cases"] else {"light", "dark"}
    ):
        raise ValueError("Incomplete lighting pair")
    for mode, rgb in images.items():
        if rgb.shape != (size, size, 3) or not np.isfinite(rgb).all():
            raise ValueError("Invalid image dimensions or pixels")
        corners = rgb[[0, -1, 0, -1], [0, 0, -1, -1]]
        value = config["backgrounds"][mode]
        if np.max(np.abs(corners - value)) > 0.005:
            raise ValueError(f"{mode} background mismatch")
        if source and mode != "unlit" and np.abs(rgb[mask] - value).mean() < 0.001:
            raise ValueError(f"Blank {mode} reference")
    if source:
        gain = response(images, config["backgrounds"])[mask].mean()
        if case in {"opaque", "glow"} and abs(gain) > 0.04:
            raise ValueError("Opaque reference leaks background")
        if case == "alpha" and abs(gain - 0.65) > 0.04:
            raise ValueError("Reference does not reproduce authored opacity")
        if case in {"pane", "tumbler"} and gain < 0.1:
            raise ValueError("No transmitted background in glass reference")
        if "unlit" in images:
            expected = [0.85, 0.2, 0.03] if case == "glow" else [0, 0, 0]
            if np.max(np.abs(images["unlit"][mask].mean(axis=0) - expected)) > 0.04:
                raise ValueError("Reference emission disagrees with authored factors")


def compare(ref_mask, ref, out_mask, out, backgrounds):
    union = ref_mask | out_mask
    if not union.any():
        raise ValueError("Empty silhouettes")
    iou = float((ref_mask & out_mask).sum() / union.sum())
    rgb = {
        k: float(np.abs(srgb(ref[k][union]) - srgb(out[k][union])).mean())
        for k in ("dark", "light")
    }
    a, b = [response(images, backgrounds)[union] for images in (ref, out)]
    response_mae = float(np.abs(a - b).mean())
    result = {
        "iou": iou,
        "rgb": rgb,
        "response_mae": response_mae,
        "response_source": a.mean(axis=0).tolist(),
        "response_result": b.mean(axis=0).tolist(),
    }
    fails = [k for k, v in rgb.items() if v > LIMITS["max_rgb"]]
    if iou < LIMITS["min_iou"]:
        fails.append("iou")
    if response_mae > LIMITS["max_response"]:
        fails.append("response")
    if "unlit" in ref:
        a, b = ref["unlit"][union], out["unlit"][union]
        result.update(
            unlit_mae=float(np.abs(a - b).mean()),
            unlit_source=a.mean(axis=0).tolist(),
            unlit_result=b.mean(axis=0).tolist(),
        )
        if result["unlit_mae"] > LIMITS["max_unlit"]:
            fails.append("unlit")
    return dict(result, failed=fails)
