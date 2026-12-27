//! Reuse a high-resolution swatch across an opaque repeating quad.
//! Only split isolated planar quads with repeated, opaque pigment. A small
//! separate tile retains the source mapping for all other UV islands.
use super::*;
// Find a subpixel repeat measured over several cycles, so seam drift
// cannot accumulate over the full sheet.
fn pitch(tex: &Pixels, center: Vec2, axis: Vec2, limit: usize) -> Option<f32> {
    let dim = Vec2::new(tex.width as f32, tex.height as f32);
    let err = |d: f32| {
        let mut total = 0.;
        for i in 0..512 {
            let p = center + Vec2::new((i * 73 % 137) as f32 - 68., (i * 59 % 139) as f32 - 69.);
            let val = |p: Vec2| tex.sample::<false>(p / dim, false, None, None);
            total += (val(p) - val(p + axis * d)).abs().max_element();
        }
        total / 512.
    };
    if err(5.) < 0.25 {
        return None;
    }
    let mut best = None;
    for n in (48..=limit).rev() {
        if err(n as f32) > 0.11 {
            continue;
        }
        let period = (-8..=8)
            .map(|k| n as f32 + k as f32 / 16.)
            .min_by(|a, b| err(*a).total_cmp(&err(*b)))?;
        if err(period) < 0.047 && err(2. * period) < 0.055 {
            best = Some(period);
            break;
        }
    }
    best
}

fn repeat(tex: &Pixels, lo: Vec2, span: Vec2, w: usize, h: usize) -> Option<Vec2> {
    let dim = Vec2::new(tex.width as f32, tex.height as f32);
    let center = lo + span * 0.5;
    let a = pitch(tex, center, Vec2::X, (w - 1).min(96))?;
    let b = pitch(tex, center, Vec2::Y, (h - 32).min(96))?;
    let period = Vec2::new(a, b);
    // Reject local motifs that fail to repeat across the full sheet.
    let error = (0..512)
        .map(|k| {
            let p = lo + span * Vec2::new((k * 137 % 521) as f32, (k * 337 % 523) as f32) / 523.;
            let q = p + ((center - p) / period).round() * period;
            let sample = |v: Vec2| tex.sample::<false>(v / dim, false, None, None);
            (sample(p) - sample(q)).abs().max_element()
        })
        .sum::<f32>()
        / 512.;
    (error <= 0.08).then_some(period)
}

fn eligible(m: &Material, images: &[Option<Pixels>]) -> bool {
    m.color.is_some_and(|c| {
        m.layers.alpha_maps(m.color).any(|a| a == c)
            && images[c.index]
                .as_ref()
                .is_some_and(|p| p.alpha.is_empty() && p.width >= 512 && p.height >= 512)
    }) && m.base == Vec3::ONE
        && m.alpha == 255
        && m.tint.is_none()
        && m.layers.transmission == 0.
        && m.layers.coat == 0.
        && m.layers.sheen == Vec3::ZERO
        && m.layers.textures().next().is_none()
        && !m.layers.composite()
        && m.emission == Vec3::ZERO
        && m.ao.is_none()
        && !m.textures().any(|t| t.transform.is_some())
        && m.min.min_element() >= 0.
        && m.max.max_element() <= 1.
}

