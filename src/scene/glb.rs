//! Static GLB from the final fitted pose and atlas. Positions are in source
//! units relative to the original scene origin. The optional hierarchy uses source-local rows.
use super::{Part, decode_vertex, direct::decode_table, map_size, raster::TangentFrame};
use crate::pixels::Image;
use anyhow::{Context, Result, ensure};
#[cfg(test)]
use base64::prelude::*;
use glam::{Mat3, Mat4, Vec2, Vec3, Vec4};
use gltf::binary::{Glb, Header};
use serde_json::{Value, json};

// Scene.luau resets its vertex map every 16,000 triangles, per part. Even
// with a split at every corner the local indices fit below u16::MAX.
const PIECE: usize = 48_000;
// Keep exports within the same bounds as the BRC GLB inspector.
const MAX_JSON: usize = 8 << 20;
const MAX_VERTICES: usize = 4_000_000;
const MAX_INDICES: usize = 9_000_000;

#[derive(Default)]
struct Buffer {
    bin: Vec<u8>,
    views: Vec<Value>,
    accessors: Vec<Value>,
    images: Vec<Value>,
}

impl Buffer {
    fn align(&mut self) -> usize {
        let start = self.bin.len().next_multiple_of(4);
        self.bin.resize(start, 0);
        start
    }

    fn texture(&mut self, png: Vec<u8>) -> Value {
        let start = self.align();
        self.bin.extend(png);
        let index = self.images.len();
        self.images
            .push(json!({"bufferView": self.views.len(), "mimeType": "image/png"}));
        self.views
            .push(json!({"buffer": 0, "byteOffset": start, "byteLength": self.bin.len() - start}));
        json!({"index": index})
    }

    fn material(&mut self, atlas: &[u8], side: usize) -> Result<Value> {
        let [color, normal, metal, rough] = [0, 4, 7, 8].map(|c| map_size(atlas, side, false, c));
        let mapped = normal > 1 || atlas[4..7] != [128, 128, 255];
        let packed = metal > 1 || rough > 1;
        // The fit caps the side at 256. At most three independent RGB
        // images are live on the existing pool, always appended in slot order.
        fn encode(atlas: &[u8], size: usize, rgb: impl Fn(&[u8]) -> [u8; 3]) -> Result<Vec<u8>> {
            Image {
                w: size,
                h: size,
                data: atlas.chunks_exact(10).take(size * size).map(rgb).collect(),
            }
            .encode()
        }
        let base = || (color > 1).then(|| encode(atlas, color, |p| [p[0], p[1], p[2]]));
        let mr = || {
            packed.then(|| {
                encode(atlas, side, |p| {
                    [
                        255,
                        if rough == 1 { 255 } else { p[8] },
                        if metal == 1 { 255 } else { p[7] },
                    ]
                })
            })
        };
        let bump = || mapped.then(|| encode(atlas, normal, |p| [p[4], p[5], p[6]]));
        let (base, (mr, bump)) = if side >= 128 && (packed || mapped) {
            rayon::join(base, || rayon::join(mr, bump))
        } else {
            (base(), (mr(), bump()))
        };
        let mut pbr = json!({});
        if let Some(png) = base {
            pbr["baseColorTexture"] = self.texture(png?);
        } else {
            // Only the base color PNG uses sRGB. Factors are linear.
            let [r, g, b] = [0, 1, 2].map(|c| decode_table()[atlas[c] as usize]);
            pbr["baseColorFactor"] = json!([r, g, b, 1.]);
        }
        if metal == 1 {
            pbr["metallicFactor"] = json!(atlas[7] as f32 / 255.);
        }
        if rough == 1 {
            pbr["roughnessFactor"] = json!(atlas[8] as f32 / 255.);
        }
        if let Some(png) = mr {
            pbr["metallicRoughnessTexture"] = self.texture(png?);
        }
        let mut material = json!({"pbrMetallicRoughness":pbr});
        if let Some(png) = bump {
            material["normalTexture"] = self.texture(png?);
        }
        Ok(material)
    }

