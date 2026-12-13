//! Static Blender 4.5 CustomData meshes. Keep loop attributes in source space
//! until vertex splitting, just like scene_export.extract.
use super::*;

struct Layer {
    name: String,
    kind: i32,
    active: i32,
    data: u64,
}

fn layers(d: &Dna<'_>, mesh: u64, domain: &str) -> Result<Vec<Layer>> {
    let n = usize::try_from(d.i(mesh, &format!("{domain}.totlayer"))?)?;
    ensure!(
        n <= 256 && d.ptr(mesh, &format!("{domain}.external"))? == 0,
        "external or excessive mesh layers"
    );
    let base = d.ptr(mesh, &format!("{domain}.layers"))?;
    let mut result = Vec::with_capacity(n);
    for i in 0..n {
        let p = d.item(base, "CustomDataLayer", i)?;
        let name = d.text(p, "name")?;
        let kind = d.i(p, "type")?;
        ensure!(
            name != "custom_normal" && kind != 41,
            "custom split normals require Blender"
        );
        ensure!(
            !result.iter().any(|l: &Layer| l.name == name),
            "duplicate mesh layer {name}"
        );
        result.push(Layer {
            name,
            kind,
            active: d.i(p, "active")?,
            data: d.ptr(p, "data")?,
        });
    }
    Ok(result)
}

fn attribute(layers: &[Layer], name: &str, kind: i32) -> Result<Option<u64>> {
    let Some(layer) = layers.iter().find(|l| l.name == name) else {
        return Ok(None);
    };
    ensure!(layer.kind == kind, "invalid type for mesh layer {name}");
    Ok(Some(layer.data))
}

fn words<const N: usize>(bytes: &[u8], n: usize) -> Result<&[[[u8; 4]; N]]> {
    ensure!(bytes.len() == n * N * 4, "inconsistent mesh array length");
    Ok(bytes.as_chunks::<4>().0.as_chunks::<N>().0)
}

fn ids(d: &Dna<'_>, layers: &[Layer], name: &str, n: usize) -> Result<Vec<u32>> {
    let p = attribute(layers, name, 11)?.with_context(|| format!("missing {name}"))?;
    d.require(p, "MIntProperty")?;
    Ok(words::<1>(d.bytes(p, "")?, n)?
        .iter()
        .map(|&[v]| u32::from_le_bytes(v))
        .collect())
}

fn sharp(d: &Dna<'_>, layers: &[Layer], name: &str, n: usize) -> Result<Vec<u8>> {
    let Some(p) = attribute(layers, name, 50)? else {
        return Ok(vec![0; n]);
    };
    let flags = d.bytes(p, "")?;
    ensure!(
        flags.len() == n && flags.iter().all(|&b| b <= 1),
        "invalid {name} flags"
    );
    Ok(flags.to_vec())
}

fn uv_map(d: &Dna<'_>, mesh: u64, layers: &[Layer], n: usize) -> Result<Vec<[f32; 2]>> {
    let mut maps = layers.iter().filter(|l| l.kind == 49);
    let first = maps
        .clone()
        .next()
        .context("missing UVs require Blender unwrapping")?;
    let active = d.ptr(mesh, "active_uv_map_attribute")?;
    let map = if active == 0 {
        maps.nth(usize::try_from(first.active)?)
    } else {
        let name = d.text(active, "")?;
        maps.find(|l| l.name == name)
    }
    .context("invalid active UV map")?;
    d.require(map.data, "vec2f")?;
    words::<2>(d.bytes(map.data, "")?, n)?
        .iter()
        .map(|v| {
            let [u, v] = v.map(f32::from_le_bytes);
            ensure!(
                [u, v].iter().all(|c| (-0.0001..=1.0001).contains(c)),
                "unsupported UV range"
            );
            Ok([u, 1. - v])
        })
        .collect()
}

// The angle approximation used by Blender 4.5 for vertex and split normals.
fn angle(dot: f32) -> f32 {
    use std::f32::consts::{FRAC_PI_2, PI};
    let m = 1. - (1. - dot.abs().min(1.));
    let a =
        (1. - m).sqrt() * (FRAC_PI_2 + m * (-0.213_300_99 + m * (0.077_980_48 - m * 0.021_640_95)));
    if dot < 0. { PI - a } else { a }
}

struct Corner {
    vertex: u32,
    normal: Vec3,
    weight: f32,
}