// Check the source topology before spending work on texture probes.
fn quad(
    ids: &[usize],
    faces: &[u32],
    point: impl Fn(usize) -> Vec2,
    lo: Vec2,
    span: Vec2,
) -> Option<([usize; 4], bool)> {
    let island = |f: &[u32]| ids.contains(&(f[0] as usize));
    let mut corners = [usize::MAX; 4];
    for &i in ids {
        let q = (point(i) - lo) / span;
        if (q - q.round()).abs().max_element() < 0.0001 {
            corners[q.x.round() as usize + 2 * q.y.round() as usize] = i;
        }
    }
    if corners.contains(&usize::MAX) {
        return None;
    }
    // Require a true quad split across one diagonal, with consistent
    // winding. Two triangles sharing an outer edge can overlap.
    let mut pair = faces.chunks_exact(3).filter(|f| island(f));
    let (left, right) = (pair.next()?, pair.next()?);
    if pair.next().is_some() {
        return None;
    }
    let signed_area = |face: &[u32]| {
        let [a, b, c] = [0, 1, 2].map(|i| point(face[i] as usize));
        (b - a).perp_dot(c - a)
    };
    let diagonal = |i: usize, j: usize| {
        [left, right]
            .iter()
            .all(|face| face.contains(&(corners[i] as u32)) && face.contains(&(corners[j] as u32)))
    };
    if signed_area(left) * signed_area(right) <= 0. || !(diagonal(0, 3) || diagonal(1, 2)) {
        return None;
    }
    Some((corners, signed_area(left) < 0.))
}