    fn primitive(
        &mut self,
        vertices: &mut [Vertex],
        indices: &[u16],
        material: usize,
        world: &World,
        mapped: bool,
    ) -> Result<Value> {
        let textured = !self.images.is_empty();
        let stride = if mapped {
            48
        } else if textured {
            32
        } else {
            24
        };
        let start = self.align();
        self.bin
            .reserve(stride * vertices.len() + 2 * indices.len());
        let mut lo = Vec3::splat(f32::INFINITY);
        let mut hi = Vec3::splat(f32::NEG_INFINITY);
        for v in vertices.iter_mut() {
            let p = world.rotation * (v.position / world.scale + world.center);
            ensure!(p.is_finite(), "non-finite GLB position");
            v.position = p;
            let n = (world.rotation * v.normal).normalize();
            lo = lo.min(p);
            hi = hi.max(p);
            self.bin.extend(
                p.to_array()
                    .into_iter()
                    .chain(n.to_array())
                    .flat_map(f32::to_le_bytes),
            );
            if textured {
                self.bin
                    .extend(v.uv.to_array().into_iter().flat_map(f32::to_le_bytes));
            }
            if mapped {
                let t = world.rotation * v.tangent.truncate();
                let t = n
                    .cross(t)
                    .cross(n)
                    .try_normalize()
                    .unwrap_or_else(|| n.any_orthonormal_vector());
                self.bin.extend(
                    t.extend(v.tangent.w)
                        .to_array()
                        .into_iter()
                        .flat_map(f32::to_le_bytes),
                );
            }
        }
        // Restoring a distant origin can erase detail even when the packed
        // triangle is sound. Check the exact f32 coordinates sent to Studio.
        for &[a, b, c] in indices.as_chunks::<3>().0 {
            let [a, b, c] = [a, b, c].map(|i| vertices[i as usize].position.as_dvec3());
            ensure!(
                (b - a).cross(c - a) != glam::DVec3::ZERO,
                "GLB triangle collapsed in world coordinates. Move the prop closer to the scene origin"
            );
        }
        let view = self.views.len();
        self.views.push(
            json!({"buffer":0,"byteOffset":start,"byteLength":self.bin.len()-start,
            "byteStride":stride,"target":34962}),
        );
        let mut attributes = json!({});
        for (name, offset, kind) in [
            ("POSITION", 0, "VEC3"),
            ("NORMAL", 12, "VEC3"),
            ("TEXCOORD_0", 24, "VEC2"),
            ("TANGENT", 32, "VEC4"),
        ] {
            if offset >= stride {
                break;
            }
            let mut a = json!({"bufferView":view,"byteOffset":offset,"componentType":5126,
                "count":vertices.len(),"type":kind});
            if name == "POSITION" {
                a["min"] = json!(lo.to_array());
                a["max"] = json!(hi.to_array());
            }
            attributes[name] = self.accessors.len().into();
            self.accessors.push(a);
        }
        let start = self.bin.len();
        self.bin
            .extend(indices.iter().flat_map(|i| i.to_le_bytes()));
        self.views.push(
            json!({"buffer":0,"byteOffset":start,"byteLength":self.bin.len()-start,"target":34963}),
        );
        self.accessors.push(
            json!({"bufferView":view+1,"componentType":5123,"type":"SCALAR","count":indices.len()}),
        );
        Ok(json!({"attributes":attributes,"indices":self.accessors.len()-1,"material":material}))
    }
}

struct World {
    rotation: Mat3,
    center: Vec3,
    scale: f32,
}

struct Vertex {
    position: Vec3,
    normal: Vec3,
    uv: Vec2,
    tangent: Vec4,
}

