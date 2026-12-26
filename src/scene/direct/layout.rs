//! Source-only texture allocation. Compare visible, decoded channel detail
//! rather than assigning a full cell to every constant material.
use super::{Material, Pixels};
type Rect = (usize, usize, usize, usize);

fn contrast(pixels: &[[u8; 10]], side: usize) -> f32 {
    let mut sum = 0u64;
    let interior = side - 4;
    for (dx, dy) in [(1, 0), (0, 1)] {
        for y in 2..side - 2 - dy {
            for x in 2..side - 2 - dx {
                let i = y * side + x;
                let j = i + dx + dy * side;
                for (c, (&a, &b)) in pixels[i].iter().zip(&pixels[j]).enumerate() {
                    let weight = if c < 4 || c == 9 { 3 } else { 1 };
                    sum += weight * u64::from(a.abs_diff(b));
                }
            }
        }
    }
    sum as f32 / (interior * (interior - 1) * 2 * 20) as f32
}

#[test]
fn probe_contrast_counts_both_neighbors_at_every_corner() {
    for (x, y) in [(2, 2), (2, 29), (29, 2), (29, 29)] {
        let mut pixels = vec![[0; 10]; 32 * 32];
        pixels[y * 32 + x] = [255; 10];
        assert_eq!(contrast(&pixels, 32), 255. / (28. * 27.));
    }
}

// Split the longer axis, retaining enough space for every leaf's gutter.
fn divide(out: &mut [Rect], ids: &[(usize, f32)], rect: Rect) {
    let (x, y, w, h) = rect;
    debug_assert!(w >= 8 && h >= 8);
    if ids.len() == 1 {
        out[ids[0].0] = rect;
        return;
    }
    let n = ids.len().div_ceil(2);
    let total = ids.iter().map(|p| p.1).sum::<f32>();
    let share = (ids[..n].iter().map(|p| p.1).sum::<f32>() / total).clamp(0.28, 0.72);
    let span = w.max(h);
    // At most four splits from a 64px square. Before the last, at
    // least one axis has been split at most once and spans >= 18px.
    debug_assert!(span >= 16);
    let left = ((span as f32 * share).round() as usize).clamp(8, span - 8);
    let (a, b) = if w >= h {
        ((x, y, left, h), (x + left, y, w - left, h))
    } else {
        ((x, y, w, left), (x, y + left, w, h - left))
    };
    divide(out, &ids[..n], a);
    divide(out, &ids[n..], b)
}

pub(super) fn plan(
    materials: &[Material],
    images: &[Option<Pixels>],
    size: usize,
) -> Option<Vec<Rect>> {
    if !(2..=16).contains(&materials.len()) || !(64..=256).contains(&size) {
        return None;
    }
    let mut weights = Vec::new();
    let compare = materials.len() == 2 && materials.iter().all(|m| m.tint.is_none());
    let mut first = None;
    let paint = |m: &Material, side| {
        m.paint(
            images,
            [side, side],
            &[],
            super::ADAPTIVE,
            true,
            (None, None),
        )
    };
    for (i, m) in materials.iter().enumerate() {
        let textured = m.textures().next().is_some();
        let tile = (compare || (textured && m.tint.is_none())).then(|| paint(m, 32));
        // Reserve room for high-frequency text and for tints not in the probe.
        let weight = if m.tint.is_some() {
            6.0
        } else if let Some(probe) = &tile
            && textured
        {
            (contrast(probe, 32) + 1.).sqrt()
        } else {
            0.5
        };
        if compare {
            // A matching probe alone cannot establish equivalence.
            if i == 0 {
                first = tile;
            } else if first == tile && paint(&materials[0], size) == paint(m, size) {
                return Some(vec![(0, 0, size, size); 2]);
            }
        }
        // A textured dielectric volume shades both the shell and the
        // geometry seen through it. Allocate for both sampled interfaces.
        let weight = if m.textured_volume(images) {
            weight * (1. + m.layers.transmission)
        } else {
            weight
        };
        weights.push((i, weight));
    }
    weights.sort_by(|a, b| b.1.total_cmp(&a.1));
    let mut out = vec![(0, 0, 0, 0); materials.len()];
    divide(&mut out, &weights, (0, 0, size, size));
    Some(out)
}