pub(super) fn apply(
    plan: &Filter,
    stage: &mut Stage,
    parts: &mut [Part],
    atlas: &mut [u8],
    budget: usize,
) -> bool {
    let used = parts.iter().map(|p| p.levels[0].len() / 3).sum::<usize>();
    let mut spare = budget.saturating_sub(used);
    let mut count = 0;
    let mut probes = 0;
    for index in 0..parts.len() {
        if parts
            .iter()
            .filter(|q| q.material == parts[index].material)
            .count()
            != 1
        {
            continue;
        }
        let p = &mut parts[index];
        let id = p.material;
        let m = &plan.materials[id];
        let tile = &stage.tiles[id];
        if !eligible(m, &plan.images)
            || tile.relief.is_some()
            || tile.panel.is_some()
            || tile.strips.is_some()
            || p.uv.len() > 256
            || p.levels.len() != 1
            || p.poses.len() != 1
            || p.levels[0].len() > 1024
            || !p.ranges.is_empty()
        {
            continue;
        }
        let tex = plan.images[m.color.unwrap().index].as_ref().unwrap();
        let dim = Vec2::new(tex.width as f32, tex.height as f32);
        let [x, y, w] = tile.rect;
        let h = tile.height();
        if !tile.fits(256)
            || x < 2
            || y < 2
            || x + w + 2 > 256
            || y + h + 2 > 256
            || w < 64
            || h < 96
            || stage
                .tiles
                .iter()
                .enumerate()
                .any(|(i, t)| i != id && t.rect == tile.rect)
        {
            continue;
        }
        let groups = super::super::strips::islands(&p.levels[0], p.uv.len());
        for ids in groups.filter(|i| i.len() == 4) {
            let point = |i: usize| Vec2::from_array(p.uv[i]) * dim;
            let lo = ids.iter().map(|&i| point(i)).fold(dim, Vec2::min);
            let hi = ids.iter().map(|&i| point(i)).fold(Vec2::ZERO, Vec2::max);
            let span = hi - lo;
            if span.min_element() < 400. || span.max_element() > 800. {
                continue;
            }
            let Some((corners, reverse)) = quad(&ids, &p.levels[0], point, lo, span) else {
                continue;
            };
            if probes >= 8 {
                break;
            }
            probes += 1;
            let Some(period) = repeat(tex, lo, span, w, h) else {
                continue;
            };
            let num = (span / period).ceil().as_usizevec2();
            let extra = (num.x * num.y - 1) * 2;
            if num.x * num.y > 80 || extra > spare {
                continue;
            }
            let faces = &mut p.levels[0];
            let island = |f: &[u32]| ids.contains(&(f[0] as usize));
            let Ok(mut bytes) = BASE64_STANDARD.decode(&p.poses[0]) else {
                continue;
            };
            if bytes.len() != 12 * p.uv.len() {
                continue;
            }
            let v = corners.map(|i| {
                std::array::from_fn::<_, 6, _>(|k| {
                    let j = 12 * i + 2 * k;
                    i16::from_le_bytes([bytes[j], bytes[j + 1]]) as f32
                })
            });
            if (0..6).any(|k| (v[0][k] + v[3][k] - v[1][k] - v[2][k]).abs() > 3.) {
                continue;
            }
            let size = period.round();
            let top = h - size.y as usize - 4;
            let orig = m.paint(
                &plan.images,
                [w + 4, top + 4],
                &[],
                super::super::ADAPTIVE,
                true,
                (None, None),
            );
            for (row, data) in orig.chunks_exact(w + 4).enumerate() {
                let start = ((y - 2 + row) * 256 + x - 2) * 10;
                atlas[start..start + data.len() * 10].copy_from_slice(data.as_flattened());
            }
            let start = lo + period * (num.as_vec2() * 0.5).floor();
            let image = |map: Option<Map>| map.map(|t| Sample::new(t, &plan.images, &[]));
            let mr = image(m.mr);
            let normal = image(m.normal);
            // The grille may alternate between black and white within one
            // texel. Average its footprint in linear light to preserve energy.
            let color = image(m.color).unwrap();
            let lut = super::super::decode_table();
            let step = period / size / dim;
            for j in 0..size.y as usize + 4 {
                for i in 0..size.x as usize + 4 {
                    let q = (start + period * (Vec2::new(i as f32, j as f32) - 1.5) / size) / dim;
                    let mut linear = Vec3::ZERO;
                    for k in 0..4 {
                        let delta = Vec2::new((k & 1) as f32 - 0.5, (k >> 1) as f32 - 0.5);
                        linear += color.rgb(q + delta * step * 0.5, Some(lut), None);
                    }
                    let c = Vec3::from_array((linear * 0.25).to_array().map(srgb));
                    let mr = mr.map_or(Vec3::ONE, |t| t.rgb(q, None, None));
                    let metal = m.metal * mr.z;
                    let rough =
                        m.layers
                            .specular_width(m.rough * mr.y, metal, q, None, &image, lut);
                    let n = packed_normal(normal.map(|t| t.rgb(q, None, None)), m.strength);
                    let k = ((y + top + 2 + j) * 256 + x - 2 + i) * 10;
                    atlas[k..k + 10].copy_from_slice(&[
                        byte(c.x),
                        byte(c.y),
                        byte(c.z),
                        255,
                        byte(n.x),
                        byte(n.y),
                        byte(n.z),
                        byte(metal),
                        byte(rough),
                        0,
                    ]);
                }
            }
            for uv in &mut p.uv {
                uv[1] *= top as f32 / h as f32
            }
            *faces = faces
                .chunks_exact(3)
                .filter(|f| !island(f))
                .flatten()
                .copied()
                .collect();
            for j in 0..num.y {
                for i in 0..num.x {
                    let base = p.uv.len() as u32;
                    let origin = Vec2::new(i as f32, j as f32);
                    for off in [Vec2::ZERO, Vec2::X, Vec2::Y, Vec2::ONE] {
                        let at = ((origin + off) * period).min(span);
                        let q = at / span;
                        for ((a, b), c) in v[0].into_iter().zip(v[1]).zip(v[2]) {
                            let u = a + q.x * (b - a) + q.y * (c - a);
                            bytes.extend_from_slice(&(u.round() as i16).to_le_bytes());
                        }
                        p.uv.push(
                            (((at / period - origin) * size + Vec2::new(0., top as f32 + 4.))
                                / Vec2::new(w as f32, h as f32))
                            .to_array(),
                        );
                    }
                    let order = if reverse {
                        [0, 2, 1, 1, 2, 3]
                    } else {
                        [0, 1, 2, 1, 3, 2]
                    };
                    faces.extend(order.map(|k| base + k));
                }
            }
            p.poses[0] = BASE64_STANDARD.encode(bytes);
            spare -= extra;
            count += 1;
            break;
        }
    }
    if count > 0 {
        stage
            .issues
            .push(json!({"code":"periodic_sheet","count":count}))
    }
    count > 0
}