// Both importers already corrected winding and put V down. Use the same
// +green-up tangent frame as the normal bake, including on mirrored charts.
fn piece(
    part: &Part,
    vertex: impl Fn(usize) -> (Vec3, Vec3),
    chunk: &[u32],
    remap: &mut [[u16; 2]],
    mapped: bool,
) -> (Vec<Vertex>, Vec<u16>) {
    let mut vertices: Vec<Vertex> = Vec::with_capacity(chunk.len().min(part.uv.len()));
    let mut indices = Vec::with_capacity(chunk.len());
    for tri in chunk.chunks_exact(3) {
        let ids = [tri[0], tri[1], tri[2]].map(|i| i as usize);
        let points = ids.map(|i| {
            if let Some(v) = vertices.get(remap[i][0] as usize) {
                (v.position, v.normal)
            } else {
                let (p, n) = vertex(i);
                (p, n.normalize_or(Vec3::Y))
            }
        });
        let normals = points.map(|(_, n)| n);
        let uv = ids.map(|i| Vec2::from_array(part.uv[i]));
        let mut sign = 0.;
        let tangents = if mapped {
            let frame = TangentFrame::new(points.map(|v| v.0), uv);
            normals.map(|n| {
                let Some((t, b)) = frame.axes(n) else {
                    return Vec3::ZERO;
                };
                sign += n.cross(t).dot(b);
                t
            })
        } else {
            [Vec3::ZERO; 3]
        };
        // glTF expects a common handedness on all three corners. Never
        // average two opposite frames into the same shared vertex.
        let handedness = if sign < 0. { -1. } else { 1. };
        for (k, i) in ids.into_iter().enumerate() {
            // Keep the last two tangent groups. A folded chart can alternate
            // between directions even when the handedness stays the same.
            let slots = &mut remap[i];
            let next = tangents[k];
            let compatible = |id: u16| {
                let Some(v) = vertices.get(id as usize) else {
                    return false;
                };
                let current = v.tangent.truncate();
                v.tangent.w == handedness
                    && ((current == Vec3::ZERO && next == Vec3::ZERO)
                        || current.dot(next) >= 0.98 * current.length().max(f32::EPSILON))
            };
            if slots[0] == u16::MAX || (mapped && !compatible(slots[0])) {
                if mapped && compatible(slots[1]) {
                    slots.swap(0, 1);
                } else {
                    *slots = [vertices.len() as u16, slots[0]];
                    vertices.push(Vertex {
                        position: points[k].0,
                        normal: normals[k],
                        uv: uv[k],
                        tangent: Vec3::ZERO.extend(handedness),
                    });
                }
            }
            vertices[slots[0] as usize].tangent += next.extend(0.);
            indices.push(slots[0]);
        }
    }
    (vertices, indices)
}

