//! Transfer high-poly shading onto a simplified surface through a shared UV
//! chart. Uncovered and multiply-covered texels keep the original map.
use super::{Part, Stage, raster::TangentFrame};
use anyhow::Result;
use base64::prelude::*;
use glam::{Quat, Vec2, Vec3};
use serde_json::json;

const EMPTY: u32 = u32::MAX;
const OVERLAP: u32 = EMPTY - 1;

fn weights([a, b, c]: [Vec2; 3], p: Vec2) -> Vec3 {
    let ab = b - a;
    let ac = c - a;
    let inv = ab.perp_dot(ac).recip();
    let v = (p - a).perp_dot(ac) * inv;
    let w = ab.perp_dot(p - a) * inv;
    Vec3::new(1. - v - w, v, w)
}

struct Mesh<'a> {
    uv: &'a [[f32; 2]],
    indices: &'a [u32],
}

impl Mesh<'_> {
    fn face(&self, face: u32) -> [usize; 3] {
        let i = face as usize * 3;
        [
            self.indices[i] as usize,
            self.indices[i + 1] as usize,
            self.indices[i + 2] as usize,
        ]
    }
    fn tex(&self, face: u32) -> [Vec2; 3] {
        self.face(face).map(|i| Vec2::from_array(self.uv[i]))
    }
    // A work allowance in bounding-box samples prevents pathological shared
    // or badly stretched unwraps from turning into O(triangles * pixels).
    fn coverage(&self, w: usize, h: usize, work: &mut usize) -> Option<Vec<u32>> {
        let mut hits = vec![EMPTY; w * h];
        let size = Vec2::new(w as f32, h as f32);
        for id in 0..(self.indices.len() / 3) as u32 {
            let uv = self.tex(id).map(|v| v * size);
            let [a, b, c] = uv;
            if (b - a).perp_dot(c - a).abs() < 1e-8 {
                continue;
            }
            let [x0, y0] = a
                .min(b)
                .min(c)
                .clamp(Vec2::ZERO, size)
                .as_usizevec2()
                .to_array();
            let [x1, y1] = a
                .max(b)
                .max(c)
                .ceil()
                .clamp(Vec2::ZERO, size)
                .as_usizevec2()
                .to_array();
            *work = work.checked_sub((x1 - x0) * (y1 - y0))?;
            for y in y0..y1 {
                for x in x0..x1 {
                    let p = Vec2::new(x as f32 + 0.5, y as f32 + 0.5);
                    if weights(uv, p).min_element() >= -1e-6 {
                        let hit = &mut hits[y * w + x];
                        *hit = if *hit == EMPTY { id } else { OVERLAP };
                    }
                }
            }
        }
        Some(hits)
    }
}

fn interpolate(v: [Vec3; 3], weights: Vec3) -> Vec3 {
    v[0] * weights.x + v[1] * weights.y + v[2] * weights.z
}

// Reorient the existing tangent-space detail instead of replacing its
// high-frequency bumps. The normal map uses +Y up, the atlas +V down.
fn transfer(
    normal: Vec3,
    source: Vec3,
    positions: [Vec3; 3],
    tex: [Vec2; 3],
    pixel: &[u8],
) -> Option<[u8; 3]> {
    let n = normal.try_normalize()?;
    let high = source.try_normalize()?;
    if !(0.5..0.99999).contains(&n.dot(high)) {
        return None;
    }
    let (t, b) = TangentFrame::new(positions, tex).axes(n)?;
    let bump = Vec3::new(pixel[0] as f32, pixel[1] as f32, pixel[2] as f32) / 127.5 - Vec3::ONE;
    let local = Vec3::new(t.dot(high), b.dot(high), n.dot(high));
    let rotated = Quat::from_rotation_arc(Vec3::Z, local) * bump;
    if rotated.z <= 0. {
        return None;
    }
    Some(
        rotated
            .try_normalize()?
            .to_array()
            .map(|x| ((1. + x) * 127.5).round() as u8),
    )
}

