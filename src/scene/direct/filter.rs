//! Lanczos-3 in texture byte space, for individually packed panel charts.
//! Coordinates describe pixel edges in the source image, before atlas padding.
use super::Pixels;
use std::f64::consts::PI;

const PRECISION: u32 = 22;
const ONE: i32 = 1 << PRECISION;
const HALF: i32 = ONE / 2;
const SCRATCH_PIXELS: usize = 1024 * 1024;
const MAX_TAPS: usize = 32 * 1024 * 1024;

struct Kernel {
    start: usize,
    weights: Vec<i32>,
}

fn sinc(x: f64) -> f64 {
    if x == 0. {
        1.
    } else {
        let a = x * PI;
        a.sin() / a
    }
}

fn kernels(size: usize, lo: f32, hi: f32, count: usize) -> Option<Vec<Kernel>> {
    if !(0. <= lo && lo < hi && hi <= 1.) {
        return None;
    }
    // The box and its extent are single precision. Use double precision
    // for the filter centers, support and normalization of the signed taps.
    let lo = lo * size as f32;
    let hi = hi * size as f32;
    let step = f64::from(hi - lo) / count as f64;
    if step <= 0. {
        return None;
    }
    let scale = step.max(1.);
    let radius = 3. * scale;
    let mut result = Vec::with_capacity(count);
    let mut weights = Vec::new();
    for i in 0..count {
        let center = f64::from(lo) + (i as f64 + 0.5) * step;
        // The support extends outside the crop, but never outside the image.
        let start = (center - radius + 0.5).max(0.) as usize;
        let end = ((center + radius + 0.5) as usize).min(size);
        weights.clear();
        let mut sum = 0.;
        for j in start..end {
            let t = (j as f64 + 0.5 - center) / scale;
            let w = sinc(t) * sinc(t / 3.);
            weights.push(w);
            sum += w;
        }
        if sum <= 0. {
            return None;
        }
        let fixed: Vec<_> = weights
            .iter()
            .map(|&w| (w / sum * f64::from(ONE)).round() as i32)
            .collect();
        // Both convolutions start at HALF and operate on clamped u8 data.
        let norm: i64 = fixed.iter().map(|&w| i64::from(w).abs()).sum();
        if norm * 255 + i64::from(HALF) > i64::from(i32::MAX) {
            return None;
        }
        result.push(Kernel {
            start,
            weights: fixed,
        });
    }
    Some(result)
}

fn byte(sum: i32) -> u8 {
    (sum >> PRECISION).clamp(0, 255) as u8
}

fn horizontal(input: &Pixels, y: usize, columns: &[Kernel], out: &mut [[u8; 4]]) {
    let base = input.width * y;
    for (dst, kernel) in out.iter_mut().zip(columns) {
        let start = base + kernel.start;
        let end = start + kernel.weights.len();
        let pixels = input.data[3 * start..3 * end].chunks_exact(3);
        let mut sum = [HALF; 4];
        if input.alpha.is_empty() {
            for (p, &weight) in pixels.zip(&kernel.weights) {
                for c in 0..3 {
                    sum[c] += weight * i32::from(p[c]);
                }
            }
        } else {
            // Premultiply only the contributing samples, without allocating
            // another full source image. Both passes work on associated RGB.
            for ((p, &a), &weight) in pixels.zip(&input.alpha[start..end]).zip(&kernel.weights) {
                let a = i32::from(a);
                for c in 0..3 {
                    let v = (i32::from(p[c]) * a + 127) / 255;
                    sum[c] += weight * v;
                }
                sum[3] += weight * a;
            }
        }
        *dst = sum.map(byte);
    }
}

fn ring_slots(columns: &[Kernel], rows: &[Kernel]) -> Option<usize> {
    let last = rows.last()?;
    let used = last.start + last.weights.len() - rows.first()?.start;
    let taps = |axis: &[Kernel]| axis.iter().map(|k| k.weights.len()).sum::<usize>();
    let slots = rows.iter().map(|row| row.weights.len()).max()?;
    if columns.len() * slots > SCRATCH_PIXELS
        || used * taps(columns) + columns.len() * taps(rows) > MAX_TAPS
    {
        return None;
    }
    Some(slots)
}