// Blender's vector math divides by length for edge and vertex normals.
// Face normals use the reciprocal multiply in the Newell routine below.
fn unit(v: Vec3) -> Result<Vec3> {
    let squared = v.length_squared();
    ensure!(
        squared.is_finite() && squared > 1e-35,
        "degenerate mesh direction"
    );
    Ok(v / squared.sqrt())
}

fn polygon(points: &[Vec3], base: u32, indices: &mut Vec<u32>) -> Result<Vec3> {
    match points {
        [_, _, _] => indices.extend([base, base + 1, base + 2]),
        &[a, b, c, d] => {
            // Blender changes diagonal only when the two triangles disagree.
            let diagonal = c - a;
            let flip = (b - a).cross(diagonal).dot((d - a).cross(diagonal));
            ensure!(flip.is_finite(), "invalid quad");
            let order: [u32; 6] = if flip > 0. {
                [0, 1, 3, 1, 2, 3]
            } else {
                [0, 1, 2, 0, 2, 3]
            };
            indices.extend(order.map(|i| base + i));
        }
        _ => bail!("expected a triangle or quad"),
    }
    // Newell sum, beginning with the closing edge as in Blender's normal cache.
    let mut prev = *points.last().context("empty polygon")?;
    let mut sum = Vec3::ZERO;
    for &p in points {
        let diff = prev - p;
        let add = prev + p;
        sum += Vec3::new(diff.y * add.z, diff.z * add.x, diff.x * add.y);
        prev = p;
    }
    let area = sum.length();
    ensure!(area.is_finite() && area > 0., "degenerate mesh face");
    Ok(sum * area.recip())
}

fn smooth(corners: &mut [Corner], vertices: usize) -> Result<()> {
    let mut sums = vec![Vec3::ZERO; vertices];
    for c in corners.iter() {
        *sums
            .get_mut(c.vertex as usize)
            .context("invalid vertex index")? += c.normal * c.weight;
    }
    for c in corners {
        let sum = *sums
            .get(c.vertex as usize)
            .context("invalid vertex index")?;
        c.normal = unit(sum)?;
    }
    Ok(())
}

// A smooth manifold edge continues a fan at both endpoints. Open fans start
// at a boundary, and closed ones start at their lowest loop index.
struct Side {
    edge: u32,
    start: u32,
    end: u32,
    sharp: bool,
}

#[derive(Default, Clone)]
struct Link {
    next: Option<u32>,
    incoming: bool,
    visited: bool,
}

fn split_normals(corners: &mut [Corner], sides: &mut [Side]) -> Result<()> {
    sides.sort_unstable_by_key(|s| s.edge);
    let mut links = vec![Link::default(); corners.len()];
    let vertex = |i: u32| {
        corners
            .get(i as usize)
            .map(|c| c.vertex)
            .context("invalid edge corner")
    };
    for group in sides.chunk_by(|a, b| a.edge == b.edge) {
        let [a, b] = group else { continue };
        if a.sharp
            || b.sharp
            || vertex(a.start)? != vertex(b.end)?
            || vertex(b.start)? != vertex(a.end)?
        {
            continue;
        }
        for (from, to) in [(a.end, b.start), (b.end, a.start)] {
            links
                .get_mut(from as usize)
                .context("invalid fan start")?
                .next = Some(to);
            links
                .get_mut(to as usize)
                .context("invalid fan end")?
                .incoming = true;
        }
    }

    let mut fan = Vec::new();
    for closed in [false, true] {
        for start in 0..corners.len() {
            let first = links.get(start).context("missing corner")?;
            if first.visited || first.incoming != closed {
                continue;
            }
            let mut next = Some(start as u32);
            let mut sum = Vec3::ZERO;
            fan.clear();
            while let Some(i) = next {
                let link = links.get_mut(i as usize).context("invalid fan link")?;
                if link.visited {
                    break;
                }
                link.visited = true;
                next = link.next;
                let corner = corners.get(i as usize).context("missing corner")?;
                sum += corner.normal * corner.weight;
                fan.push(i);
            }
            if fan.len() > 1 {
                let normal = unit(sum)?;
                for &i in &fan {
                    corners
                        .get_mut(i as usize)
                        .context("missing corner")?
                        .normal = normal;
                }
            }
        }
    }
    Ok(())
}