pub(super) fn encode(
    parts: &[Part],
    center: [f32; 3],
    scale: f32,
    atlas: &[u8],
    side: usize,
    basis: Option<[[f32; 4]; 4]>,
    layout: Option<&super::structure::Layout>,
) -> Result<Vec<u8>> {
    ensure!(
        (1..=1024).contains(&side) && atlas.len() == side * side * 10,
        "invalid GLB atlas"
    );
    ensure!(
        !parts.is_empty()
            && scale.is_finite()
            && scale > 0.
            && center.into_iter().all(f32::is_finite),
        "invalid GLB scene"
    );
    // Stage stores rows. Reading them as columns inverts the inspection
    // rotation, including Blender's optional reverse view. Convert Z-up to Y-up.
    let inverse = Mat4::from_cols_array_2d(&basis.context("missing scene basis for GLB")?);
    ensure!(
        inverse.is_finite()
            && inverse.w_axis == Vec4::W
            && inverse.determinant() > 0.
            && (inverse.transpose() * inverse).abs_diff_eq(Mat4::IDENTITY, 1e-4),
        "invalid GLB scene basis"
    );
    let world = World {
        rotation: Mat3::from_cols(Vec3::X, Vec3::NEG_Z, Vec3::Y) * Mat3::from_mat4(inverse),
        center: Vec3::from_array(center),
        scale,
    };
    let mut out = Buffer::default();
    let material = out.material(atlas, side)?;
    let mapped = material.get("normalTexture").is_some();
    let mut materials = Vec::new();
    let mut nodes = Vec::new();
    let mut meshes = layout.map_or_else(Vec::new, |l| l.source.meshes.clone());
    let mut vertices_left = MAX_VERTICES;
    let mut indices_left = MAX_INDICES;
    let mut metadata_left = MAX_JSON;
    let local = World {
        rotation: Mat3::IDENTITY,
        center: Vec3::ZERO,
        scale: 1.,
    };
    let count = layout.map_or(parts.len(), |l| l.unique.len());
    let first = &parts[layout.map_or(0, |l| l.unique[0].part)];
    for i in 0..count {
        let linked = layout.map(|l| (l, &l.unique[i]));
        let part = &parts[linked.map_or(i, |(_, p)| p.part)];
        let level = match linked {
            Some((_, p)) => &p.indices,
            None => part.levels.first().context("missing GLB geometry")?,
        };
        let count = part.uv.len();
        ensure!(
            part.keys == [1]
                && part.poses.len() == 1
                && part.skin.is_none()
                && part.cloth.is_none()
                && !part.mesh_collider,
            "GLB requires a static pose"
        );
        ensure!(
            count <= MAX_VERTICES
                && part.poses[0].len() == count * 16
                && part.uv.iter().flatten().all(|v| v.is_finite()),
            "invalid GLB vertices"
        );
        ensure!(
            !level.is_empty()
                && level.len() <= indices_left
                && level.len().is_multiple_of(3)
                && level.iter().all(|&i| (i as usize) < count),
            "invalid GLB triangle indices"
        );
        indices_left -= level.len();
        let pose = base64_simd::STANDARD
            .decode_to_vec(&part.poses[0])
            .map_err(|_| anyhow::anyhow!("invalid GLB pose data"))?;
        ensure!(pose.len() == count * 12, "invalid GLB pose length");
        let mut remap = vec![[u16::MAX; 2]; count];
        let index = usize::from(part.double_sided != first.double_sided);
        if index == materials.len() {
            let mut variant = material.clone();
            variant["doubleSided"] = part.double_sided.into();
            materials.push(variant);
        }
        for chunk in level.chunks(PIECE) {
            // A mesh, two views and at least three accessors cost over 256
            // JSON bytes before the name. Check the exact size after packing.
            metadata_left = metadata_left
                .checked_sub(256 + part.name.len())
                .context("GLB metadata exceeds inspection limit")?;
            let vertex = |id: usize| match linked {
                Some((l, p)) => l.vertex(p, id),
                None => decode_vertex(&pose[12 * id..]),
            };
            let (mut vertices, indices) = piece(part, vertex, chunk, &mut remap, mapped);
            vertices_left = vertices_left
                .checked_sub(vertices.len())
                .context("GLB vertex count exceeds inspection limit")?;
            let space = if linked.is_some() { &local } else { &world };
            let primitive = out.primitive(&mut vertices, &indices, index, space, mapped)?;
            if let Some((l, p)) = linked {
                meshes[l.mesh(p)]["primitives"]
                    .as_array_mut()
                    .unwrap()
                    .push(primitive);
            } else {
                nodes.push(json!({"mesh":meshes.len(),"name":part.name}));
                meshes.push(json!({"primitives":[primitive]}));
            }
            if level.len() > PIECE {
                for &i in chunk {
                    remap[i as usize] = [u16::MAX; 2];
                }
            }
        }
    }
    let mut doc = json!({"asset":{"version":"2.0"},"scene":0,"scenes":[{"nodes":(0..nodes.len()).collect::<Vec<_>>()}],
        "buffers":[{"byteLength":out.bin.len()}],"materials":materials});
    if let Some(l) = layout {
        doc["asset"]["generator"] = super::structure::GENERATOR.into();
        doc["scenes"] = l.source.scenes.clone();
        doc["nodes"] = l.source.nodes.clone();
    } else {
        doc["nodes"] = nodes.into();
    }
    doc["meshes"] = meshes.into();
    doc["bufferViews"] = out.views.into();
    doc["accessors"] = out.accessors.into();
    if !out.images.is_empty() {
        doc["textures"] = (0..out.images.len()).map(|i| json!({"source":i})).collect();
        doc["images"] = out.images.into();
    }
    let json = serde_json::to_vec(&doc)?;
    ensure!(
        json.len() <= MAX_JSON && json.len() + out.bin.len() + 34 <= 256 << 20,
        "GLB exceeds inspection limits"
    );
    Ok(Glb {
        header: Header {
            magic: *b"glTF",
            version: 2,
            length: 0,
        },
        json: json.into(),
        bin: Some(out.bin.into()),
    }
    .to_vec()?)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::scene::{pack_rows, resources, search::tests::triangle};
    use std::io::Cursor;

    const FLAT: [u8; 10] = [10, 188, 255, 255, 128, 128, 255, 64, 191, 0];
    const UP: [[f32; 4]; 4] = [
        [1., 0., 0., 0.],
        [0., 0., 1., 0.],
        [0., -1., 0., 0.],
        [0., 0., 0., 1.],
    ];

    fn plate() -> Part {
        let mut p = triangle(0, false, 1);
        p.poses[0] = pack_rows(
            [
                [0., 0., 0., 0., 0., 1.],
                [1., 0., 0., 0., 0., 1.],
                [0., 1., 0., 0., 0., 1.],
                [-1., 0., 0., 0., 0., 1.],
            ]
            .iter(),
        );
        p.uv = vec![[0., 0.], [1., 0.], [0., 1.], [1., 0.]];
        p
    }

    #[test]
    fn restores_origin_axes_and_linear_factors() -> Result<()> {
        let origin = Vec3::new(4., -3., 7.);
        let scale = 0.5;
        let basis = Mat4::from_rotation_x((-72_f32).to_radians())
            * Mat4::from_rotation_z((-28_f32).to_radians());
        for basis in [
            basis,
            Mat4::from_diagonal(Vec4::new(-1., 1., -1., 1.)) * basis,
        ] {
            let inspect = basis * Mat4::from_rotation_x(std::f32::consts::FRAC_PI_2);
            let center = inspect.transform_point3(origin).to_array();
            let mut p = triangle(0, false, 1);
            let rows = [Vec3::ZERO, Vec3::X, Vec3::Y].map(|v| {
                let [x, y, z] = (inspect.transform_vector3(v) * scale).to_array();
                let [a, b, c] = inspect.transform_vector3(Vec3::Z).to_array();
                [x, y, z, a, b, c]
            });
            p.poses[0] = pack_rows(rows.iter());
            let basis = Some(basis.transpose().to_cols_array_2d());
            let build = || {
                encode(
                    std::slice::from_ref(&p),
                    center,
                    scale,
                    &FLAT.repeat(4),
                    2,
                    basis,
                    None,
                )
            };
            let bytes = build()?;
            assert_eq!(bytes, build()?);
            let glb = gltf::Gltf::from_slice(&bytes)?;
            let prim = glb.meshes().next().unwrap().primitives().next().unwrap();
            let read = prim.reader(|_| glb.blob.as_deref());
            let points: Vec<_> = read
                .read_positions()
                .unwrap()
                .map(Vec3::from_array)
                .collect();
            for (p, delta) in points.iter().zip([Vec3::ZERO, Vec3::X, Vec3::Y]) {
                assert!(p.distance(origin + delta) < 0.00015);
            }
            assert!(
                read.read_normals()
                    .unwrap()
                    .all(|n| Vec3::from_array(n).distance(Vec3::Z) < 0.0001)
            );
            assert!(read.read_indices().unwrap().into_u32().eq([0, 1, 2]));
            assert!(read.read_tex_coords(0).is_none() && read.read_tangents().is_none());
            assert_eq!(glb.images().len(), 0);
            let m = prim.material().pbr_metallic_roughness();
            let [r, g, b, a] = m.base_color_factor();
            assert!((r - 0.003035).abs() < 1e-6 && (g - 0.502886).abs() < 1e-6);
            assert_eq!(
                [b, a, m.metallic_factor(), m.roughness_factor()],
                [1., 1., 64. / 255., 191. / 255.]
            );
        }
        Ok(())
    }

    fn pixels(glb: &gltf::Gltf, texture: gltf::Texture<'_>) -> Vec<[u8; 3]> {
        let gltf::image::Source::View { view, mime_type } = texture.source().source() else {
            panic!("external texture")
        };
        assert_eq!(mime_type, "image/png");
        let bin = glb.blob.as_ref().unwrap();
        Image::decode(Cursor::new(&bin[view.offset()..][..view.length()]))
            .unwrap()
            .data
    }

    #[test]
    fn shares_atlas_and_splits_mirrored_frames() -> Result<()> {
        let mut p = plate();
        p.levels[0].extend([0, 2, 3]);
        let mut back = plate();
        back.double_sided = true;
        let mut atlas = FLAT.repeat(4);
        atlas[10..20].copy_from_slice(&[21, 22, 23, 255, 128, 204, 230, 17, 91, 0]);
        let bytes = encode(&[p, back], [0.; 3], 1., &atlas, 2, Some(UP), None)?;
        let glb = gltf::Gltf::from_slice(&bytes)?;
        assert_eq!(glb.images().len(), 3);
        assert!(glb.materials().map(|m| m.double_sided()).eq([false, true]));
        let prim = glb.meshes().next().unwrap().primitives().next().unwrap();
        let mat = prim.material();
        let pbr = mat.pbr_metallic_roughness();
        assert_eq!(
            pixels(&glb, pbr.base_color_texture().unwrap().texture())[1],
            [21, 22, 23]
        );
        assert_eq!(
            pixels(&glb, pbr.metallic_roughness_texture().unwrap().texture())[1],
            [255, 91, 17]
        );
        assert_eq!(
            pixels(&glb, mat.normal_texture().unwrap().texture())[1],
            [128, 204, 230]
        );
        let read = prim.reader(|_| glb.blob.as_deref());
        assert!(read.read_tex_coords(0).unwrap().into_f32().eq([
            [0., 0.],
            [1., 0.],
            [0., 1.],
            [0., 0.],
            [0., 1.],
            [1., 0.]
        ]));
        assert!(
            read.read_tangents().unwrap().eq([[1., 0., 0., -1.]; 3]
                .into_iter()
                .chain([[-1., 0., 0., 1.]; 3]))
        );
        Ok(())
    }

    #[test]
    fn splits_sharp_tangent_changes_with_matching_handedness() {
        let mut p = plate();
        p.levels[0].extend([0, 2, 3]);
        p.poses[0] = pack_rows(
            [
                [0., 0., 0., 0., 0., 1.],
                [1., 0., 0., 0., 0., 1.],
                [1., 1., 0., 0., 0., 1.],
                [0., 1., 0., 0., 0., 1.],
            ]
            .iter(),
        );
        p.uv = vec![[0.5, 0.], [1., 0.], [0.5, 1.], [0., 0.]];
        let pose = BASE64_STANDARD.decode(&p.poses[0]).unwrap();
        let (v, ids) = piece(
            &p,
            |i| decode_vertex(&pose[12 * i..]),
            &p.levels[0],
            &mut [[u16::MAX; 2]; 4],
            true,
        );
        assert_eq!(ids, [0, 1, 2, 3, 4, 5]);
        assert_eq!(v[0].tangent, Vec3::X.extend(-1.));
        assert_eq!(v[3].tangent, Vec3::NEG_Y.extend(-1.));
        p.levels[0].extend([0, 1, 2]);
        let (v, ids) = piece(
            &p,
            |i| decode_vertex(&pose[12 * i..]),
            &p.levels[0],
            &mut [[u16::MAX; 2]; 4],
            true,
        );
        assert_eq!(v.len(), 6);
        assert_eq!(&ids[6..], &[0, 1, 2]);
    }

    #[test]
    fn nonflat_constant_normal_and_collapsed_uvs() -> Result<()> {
        let mut p = plate();
        p.uv.fill([0.5; 2]);
        let mut pixel = FLAT;
        pixel[4..7].copy_from_slice(&[128, 204, 230]);
        let mut atlas = pixel.repeat(4);
        atlas[8] = 50;
        let bytes = encode(&[p], [0.; 3], 1., &atlas, 2, Some(UP), None)?;
        let glb = gltf::Gltf::from_slice(&bytes)?;
        let prim = glb.meshes().next().unwrap().primitives().next().unwrap();
        let mat = prim.material();
        let pbr = mat.pbr_metallic_roughness();
        assert_eq!(
            pixels(&glb, mat.normal_texture().unwrap().texture()),
            [[128, 204, 230]]
        );
        assert_eq!(pbr.metallic_factor(), 64. / 255.);
        assert_eq!(
            pixels(&glb, pbr.metallic_roughness_texture().unwrap().texture())[0],
            [255, 50, 255]
        );
        let read = prim.reader(|_| glb.blob.as_deref());
        for t in read.read_tangents().unwrap() {
            assert!(Vec3::from_slice(&t).is_normalized() && t[2] == 0. && t[3].abs() == 1.);
        }
        Ok(())
    }

    #[test]
    fn runtime_pieces_remap_only_referenced_rows() -> Result<()> {
        let mut p = plate();
        p.levels[0] = [0, 1, 2].repeat(16_000);
        p.levels[0].extend([0, 2, 3]);
        let parts = [p, plate()];
        let mut atlas = FLAT.repeat(4);
        atlas[0] = 100;
        let bytes = encode(&parts, [0.; 3], 1., &atlas, 2, Some(UP), None)?;
        let glb = gltf::Gltf::from_slice(&bytes)?;
        let counts: Vec<_> = glb
            .meshes()
            .flat_map(|m| m.primitives())
            .map(|p| {
                let indices = p.indices().unwrap();
                assert_eq!(indices.data_type(), gltf::accessor::DataType::U16);
                assert_eq!(p.get(&gltf::Semantic::Positions).unwrap().count(), 3);
                assert!(p.get(&gltf::Semantic::TexCoords(0)).is_some());
                assert!(p.get(&gltf::Semantic::Tangents).is_none());
                indices.count()
            })
            .collect();
        assert_eq!(counts, [48_000, 3, 3]);
        assert_eq!(
            counts.len(),
            parts
                .iter()
                .map(|p| resources::pieces(p.levels[0].len()))
                .sum::<usize>()
        );
        Ok(())
    }

    #[test]
    fn refuses_ambiguous_or_malformed_geometry() {
        let build = |p, basis| encode(&[p], [0.; 3], 1., &FLAT, 1, basis, None);
        assert!(build(plate(), None).is_err());
        assert!(encode(&[plate()], [8192., 0., 0.], 4096., &FLAT, 1, Some(UP), None).is_err());
        assert!(build(plate(), Some([[0.; 4]; 4])).is_err());
        let mut p = plate();
        p.poses[0].pop();
        assert!(build(p, Some(UP)).is_err());
        let mut p = plate();
        p.levels[0][2] = 4;
        assert!(build(p, Some(UP)).is_err());
        let mut p = plate();
        p.keys.push(1);
        assert!(build(p, Some(UP)).is_err());
        assert!(encode(&[plate()], [0.; 3], 1., &FLAT, usize::MAX, Some(UP), None).is_err());
    }
}
