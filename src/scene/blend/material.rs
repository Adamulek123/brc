//! Constant material subset of scene_materials.py and material_audit.py.
use super::*;
use std::collections::HashMap;

// Blender 4.5 DNA_node_types.h and DNA_material_types.h.
const NODE_DO_OUTPUT: i32 = 1 << 6;
const NODE_MUTED: i32 = 1 << 9;
const NODE_LINK_VALID: i32 = 1 << 1;
const NODE_LINK_MUTED: i32 = 1 << 4;
const SOCK_IS_LINKED: i32 = 1 << 2;
const MA_BL_CULL_BACKFACE: i32 = 1 << 2;

fn surface(d: &Dna<'_>, tree: u64) -> Result<u64> {
    ensure!(
        d.text(tree, "idname")? == "ShaderNodeTree",
        "expected shader tree"
    );
    let nodes = d.list(tree, "nodes")?;
    let mut output = None;
    for &node in &nodes {
        d.require(node, "bNode")?;
        match d.text(node, "idname")?.as_str() {
            "ShaderNodeOutputMaterial" if d.i(node, "flag")? & NODE_DO_OUTPUT != 0 => {
                ensure!(output.replace(node).is_none(), "multiple active outputs");
            }
            // Even disconnected image nodes affect the exporter's UV handling.
            "ShaderNodeTexImage" => bail!("image texture requires Blender"),
            _ => {}
        }
    }
    let output = output.context("missing active material output")?;
    ensure!(
        d.i(output, "flag")? & NODE_MUTED == 0,
        "muted material output"
    );
    let links = d.list(tree, "links")?;
    let mut surface = None;
    for &link in &links {
        d.require(link, "bNodeLink")?;
        if d.ptr(link, "tonode")? == output {
            let socket = d.ptr(link, "tosock")?;
            d.require(socket, "bNodeSocket")?;
            let name = d.text(socket, "name")?;
            ensure!(name == "Surface", "linked material output {name}");
            ensure!(
                d.list(output, "inputs")?.contains(&socket)
                    && d.text(socket, "idname")? == "NodeSocketShader"
                    && d.text(socket, "identifier")? == "Surface"
                    && d.ptr(socket, "link")? == link
                    && d.i(link, "flag")? & (NODE_LINK_VALID | NODE_LINK_MUTED) == NODE_LINK_VALID,
                "invalid or muted surface link"
            );
            ensure!(surface.replace(link).is_none(), "multiple surface links");
        }
    }
    let link = surface.context("missing surface link")?;
    let node = d.ptr(link, "fromnode")?;
    let socket = d.ptr(link, "fromsock")?;
    d.require(socket, "bNodeSocket")?;
    ensure!(
        nodes.contains(&node)
            && d.text(node, "idname")? == "ShaderNodeBsdfPrincipled"
            && d.i(node, "flag")? & NODE_MUTED == 0
            && d.list(node, "outputs")?.contains(&socket)
            && d.text(socket, "name")? == "BSDF"
            && d.text(socket, "identifier")? == "BSDF"
            && d.text(socket, "idname")? == "NodeSocketShader",
        "expected an unmuted Principled BSDF surface"
    );
    for link in links {
        ensure!(d.ptr(link, "tonode")? != node, "linked Principled input");
    }
    Ok(node)
}

fn principled(d: &Dna<'_>, node: u64) -> Result<[u8; 10]> {
    let mut inputs = HashMap::new();
    for socket in d.list(node, "inputs")? {
        d.require(socket, "bNodeSocket")?;
        let name = d.text(socket, "name")?;
        ensure!(
            d.text(socket, "identifier")? == name,
            "unexpected Principled socket {name}"
        );
        ensure!(
            d.i(socket, "flag")? & SOCK_IS_LINKED == 0 && d.ptr(socket, "link")? == 0,
            "linked Principled input {name}"
        );
        let label = if name == "Anisotropic IOR Level" {
            "Anisotropic".into()
        } else {
            name
        };
        ensure!(
            inputs
                .insert(label, d.ptr(socket, "default_value")?)
                .is_none(),
            "duplicate Principled input"
        );
    }
    let value = |key: &str| {
        inputs
            .get(key)
            .copied()
            .with_context(|| format!("missing Principled input {key}"))
    };
    let scalar = |key: &str| -> Result<f32> {
        let p = value(key)?;
        d.require(p, "bNodeSocketValueFloat")?;
        d.f(p, "value")
    };
    let rgb = |key: &str| -> Result<[f32; 3]> {
        let p = value(key)?;
        d.require(p, "bNodeSocketValueRGBA")?;
        let [r, g, b, _] = d.floats::<4>(p, "value")?;
        Ok([r, g, b])
    };

    for (label, default) in [
        ("IOR", 1.5),
        ("Specular IOR Level", 0.5),
        ("Subsurface Weight", 0.0),
        ("Anisotropic", 0.0),
        ("Thin Film Thickness", 0.0),
        ("Diffuse Roughness", 0.0),
    ] {
        ensure!(
            (f64::from(scalar(label)?) - default).abs() <= 1e-5,
            "unsupported {label}"
        );
    }
    // evaluate() reports approximate_lobe even for weights below the audit tolerance.
    for label in ["Coat Weight", "Sheen Weight", "Transmission Weight"] {
        ensure!(scalar(label)? == 0., "unsupported {label}");
    }
    ensure!(
        rgb("Specular Tint")?
            .iter()
            .all(|&v| f64::from(v) >= 0.99999),
        "unsupported Specular Tint"
    );
    let emission = rgb("Emission Color")?;
    ensure!(
        scalar("Emission Strength")? == 0. || emission.iter().all(|&v| v <= 0.),
        "unsupported Emission"
    );
    Ok(encode(
        rgb("Base Color")?,
        scalar("Alpha")?,
        scalar("Metallic")?,
        scalar("Roughness")?,
    ))
}