fn geometry(
    positions: &[Vec3],
    verts: &[u32],
    edges: &[u32],
    endpoints: &[[[u8; 4]; 2]],
    offsets: &[[[u8; 4]; 1]],
    sharp_faces: &[u8],
    sharp_edges: &[u8],
) -> Result<(Vec<Corner>, Vec<u32>)> {
    let flat = !sharp_faces.contains(&0) || !sharp_edges.contains(&0);
    let split = !flat && (sharp_faces.contains(&1) || sharp_edges.contains(&1));
    let mut sides = Vec::with_capacity(if split { verts.len() } else { 0 });
    let mut corners = Vec::with_capacity(verts.len());
    let mut indices = Vec::with_capacity(verts.len() * 2);
    let mut offsets = offsets.iter().map(|&[v]| u32::from_le_bytes(v) as usize);
    ensure!(offsets.next() == Some(0), "invalid start of face data");
    for (end, &sharp_face) in offsets.zip(sharp_faces) {
        let start = corners.len();
        let face = verts.get(start..end).context("bad face offsets")?;
        ensure!(
            matches!(face.len(), 3 | 4),
            "only triangles and quads supported"
        );
        let mut points = [Vec3::ZERO; 4];
        for (out, &id) in points.iter_mut().zip(face) {
            *out = *positions
                .get(id as usize)
                .context("vertex index out of bounds")?;
        }
        let points = points.get(..face.len()).context("invalid face length")?;
        let normal = polygon(points, start as u32, &mut indices)?;
        let mut prev = *points.last().context("missing last corner")?;
        for (i, (&vertex, &p)) in face.iter().zip(points).enumerate() {
            let next = (i + 1) % face.len();
            let q = *points.get(next).context("missing next corner")?;
            let edge = *edges.get(start + i).context("missing corner edge")?;
            let to = *face.get(next).context("missing next vertex")?;
            let [a, b] = endpoints
                .get(edge as usize)
                .context("missing edge endpoints")?
                .map(u32::from_le_bytes);
            ensure!(
                a != b && ((a, b) == (vertex, to) || (a, b) == (to, vertex)),
                "inconsistent mesh edge"
            );
            let sharp_edge = *sharp_edges
                .get(edge as usize)
                .context("invalid edge index")?;
            if split {
                sides.push(Side {
                    edge,
                    start: (start + i) as u32,
                    end: (start + next) as u32,
                    sharp: sharp_face != 0 || sharp_edge != 0,
                });
            }
            let weight = if flat {
                1.
            } else {
                let a = unit(prev - p)?;
                let b = unit(q - p)?;
                angle(a.dot(b))
            };
            corners.push(Corner {
                vertex,
                normal,
                weight,
            });
            prev = p;
        }
    }
    ensure!(corners.len() == verts.len(), "incomplete face data");
    if split {
        split_normals(&mut corners, &mut sides)?;
    } else if !flat {
        smooth(&mut corners, positions.len())?;
    }
    Ok((corners, indices))
}

fn count(d: &Dna<'_>, mesh: u64, field: &str) -> Result<usize> {
    let n = usize::try_from(d.i(mesh, field)?)?;
    ensure!(
        (1..=1_000_000).contains(&n),
        "empty or oversized mesh {field}"
    );
    Ok(n)
}

struct Mesh {
    positions: Vec<Vec3>,
    corners: Vec<Corner>,
    indices: Vec<u32>,
    texcoords: Vec<[f32; 2]>,
}

