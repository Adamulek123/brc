//! Filter thin geometry by surface area, so unused space between narrow UV
//! islands doesn't darken the reduced atlas. Reuse repeating sheet patterns
//! in the same static atlas before packing UVs.
use super::*;
mod sheet;
use crate::scene::{Part, Stage};
use base64::prelude::*;

pub(in crate::scene) struct Filter {
    materials: std::sync::Arc<[Material]>,
    images: std::sync::Arc<[Option<Pixels>]>,
}
impl Filter {
    pub(in crate::scene) fn new(scene: &Scene) -> Self {
        Self {
            materials: scene.materials.clone(),
            images: scene.images.clone(),
        }
    }

    pub(in crate::scene) fn apply(
        &self,
        stage: &mut Stage,
        parts: &mut [Part],
        atlas: &mut [u8],
        budget: usize,
    ) -> bool {
        if stage.size != 256 || parts.len() > 16 {
            return false;
        }
        self.filter_color(stage, parts, atlas);
        (2..=16).contains(&self.materials.len()) && sheet::apply(self, stage, parts, atlas, budget)
    }

    fn filter_color(&self, stage: &mut Stage, parts: &[Part], atlas: &mut [u8]) {
        for p in parts {
            let id = p.material;
            if !stage
                .issues
                .iter()
                .any(|issue| issue["code"] == "crossbar_geometry" && issue["material"] == id)
            {
                continue;
            }
            let m = &self.materials[id];
            let Some(map) = m.color else { continue };
            let tile = &stage.tiles[id];
            let [x, y, w] = tile.rect;
            let h = tile.height();
            if !tile.fits(stage.size)
                || w < 32
                || h < 32
                || tile.panel.is_some()
                || tile.strips.is_some()
                || tile.relief.is_some()
                || stage
                    .tiles
                    .iter()
                    .enumerate()
                    .any(|(i, t)| i != id && t.rect == tile.rect)
                || parts.iter().filter(|q| q.material == id).count() != 1
                || p.poses.len() != 1
                || p.levels.len() != 1
                || p.levels[0].len() > 18000
                || !p.ranges.is_empty()
                || m.tint.is_some()
                || m.alpha != 255
                || m.emission != Vec3::ZERO
                || m.ao.is_some()
                || m.layers.composite()
                || m.layers.alpha_maps(m.color).next().is_some()
                || m.layers.textures().next().is_some()
                || m.layers.sheen != Vec3::ZERO
                || m.layers.transmission != 0.
                || m.layers.coat != 0.
                || m.min.min_element() < 0.
                || m.max.max_element() > 1.
                || map.transform.is_some()
            {
                continue;
            }
            let Ok(bytes) = BASE64_STANDARD.decode(&p.poses[0]) else {
                continue;
            };
            if bytes.len() != p.uv.len() * 12 {
                continue;
            }
            let point = |i: u32| crate::scene::decode_vertex(&bytes[12 * i as usize..]).0;
            let geometry = |tri: &[u32]| {
                let [a, b, c] = [tri[0], tri[1], tri[2]].map(point);
                let area = (a - b).cross(c - b).length();
                let span = a
                    .distance_squared(b)
                    .max(a.distance_squared(c))
                    .max(b.distance_squared(c));
                (area, span)
            };
            let triangles = p.levels[0].chunks_exact(3);
            if triangles
                .clone()
                .filter(|t| {
                    let (area, span) = geometry(t);
                    span > 0.5 && area * 30. < span
                })
                .take(48)
                .count()
                < 48
            {
                continue;
            }
            let dim = Vec2::new(w as f32, h as f32);
            let mut weights = vec![glam::Vec4::ZERO; w * h];
            let image = Sample::new(map, &self.images, &[]);
            let lut = decode_table();
            for tri in triangles {
                let (area, _) = geometry(tri);
                let [a, b, c] =
                    [tri[0], tri[1], tri[2]].map(|i| Vec2::from_array(p.uv[i as usize]));
                // Deterministic rank-one lattice reflected into the triangle.
                for i in 0..96 {
                    let mut u = (i as f32 + 0.5) / 96.;
                    let mut v = ((i * 37 % 96) as f32 + 0.5) / 96.;
                    if u + v > 1. {
                        u = 1. - u;
                        v = 1. - v;
                    }
                    let uv = a + u * (b - a) + v * (c - a);
                    let rgb = m.base * image.rgb(uv, Some(lut), None);
                    let at = (uv * dim - Vec2::splat(0.5)).clamp(Vec2::ZERO, dim - Vec2::ONE);
                    let lo = at.floor();
                    let f = at - lo;
                    for (dy, wy) in [1. - f.y, f.y].into_iter().enumerate() {
                        for (dx, wx) in [1. - f.x, f.x].into_iter().enumerate() {
                            let j = (lo.y as usize + dy).min(h - 1) * w
                                + (lo.x as usize + dx).min(w - 1);
                            weights[j] += rgb.extend(1.) * (area * wx * wy);
                        }
                    }
                }
            }
            for (i, total) in weights.iter().enumerate() {
                if total.w > 1e-8 {
                    let start = ((y + i / w) * stage.size + x + i % w) * 10;
                    let rgb = (total.truncate() / total.w)
                        .to_array()
                        .map(|c| byte(srgb(c.clamp(0., 1.))));
                    atlas[start..start + 3].copy_from_slice(&rgb);
                }
            }
            stage
                .issues
                .push(json!({"code":"surface_filtered_color","material":id}));
        }
    }
}