fn encode(rgb: [f32; 3], alpha: f32, metal: f32, rough: f32) -> [u8; 10] {
    let byte = |v: f32| (v.clamp(0., 1.) * 255. + 0.5) as u8;
    let [r, g, b] = rgb.map(|c| {
        let c = c.clamp(0., 1.);
        byte(if c <= 0.0031308 {
            12.92 * c
        } else {
            1.055 * c.powf(1. / 2.4) - 0.055
        })
    });
    [
        r,
        g,
        b,
        byte(alpha),
        128,
        128,
        255,
        byte(metal),
        byte(rough),
        0,
    ]
}

fn material(d: &Dna<'_>, mat: u64) -> Result<(String, bool, [u8; 10])> {
    if mat == 0 {
        return Ok(("<default>".into(), true, encode([0.8; 3], 1., 0., 0.5)));
    }
    d.require(mat, "Material")?;
    let id = d.text(mat, "id.name")?;
    let name = id.strip_prefix("MA").context("invalid material ID")?;
    ensure!(
        d.ptr(mat, "id.lib")? == 0 && d.ptr(mat, "id.override_library")? == 0,
        "linked material {name}"
    );
    ensure!(
        d.ptr(mat, "adt")? == 0 && d.ptr(mat, "ipo")? == 0,
        "animated material {name}"
    );
    let tree = d.ptr(mat, "nodetree")?;
    if tree != 0 {
        d.require(tree, "bNodeTree")?;
        ensure!(d.ptr(tree, "adt")? == 0, "animated node tree on {name}");
    }
    let double_sided = d.i(mat, "blend_flag")? & MA_BL_CULL_BACKFACE == 0;
    let pixel = match d.i(mat, "use_nodes")? {
        0 => Ok(encode(
            [d.f(mat, "r")?, d.f(mat, "g")?, d.f(mat, "b")?],
            d.f(mat, "a")?,
            d.f(mat, "metallic")?,
            d.f(mat, "roughness")?,
        )),
        1 if tree != 0 => surface(d, tree).and_then(|node| principled(d, node)),
        _ => bail!("invalid material node tree on {name}"),
    }
    .with_context(|| format!("material {name}"))?;
    Ok((name.into(), double_sided, pixel))
}

pub(super) fn atlas(d: &Dna<'_>, materials: &[u64], size: usize) -> Result<(Vec<Tile>, Vec<u8>)> {
    ensure!(
        !materials.is_empty() && size <= 1024,
        "invalid material atlas"
    );
    let grid = (materials.len() - 1).isqrt() + 1;
    let stride = size / grid;
    ensure!(stride >= 8, "increase atlas size");
    let mut pixels = vec![[0; 10]; size * size];
    let mut tiles = Vec::with_capacity(materials.len());
    for (i, &mat) in materials.iter().enumerate() {
        let (name, double_sided, pixel) = material(d, mat)?;
        let x = i % grid * stride;
        let y = i / grid * stride;
        // Fill unused cells and remainder strips with the first material. For
        // constant maps the two-pixel edge padding is just the same color.
        if i == 0 {
            pixels.fill(pixel);
        } else {
            for row in pixels.chunks_exact_mut(size).skip(y).take(stride) {
                row.get_mut(x..x + stride)
                    .context("invalid atlas bounds")?
                    .fill(pixel);
            }
        }
        tiles.push(Tile {
            name,
            double_sided,
            rect: [x + 2, y + 2, stride - 4],
            fit_height: None,
            clear_wall: None,
            strips: None,
            constant: false,
            glossy_coat: 0.,
            clear_sheet: false,
            panel: None,
            relief: None,
        });
    }
    Ok((tiles, pixels.into_flattened()))
}

#[test]
fn only_base_color_uses_srgb() {
    assert_eq!(
        encode([0.0, 0.003, 0.5], 0.5, 0.25, 0.75),
        [0, 10, 188, 128, 128, 128, 255, 64, 191, 0]
    );
    assert_eq!(
        encode([-1., 0.8, 2.], 2., -1., 0.5),
        [0, 231, 255, 255, 128, 128, 255, 0, 128, 0]
    );
}