fn decode(d: &Dna<'_>, mesh: u64) -> Result<Mesh> {
    d.require(mesh, "Mesh")?;
    ensure!(
        d.i(mesh, "attribute_storage.dna_attributes_num")? == 0,
        "unsupported mesh attribute storage"
    );
    let nv = count(d, mesh, "totvert")?;
    let ne = count(d, mesh, "totedge")?;
    let nf = count(d, mesh, "totpoly")?;
    let nc = count(d, mesh, "totloop")?;
    ensure!(
        (3 * nf..=4 * nf).contains(&nc),
        "expected triangles and quads"
    );

    let vdata = layers(d, mesh, "vdata")?;
    let edata = layers(d, mesh, "edata")?;
    let pdata = layers(d, mesh, "pdata")?;
    let ldata = layers(d, mesh, "ldata")?;
    if let Some(p) = attribute(&pdata, "material_index", 11)? {
        d.require(p, "MIntProperty")?;
        let slots = d.bytes(p, "")?;
        ensure!(
            slots.len() == 4 * nf && slots.iter().all(|&b| b == 0),
            "expected only material slot zero"
        );
    }
    let pos = attribute(&vdata, "position", 48)?.context("missing mesh positions")?;
    d.require(pos, "vec3f")?;
    let positions = words::<3>(d.bytes(pos, "")?, nv)?
        .iter()
        .map(|p| Vec3::from_array(p.map(f32::from_le_bytes)))
        .collect::<Vec<_>>();
    ensure!(
        positions.iter().all(|p| p.is_finite()),
        "nonfinite mesh position"
    );
    let offsets = words::<1>(d.bytes(d.ptr(mesh, "poly_offset_indices")?, "")?, nf + 1)?;
    let edges = attribute(&edata, ".edge_verts", 46)?.context("missing mesh edges")?;
    d.require(edges, "vec2i")?;
    let (corners, indices) = geometry(
        &positions,
        &ids(d, &ldata, ".corner_vert", nc)?,
        &ids(d, &ldata, ".corner_edge", nc)?,
        words::<2>(d.bytes(edges, "")?, ne)?,
        offsets,
        &sharp(d, &pdata, "sharp_face", nf)?,
        &sharp(d, &edata, "sharp_edge", ne)?,
    )?;
    Ok(Mesh {
        positions,
        corners,
        indices,
        texcoords: uv_map(d, mesh, &ldata, nc)?,
    })
}

pub(super) fn read(
    d: &Dna<'_>,
    obj: u64,
    transform: Mat3,
    translation: Vec3,
    material: usize,
) -> Result<(Object, Vec<[f32; 6]>)> {
    let Mesh {
        positions,
        corners,
        mut indices,
        texcoords,
    } = decode(d, d.ptr(obj, "data")?)?;
    // np.unique(axis=0) sorts signed integer views of unrounded UVs and
    // object-space normals. Signed zero, UV seams and split normals matter.
    let bits = |v: f32| v.to_bits() as i32;
    let mut keys = corners
        .into_iter()
        .zip(texcoords)
        .enumerate()
        .map(|(i, (c, uv))| ((c.vertex, uv.map(bits), c.normal.to_array().map(bits)), i))
        .collect::<Vec<_>>();
    keys.sort_unstable_by_key(|&(key, _)| key);
    // Match mathutils.inverted_safe on nonsingular matrices. Divide each
    // cofactor directly to avoid rounding the reciprocal determinant.
    let [x, y, z] = [transform.x_axis, transform.y_axis, transform.z_axis];
    let cofactor = y.cross(z);
    let det = x.dot(cofactor);
    ensure!(det.is_finite() && det != 0., "singular mesh transform");
    let normal_matrix = Mat3::from_cols(cofactor / det, z.cross(x) / det, x.cross(y) / det);
    let mut remap = vec![0u32; keys.len()];
    let mut sample = Vec::new();
    let mut uv = Vec::new();
    let float = |v: i32| f32::from_bits(v as u32);
    for group in keys.chunk_by(|a, b| a.0 == b.0) {
        let &((vertex, tex, normal), _) = group.first().context("missing vertex")?;
        for &(_, i) in group {
            *remap.get_mut(i).context("invalid remap")? = sample.len() as u32;
        }
        let p =
            transform * *positions.get(vertex as usize).context("invalid vertex")? + translation;
        let n = normal_matrix * Vec3::from_array(normal.map(float));
        let n = n / n.length().max(1e-10);
        ensure!(p.is_finite() && n.is_finite(), "nonfinite mesh transform");
        sample.push([p.x, p.y, p.z, n.x, n.y, n.z]);
        uv.push(tex.map(|v| (float(v).clamp(0., 1.) * 1e7).round_ties_even() / 1e7));
    }
    for tri in indices.chunks_exact_mut(3) {
        if det < 0. {
            tri.reverse()
        }
        for i in tri {
            *i = *remap.get(*i as usize).context("invalid triangle corner")?;
        }
    }
    let object = Object {
        name: d
            .text(obj, "id.name")?
            .strip_prefix("OB")
            .context("invalid object name")?
            .to_owned(),
        groups: vec![Group { material, indices }],
        uv,
        samples: Vec::new(),
        mesh_collider: false,
        self_distance: None,
        skin: None,
        cloth: None,
    };
    Ok((object, sample))
}