#[test]
fn periodic_probe_requires_contrast_in_both_directions() {
    let tex = Pixels {
        width: 512,
        height: 512,
        alpha: vec![],
        data: (0..512 * 512)
            .flat_map(|i| [if i % 16 < 8 { 255 } else { 0 }; 3])
            .collect(),
    };
    assert_eq!(pitch(&tex, Vec2::splat(256.), Vec2::Y, 96), None);
    assert_eq!(pitch(&tex, Vec2::splat(256.), Vec2::X, 96), Some(96.));
}

#[test]
fn repeated_quad_requires_spare_triangles_and_consistent_winding() {
    use crate::scene::{direct::optics_tests::material, triangle_stage};
    let mut m = material(json!({
        "alphaMode":"BLEND",
        "pbrMetallicRoughness":{
            "baseColorTexture":{"index":0},"metallicFactor":0,"roughnessFactor":0.5
        },
        "extensions":{"KHR_materials_specular":{"specularFactor":0}}
    }))
    .unwrap();
    m.min = Vec2::ZERO;
    m.max = Vec2::ONE;
    let tex = Pixels {
        width: 512,
        height: 512,
        alpha: vec![0; 512 * 512],
        data: (0..512 * 512)
            .flat_map(|i| [if (i / 8 + i / 4096) % 2 == 0 { 255 } else { 0 }; 3])
            .collect(),
    };
    let mut images = [Some(tex)];
    assert!(!eligible(&m, &images));
    images[0].as_mut().unwrap().alpha.clear();
    let filter = Filter {
        materials: vec![m].into(),
        images: images.into(),
    };
    let ids = [0, 1, 2, 1, 3, 2];
    let mut stage = triangle_stage(&ids, 4, 1);
    stage.size = 256;
    stage.tiles[0].rect = [2, 2, 156];
    let uv: Vec<_> = [Vec2::ZERO, Vec2::X, Vec2::Y, Vec2::ONE]
        .map(|p| ((16. + p * 480.) / 512.).to_array())
        .into();
    let bytes: Vec<_> = uv
        .iter()
        .flat_map(|&[x, y]| [(x * 512.) as i16, (y * 512.) as i16, 0, 0, 0, 16383])
        .flat_map(i16::to_le_bytes)
        .collect();
    let mut part = Part {
        mesh_collider: false,
        self_distance: None,
        skin: None,
        cloth: None,
        name: String::new(),
        double_sided: true,
        material: 0,
        ranges: vec![],
        uv,
        levels: vec![ids.to_vec()],
        poses: vec![BASE64_STANDARD.encode(bytes)],
        keys: vec![0],
    };
    let mut atlas = vec![0; 256 * 256 * 10];
    let mut attempt = |p: &mut Part, budget| {
        apply(
            &filter,
            &mut stage,
            std::slice::from_mut(p),
            &mut atlas,
            budget,
        )
    };
    assert!(!attempt(&mut part, 49));
    part.levels[0].swap(3, 4);
    assert!(!attempt(&mut part, 50));
    part.levels[0].swap(3, 4);
    assert_eq!(part.uv.len(), 4);
    assert!(attempt(&mut part, 50));
    assert_eq!(part.levels[0].len(), 50 * 3);
    assert_eq!(&part.uv[4..8], &part.uv[8..12]);
    assert!(atlas.chunks_exact(10).any(|p| p[0] > 240));
    // Both the original tile and the repeated swatch suppress the dielectric highlight.
    let [x, y, _] = stage.tiles[0].rect;
    for row in [y, y + stage.tiles[0].height() - 1] {
        let k = (row * 256 + x) * 10;
        assert_eq!(&atlas[k + 7..k + 9], &[0, 255]);
    }
}