/// Return None for unsupported boxes and excessive work so the caller can
/// keep its existing material sampling path. All limits apply per chart.
pub(super) fn chart(
    input: &Pixels,
    lo: [f32; 2],
    hi: [f32; 2],
    width: usize,
    height: usize,
) -> Option<Pixels> {
    if !(1..=4096).contains(&input.width)
        || !(1..=4096).contains(&input.height)
        || !(1..=1024).contains(&width)
        || !(1..=1024).contains(&height)
    {
        return None;
    }
    let pixels = input.width * input.height;
    let rgba = !input.alpha.is_empty();
    if input.data.len() != 3 * pixels || (rgba && input.alpha.len() != pixels) {
        return None;
    }
    // Preserve hidden RGB on an exact copy, including fully transparent texels.
    if lo == [0.; 2] && hi == [1.; 2] && (width, height) == (input.width, input.height) {
        return Some(Pixels {
            width,
            height,
            data: input.data.clone(),
            alpha: input.alpha.clone(),
        });
    }

    let columns = kernels(input.width, lo[0], hi[0], width)?;
    let rows = kernels(input.height, lo[1], hi[1], height)?;
    let slots = ring_slots(&columns, &rows)?;
    // One row of vertical sums plus a ring of at most 4 MiB. The vertical
    // window advances monotonically, so every contributing row is filtered once.
    let mut ring = vec![[0u8; 4]; width * slots];
    let mut tags = vec![usize::MAX; slots];
    let mut sums = vec![[0i32; 4]; width];
    let mut data = Vec::with_capacity(width * height * 3);
    let mut alpha = Vec::with_capacity(if rgba { width * height } else { 0 });
    for row in rows {
        sums.fill([HALF; 4]);
        for (y, weight) in (row.start..).zip(row.weights) {
            let slot = y % slots;
            let line = &mut ring[slot * width..(slot + 1) * width];
            if tags[slot] != y {
                horizontal(input, y, &columns, line);
                tags[slot] = y;
            }
            for (sum, p) in sums.iter_mut().zip(line.iter()) {
                for c in 0..4 {
                    sum[c] += weight * i32::from(p[c]);
                }
            }
        }
        for &sum in &sums {
            let [r, g, b, a] = sum.map(byte);
            let mut rgb = [r, g, b];
            if rgba {
                alpha.push(a);
                if a != 0 && a != 255 {
                    rgb = rgb.map(|c| (255 * u16::from(c) / u16::from(a)).min(255) as u8);
                }
            }
            data.extend_from_slice(&rgb);
        }
    }
    Some(Pixels {
        width,
        height,
        data,
        alpha,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pattern(width: usize, height: usize, rgba: bool) -> Pixels {
        let indices = 0..width * height;
        Pixels {
            width,
            height,
            data: indices
                .clone()
                .flat_map(|i| {
                    [
                        (i * 37 + 11) as u8,
                        (i * 23 + 19) as u8,
                        (i * 59 + 101) as u8,
                    ]
                })
                .collect(),
            alpha: if rgba {
                indices.map(|i| (i * 87 + 1) as u8).collect()
            } else {
                vec![]
            },
        }
    }

    // Golden pixels from Pillow 12.3 Image.resize(..., Resampling.LANCZOS,
    // box=...) using the same unsigned byte pattern and normalized crop.
    #[test]
    fn fractional_crop_clips_to_image_not_chart() {
        let p = chart(&pattern(9, 7, false), [0.075, 0.125], [0.91, 0.9375], 3, 2).unwrap();
        assert_eq!((p.width, p.height), (3, 2));
        assert_eq!(
            p.data,
            [
                127, 162, 130, 131, 118, 112, 128, 98, 116, 147, 92, 125, 137, 148, 149, 134, 152,
                106
            ]
        );
        assert!(p.alpha.is_empty());
    }

    #[test]
    fn associated_alpha_preserves_edge_colors() {
        let p = chart(&pattern(8, 5, true), [0.; 2], [1.; 2], 4, 3).unwrap();
        assert_eq!(
            p.data,
            [
                51, 158, 122, 108, 72, 218, 204, 84, 127, 58, 117, 114, 102, 146, 50, 205, 163,
                158, 146, 174, 55, 59, 61, 156, 199, 142, 126, 142, 53, 90, 51, 134, 139, 140, 161,
                71
            ]
        );
        assert_eq!(
            p.alpha,
            [79, 99, 100, 91, 122, 114, 120, 132, 125, 143, 144, 136]
        );
        let input = Pixels {
            width: 2,
            height: 1,
            data: vec![255, 81, 61, 0, 255, 255],
            alpha: vec![0, 255],
        };
        let p = chart(&input, [0.; 2], [1.; 2], 1, 1).unwrap();
        assert_eq!(p.data, [0, 255, 255]);
        assert_eq!(p.alpha, [128]);
        let identity = chart(&input, [0.; 2], [1.; 2], 2, 1).unwrap();
        assert_eq!(identity.data, input.data);
        assert_eq!(identity.alpha, input.alpha);
    }

    #[test]
    fn sliding_rows_include_both_edges() {
        let p = chart(&pattern(7, 32, false), [0.; 2], [1.; 2], 1, 7).unwrap();
        assert_eq!(
            p.data,
            [
                129, 126, 119, 133, 123, 133, 123, 130, 135, 141, 130, 131, 130, 120, 130, 128,
                132, 126, 144, 126, 125
            ]
        );
    }

    #[test]
    fn bounded_intermediates_and_work() {
        let wide = kernels(4096, 0., 1., 1024).unwrap();
        let tall = kernels(4096, 0., 1., 1).unwrap();
        // Many rows need to be retained at once.
        let narrow = kernels(1, 0., 1., 1024).unwrap();
        assert!(ring_slots(&narrow, &tall).is_none());
        // Only a few rows retained, but too many source pixels to visit.
        assert!(ring_slots(&wide, &wide).is_none());
        let crop = kernels(4096, 0.1, 0.4, 256).unwrap();
        assert!(ring_slots(&crop, &crop).is_some());
        // An enlarged constant source still has nonempty support throughout.
        let p = chart(&pattern(1, 1, false), [0.; 2], [1.; 2], 3, 1).unwrap();
        assert_eq!(p.data, [11, 19, 101, 11, 19, 101, 11, 19, 101]);
    }

    #[test]
    fn invalid_inputs_fall_back() {
        let mut p = pattern(2, 2, false);
        for (lo, hi) in [
            (0., 0.),
            (0.7, 0.2),
            (-0.2, 0.4),
            (0.5, 1.1),
            (f32::NAN, 1.),
            (0., f32::INFINITY),
        ] {
            assert!(chart(&p, [0., lo], [1., hi], 1, 1).is_none());
        }
        assert!(chart(&p, [0.; 2], [1.; 2], 0, 1).is_none());
        assert!(chart(&p, [0.; 2], [1.; 2], 1, usize::MAX).is_none());
        p.alpha.push(128);
        assert!(chart(&p, [0.; 2], [1.; 2], 1, 1).is_none());
        p.alpha.clear();
        p.data.pop();
        assert!(chart(&p, [0.; 2], [1.; 2], 1, 1).is_none());
    }
}