// In a backlit atlas AO isn't baked into the direct light. AO-only materials
// can share the constant column, preserving space for etched normal maps.
pub(super) fn featured(materials: &[Material], main: usize, size: usize) -> Option<Vec<Rect>> {
    debug_assert!(size >= 128 && main < materials.len());
    if size > 512 || materials.len() > 16 {
        return None;
    }
    let (constant, detailed): (Vec<_>, Vec<_>) =
        (0..materials.len()).filter(|&i| i != main).partition(|&i| {
            let m = &materials[i];
            m.tint.is_none()
                && m.color.is_none()
                && m.mr.is_none()
                && m.normal.is_none()
                && m.emissive.is_none()
                && m.layers.textures().next().is_none()
        });
    if constant.is_empty() || detailed.is_empty() {
        return None;
    }
    let bottom = (size * 3 / 8).max(8 * constant.len());
    if bottom > size / 2 {
        return None;
    }
    let col = (bottom / constant.len())
        .min(24)
        .min(size - detailed.len() * 8);
    let mut out = vec![(0, 0, 0, 0); materials.len()];
    let y = size - bottom;
    out[main] = (0, 0, size, y);
    // On small backlit atlases glancing reflections carry shallow relief.
    // Give normal-mapped metal a larger share of the trim row, preserving
    // the panel and minimum widths. Leave the 512px control unchanged.
    let weights: Vec<usize> = detailed
        .iter()
        .map(|&id| {
            let m = &materials[id];
            if size <= 256 && m.normal.is_some() && m.metal >= 0.5 {
                3
            } else {
                2
            }
        })
        .collect();
    for (&id, (x, width)) in detailed.iter().zip(trim_widths(size - col, &weights)) {
        out[id] = (x, y, width, bottom);
    }
    for (i, &id) in constant.iter().enumerate() {
        out[id] = (size - col, y + col * i, col, col);
    }
    Some(out)
}

fn trim_widths(width: usize, weights: &[usize]) -> impl Iterator<Item = (usize, usize)> {
    let total: usize = weights.iter().sum();
    let free = width - 8 * weights.len();
    let mut consumed = 0;
    let mut x = 0;
    weights.iter().enumerate().map(move |(i, w)| {
        consumed += w;
        let end = 8 * (i + 1) + free * consumed / total;
        let start = x;
        x = end;
        (start, end - start)
    })
}

#[test]
fn reflective_trim_uses_only_spare_width() {
    let row = |w| trim_widths(w, &[2, 2, 3]).collect::<Vec<_>>();
    assert_eq!(row(24), [(0, 8), (8, 8), (16, 8)]);
    assert_eq!(row(234), [(0, 68), (68, 68), (136, 98)]);
    for w in 24..256 {
        assert_eq!(row(w).iter().map(|r| r.1).sum::<usize>(), w);
    }
}

#[test]
fn tiling_preserves_area_and_guards() {
    for side in [64, 256] {
        for count in 2..=16 {
            let mut rects = vec![(0, 0, 0, 0); count];
            let ids: Vec<_> = (0..count)
                .map(|i| (i, if i == 0 { 10. } else { 1. }))
                .collect();
            divide(&mut rects, &ids, (0, 0, side, side));
            let mut used = vec![false; side * side];
            for &(x, y, w, h) in &rects {
                assert!(w >= 8 && h >= 8 && x + w <= side && y + h <= side);
                for row in y..y + h {
                    for col in x..x + w {
                        assert!(!std::mem::replace(&mut used[row * side + col], true));
                    }
                }
            }
            assert!(used.iter().all(|b| *b));
            assert!(rects[0].2 * rects[0].3 > rects[count - 1].2 * rects[count - 1].3);
        }
    }
}
