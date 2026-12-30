//! Read exactly the supplied container. No atlas, fit cache, generated UVs or pose normalization.
use super::super::{Material, Pixels, Sample, decode_table, tint};
use crate::{
    automation::glb,
    scene::{angles::Target, structure::Graph},
};
use anyhow::{Context, Result, ensure};
use glam::{Vec2, Vec3};
use gltf::Semantic;
use serde_json::{Value, json};
use std::{path::Path, sync::atomic::AtomicUsize};

struct Draw {
    points: Vec<Vec3>,
    indices: Vec<u32>,
    colors: Vec<Vec3>,
    uv: Vec<[f32; 2]>,
    material: Material,
}

pub(super) struct Model {
    draws: Vec<Draw>,
    images: Vec<Option<Pixels>>,
    pub lo: Vec3,
    pub hi: Vec3,
    pub info: Value,
}

impl Model {
    pub fn load(path: &Path) -> Result<Self> {
        ensure!(
            path.extension()
                .is_some_and(|s| s.eq_ignore_ascii_case("glb"))
                && path.is_file(),
            "expected a regular .glb file"
        );
        let bytes = crate::automation::read(path, 256 << 20)?;
        let mut model = std::panic::catch_unwind(|| Self::decode(&bytes))
            .map_err(|_| anyhow::anyhow!("invalid GLB structure or texture"))??;
        model.info["path"] = json!(path);
        model.info["sha256"] = crate::hash(&bytes).into();
        model.info["bytes"] = bytes.len().into();
        Ok(model)
    }