pub(super) fn apply(
    stage: &mut Stage,
    parts: &[Part],
    samples: &[Vec<[f32; 6]>],
    atlas: &mut [u8],
) -> Result<bool> {
    let size = stage.size;
    // At most two 256x256 face-id buffers. A previously constant normal map
    // can expand. The ordinary texture and packet gates run after this step.
    if !(32..=256).contains(&size) || parts.len() > 128 || stage.objects.len() > 128 {
        return Ok(false);
    }
    let mut work = 2_000_000;
    let mut baked = false;
    for part in parts {
        let id = part.material;
        let tile = &stage.tiles[id];
        let [x, y, w] = tile.rect;
        let h = tile.fit_height.unwrap_or(w);
        if w < 24
            || h < 24
            // Component proxies carry unrelated UVs and are double-sided.
            || (tile.constant && part.double_sided)
            || tile.panel.is_some()
            || tile.relief.is_some()
            || tile.strips.is_some()
            || part.levels[0].len() > 6000 * 3
            || stage.tiles.iter().filter(|t| t.rect == tile.rect).count() != 1
            || parts.iter().filter(|p| p.material == id).count() != 1
        {
            continue;
        }
        let mut users = stage.objects.iter().filter(|o| o.groups[0].material == id);
        let Some(obj) = users.next() else { continue };
        if users.next().is_some() || obj.groups[0].indices.len() <= part.levels[0].len() {
            continue;
        }
        let high = Mesh {
            uv: &obj.uv,
            indices: &obj.groups[0].indices,
        };
        let low = Mesh {
            uv: &part.uv,
            indices: &part.levels[0],
        };
        let Some(orig) = high.coverage(w, h, &mut work) else {
            break;
        };
        let Some(dest) = low.coverage(w, h, &mut work) else {
            break;
        };
        let verts = &samples[obj.samples[0][0]];
        let center = Vec3::from_array(stage.center);
        let packed = BASE64_STANDARD.decode(&part.poses[0])?;
        let unpack = |i: usize| super::raster::decode_vertex(&packed[i * 12..]);
        let mut count = 0;
        for (index, (&s, &d)) in orig.iter().zip(&dest).enumerate() {
            if s >= OVERLAP || d >= OVERLAP {
                continue;
            }
            let row = index / w;
            let col = index % w;
            let pixel = &mut atlas[((row + y) * size + col + x) * 10..][..10];
            if pixel[3] != 255 {
                continue;
            }
            let p = Vec2::new((col as f32 + 0.5) / w as f32, (row as f32 + 0.5) / h as f32);
            let a = weights(high.tex(s), p);
            let tex = low.tex(d);
            let b = weights(tex, p);
            let source = high.face(s).map(|i| verts[i]);
            let target = low.face(d).map(unpack);
            let positions = target.map(|v| v.0);
            let src = (interpolate(source.map(|v| Vec3::from_slice(&v)), a) - center) * stage.scale;
            // Collapsed UV seams can connect distant pieces of an assembly.
            if src.distance_squared(interpolate(positions, b)) > 0.025f32.powi(2) {
                continue;
            }
            let source_n = interpolate(source.map(|v| Vec3::from_slice(&v[3..])), a);
            let dest_n = interpolate(target.map(|v| v.1), b);
            if let Some(rgb) = transfer(dest_n, source_n, positions, tex, &pixel[4..7])
                && pixel[4..7] != rgb
            {
                pixel[4..7].copy_from_slice(&rgb);
                count += 1;
            }
        }
        if count > 0 {
            stage
                .issues
                .push(json!({"code":"baked_detail_normals","material":id,"texels":count}));
            baked = true;
        }
    }
    Ok(baked)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn projected_detail_respects_mirrors_and_existing_bumps() {
        let pos = [Vec3::ZERO, Vec3::X, Vec3::Y];
        let uv = [Vec2::ZERO, Vec2::X, Vec2::Y];
        let mirrored = [Vec2::ZERO, Vec2::NEG_X, Vec2::Y];
        let flat = [128, 128, 255];
        let detail = Vec3::new(0.5, 0.5, 1.);
        let a = transfer(Vec3::Z, detail, pos, uv, &flat).unwrap();
        let b = transfer(Vec3::Z, detail, pos, mirrored, &flat).unwrap();
        assert!(a[0] > 170 && a[1] < 85 && b[0] < 85 && b[1] < 85);
        assert!(transfer(Vec3::Z, detail, pos, uv, &[170, 128, 249]).unwrap()[0] > a[0]);
        for n in [Vec3::Z, Vec3::ZERO, Vec3::NEG_Z, Vec3::X] {
            assert!(transfer(Vec3::Z, n, pos, uv, &flat).is_none());
        }
    }

    #[test]
    fn baked_detail_round_trips_through_the_shader() {
        let pos = [Vec3::ZERO, Vec3::X, Vec3::Y];
        let n = Vec3::new(0.2, 0., 1.).normalize();
        let detail = Vec3::new(0.3, 0.6, 1.).normalize();
        for u in [Vec2::X, Vec2::NEG_X] {
            let uv = [Vec2::ZERO, u, Vec2::new(0.5, 1.)];
            let rgb = transfer(n, detail, pos, uv, &[128, 128, 255]).unwrap();
            let reconstructed = TangentFrame::new(pos, uv).mapped_normal(n, &rgb);
            assert!(reconstructed.distance(detail) < 0.015);
        }
    }

    #[test]
    fn overlapping_or_excessive_uv_coverage_is_never_transferred() {
        let uv = [[0., 0.], [1., 0.], [0., 1.]];
        let m = Mesh {
            uv: &uv,
            indices: &[0, 1, 2, 2, 1, 0],
        };
        assert!(m.coverage(16, 16, &mut 511).is_none());
        let hits = m.coverage(16, 16, &mut 512).unwrap();
        assert!(hits.iter().all(|&h| h >= OVERLAP));
        assert_eq!(hits[0], OVERLAP);
        assert_eq!(hits[255], EMPTY);
    }

    #[test]
    fn a_reduced_fan_bakes_only_into_unique_opaque_texels() {
        let uv = vec![[0., 0.], [1., 0.], [1., 1.], [0., 1.], [0.5, 0.5]];
        let mut stage: Stage = serde_json::from_value(json!({
            "size":64,"tiles":[{"name":"plate","rect":[2,2,60],"double_sided":false}],
            "objects":[{"name":"plate","samples":[[0,0]],"uv":uv,
                        "groups":[{"indices":[0,1,4,1,2,4,2,3,4,3,0,4], "material":0}]}],
            "issues":[],"center":[0,0,0],"scale":1,"times":[1],"fps":24,"bones":{},"particles":[[]],"clips":[]
        })).unwrap();
        let mut vertex: Vec<_> = uv.iter().map(|&[x, y]| [x, y, 0., 0., 0., 1.]).collect();
        let low = Part {
            mesh_collider: false,
            self_distance: None,
            skin: None,
            cloth: None,
            name: "plate".into(),
            double_sided: false,
            material: 0,
            ranges: vec![],
            uv: uv[..4].to_vec(),
            levels: vec![vec![0, 1, 2, 2, 3, 0]],
            poses: vec![super::super::pack(&vertex, &[0, 1, 2, 3])],
            keys: vec![1],
        };
        vertex[4] = [0.5, 0.5, 0.01, 0.6, 0., 0.8];
        let samples = [vertex];
        let mut src = [23, 45, 67, 255, 128, 128, 255, 66, 99, 120].repeat(64 * 64);
        stage.tiles[0].constant = true;
        let hole = (28 * 64 + 25) * 10;
        src[hole + 3] = 0;
        let mut dest = src.clone();
        assert!(!apply(&mut stage, &[low.clone(), low.clone()], &samples, &mut dest).unwrap());
        assert_eq!(src, dest);
        assert!(apply(&mut stage, &[low], &samples, &mut dest).unwrap());
        assert!(dest[(30 * 64 + 36) * 10 + 4] > 180);
        // The fan also has an overlapping diagonal absent from the reduced mesh.
        let shared_edge = (30 * 64 + 30) * 10;
        let source_edge = (30 * 64 + 33) * 10;
        for i in [hole, shared_edge, source_edge] {
            assert_eq!(src[i + 4..i + 7], dest[i + 4..i + 7]);
        }
        for (i, (a, b)) in src.iter().zip(dest).enumerate() {
            if !(4..=6).contains(&(i % 10)) {
                assert_eq!(*a, b)
            }
        }
    }
}