    fn decode(bytes: &[u8]) -> Result<Self> {
        ensure!(
            bytes.len() >= 28 && bytes[8..12] == (bytes.len() as u32).to_le_bytes(),
            "invalid GLB length or suffix"
        );
        let container = gltf::binary::Glb::from_slice(bytes)?;
        let bin = container.bin.as_deref().context("missing BIN chunk")?;
        ensure!(
            container.json.len().is_multiple_of(4)
                && bin.len().is_multiple_of(4)
                && container.json.len() + bin.len() + 28 == bytes.len(),
            "unexpected suffix or GLB chunk"
        );
        ensure!(container.json.len() <= 8 << 20, "JSON chunk exceeds 8 MiB");
        let doc = glb::document(&container.json)?;
        glb::validate(&doc, bin.len())?;
        ensure!(
            doc.as_json().asset.version == "2.0"
                && doc.skins().len() == 0
                && doc.animations().len() == 0,
            "expected a static GLB 2.0"
        );
        for ext in doc.extensions_used().chain(doc.extensions_required()) {
            ensure!(
                ext == "KHR_texture_transform",
                "unsupported extension {ext}"
            );
        }
        // Charge every instance before materializing any expanded accessor.
        let graph = Graph::read(&doc).context("unsupported static scene for comparison")?;
        let mut draws = vec![];
        let mut budget = tint::Budget::default();
        let mut lo = Vec3::splat(f32::INFINITY);
        let mut hi = -lo;
        let mut triangles = 0;
        ensure!(doc.images().len() <= 2048, "too many images");
        let mut used = vec![false; doc.images().len()];
        let mut bindings = [0usize; 4];
        for mesh in doc.meshes() {
            for world in &graph.placements[mesh.index()] {
                for p in mesh.primitives() {
                    ensure!(
                        p.mode() == gltf::mesh::Mode::Triangles
                            && p.morph_targets().len() == 0
                            && !p.attributes().any(|(s, _)| matches!(
                                s,
                                Semantic::Joints(_) | Semantic::Weights(_)
                            )),
                        "expected static triangle primitives"
                    );
                    let pos = p.get(&Semantic::Positions).context("missing POSITION")?;
                    ensure!(
                        pos.dimensions() == gltf::accessor::Dimensions::Vec3
                            && pos.data_type() == gltf::accessor::DataType::F32
                            && !pos.normalized(),
                        "invalid POSITION accessor"
                    );
                    ensure!(
                        p.indices().is_none_or(|a| glb::valid_indices(&a)),
                        "invalid index accessor"
                    );
                    let reader = p.reader(|_| Some(bin));
                    let points: Vec<_> = reader
                        .read_positions()
                        .context("missing POSITION")?
                        .map(|v| world.transform_point3(v.into()))
                        .collect();
                    ensure!(
                        points.len() == pos.count() && points.iter().all(|v| v.is_finite()),
                        "invalid world positions"
                    );
                    let mut indices: Vec<_> = match reader.read_indices() {
                        Some(i) => i.into_u32().collect(),
                        None => (0..points.len() as u32).collect(),
                    };
                    ensure!(
                        !indices.is_empty() && indices.len().is_multiple_of(3),
                        "incomplete triangles"
                    );
                    let mut referenced = vec![u32::MAX; points.len()];
                    for &i in &indices {
                        let v = *points.get(i as usize).context("invalid triangle index")?;
                        referenced[i as usize] = 0;
                        lo = lo.min(v);
                        hi = hi.max(v);
                    }
                    if world.determinant() < 0. {
                        for tri in indices.chunks_exact_mut(3) {
                            tri.swap(0, 2);
                        }
                    }
                    triangles += indices.len() / 3;
                    let (factor, colors) = budget.read_indexed(&p, bin, &referenced)?;
                    let mat = p.material();
                    ensure!(
                        mat.alpha_mode() == gltf::material::AlphaMode::Opaque
                            && mat.emissive_factor() == [0.; 3]
                            && mat.emissive_texture().is_none()
                            && mat.extensions().is_none_or(|e| e.is_empty()),
                        "comparison requires opaque non-emissive core materials"
                    );
                    let material = Material::new(mat, &doc, factor)?;
                    let mut uv = vec![];
                    for (slot, map) in [material.color, material.normal, material.mr, material.ao]
                        .into_iter()
                        .enumerate()
                    {
                        let Some(map) = map else { continue };
                        bindings[slot] += 1;
                        used[map.index] = true;
                        let a = p
                            .get(&Semantic::TexCoords(map.set))
                            .context("missing texture coordinates")?;
                        ensure!(
                            glb::valid_uv(&a) && a.count() == points.len(),
                            "invalid texture coordinates"
                        );
                        let coords = reader
                            .read_tex_coords(map.set)
                            .context("missing UVs")?
                            .into_f32();
                        for v in coords {
                            let point = Vec2::from_array(v);
                            let mapped = map.transform.map_or(point, |t| t.transform_point2(point));
                            ensure!(
                                point.abs().max_element() <= 1e6
                                    && point.is_finite()
                                    && mapped.is_finite()
                                    && mapped.abs().max_element() <= 1e6,
                                "invalid or extreme texture coordinates"
                            );
                            if slot == 0 {
                                uv.push(v);
                            }
                        }
                    }
                    if material.color.is_none() {
                        uv.resize(points.len(), [0.; 2]);
                    }
                    ensure!(uv.len() == points.len(), "invalid base texture coordinates");
                    draws.push(Draw {
                        points,
                        indices,
                        uv,
                        colors,
                        material,
                    });
                }
            }
        }
        ensure!(
            (hi - lo).length().is_normal(),
            "empty, degenerate or extreme scene bounds"
        );
        let mut encoded = 0usize;
        let mut images = Vec::new();
        let budget = AtomicUsize::new(0);
        let mut varying = vec![];
        for image in doc.images() {
            let i = image.index();
            if !used[i] {
                images.push(None);
                varying.push(false);
                continue;
            }
            let gltf::image::Source::View { view, mime_type } = image.source() else {
                anyhow::bail!(
                    "texture {i} must be embedded. External or missing images are unsupported"
                )
            };
            encoded += view.length();
            ensure!(encoded <= 256 << 20, "texture decode work limit exceeded");
            let raw = &bin[view.offset()..view.offset() + view.length()];
            // A decoder may return the first complete frame of a truncated file.
            ensure!(
                view.stride().is_none()
                    && match mime_type {
                        "image/png" => raw.ends_with(b"\0\0\0\0IEND\xaeB\x60\x82"),
                        "image/jpeg" => raw.ends_with(&[0xff, 0xd9]),
                        _ => false,
                    },
                "broken or unsupported texture {i} ({mime_type})"
            );
            let pixels = Pixels::read(image, bin, Path::new(""), &budget, &mut None, false, 1)
                .with_context(|| format!("broken or unsupported texture {i}"))?;
            varying.push(pixels.data.chunks_exact(3).any(|p| p != &pixels.data[..3]));
            images.push(Some(pixels));
        }
        let varying_base = draws
            .iter()
            .any(|d| d.material.color.is_some_and(|m| varying[m.index]));
        let info = json!({"triangles":triangles,"bounds":[lo.to_array(),hi.to_array()],
            "textures":{"base_color":bindings[0],"normal":bindings[1],"metallic_roughness":bindings[2],"occlusion":bindings[3],"varying_base":varying_base,
            "decoded_rgb_bytes":budget.into_inner()}});
        Ok(Self {
            draws,
            images,
            lo,
            hi,
            info,
        })
    }

    pub fn render(&self, direction: [i32; 3], center: Vec3, diagonal: f32) -> Result<Target> {
        let mut target = Target::review(direction);
        let lut = decode_table();
        for draw in &self.draws {
            let m = &draw.material;
            target.cull = !m.sides;
            let color = m.color.map(|map| Sample::new(map, &self.images, &[]));
            target.draw(
                &draw.indices,
                &draw.uv,
                |i| (draw.points[i] - center) / diagonal,
                |uv, [i, j, k], bary| {
                    let tint = if draw.colors.is_empty() {
                        Vec3::ONE
                    } else {
                        draw.colors[i] * bary.x + draw.colors[j] * bary.y + draw.colors[k] * bary.z
                    };
                    m.base * tint * color.map_or(Vec3::ONE, |c| c.rgb(uv, Some(lut), None))
                },
            )?;
        }
        Ok(target)
    }
}
