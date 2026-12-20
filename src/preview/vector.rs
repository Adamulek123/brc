//! Eight candidate samples per depth test. RGB interpolation preserves the
//! same order and rounding as the portable path.
use crate::{compiler::Face, pixels::Image};
use std::arch::x86_64::*;

pub struct Span<'a> {
    pub face: &'a Face,
    pub points: [[f32; 3]; 3],
    pub det: f32,
    pub texture: Option<&'a Image>,
    pub x: std::ops::Range<usize>,
    pub y: std::ops::Range<usize>,
    pub start: usize,
}

#[target_feature(enable = "avx2")]
pub unsafe fn draw(span: Span<'_>, out: &mut Image, depth: &mut [f32]) {
    let [a, b, c] = span.points;
    let splat = |x| _mm256_set1_ps(x);
    let steps = _mm256_setr_ps(0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5);
    let det = splat(span.det);
    for y in span.y {
        let row = (y - span.start) * out.w;
        let dy = y as f32 + 0.5 - c[1];
        let yu = splat((c[0] - b[0]) * dy);
        let yv = splat((a[0] - c[0]) * dy);
        for x in (span.x.start..span.x.end).step_by(8) {
            let dx = _mm256_sub_ps(_mm256_add_ps(splat(x as f32), steps), splat(c[0]));
            let u = _mm256_div_ps(
                _mm256_add_ps(_mm256_mul_ps(splat(b[1] - c[1]), dx), yu),
                det,
            );
            let v = _mm256_div_ps(
                _mm256_add_ps(_mm256_mul_ps(splat(c[1] - a[1]), dx), yv),
                det,
            );
            let w = _mm256_sub_ps(_mm256_sub_ps(splat(1.), u), v);
            let inside =
                _mm256_cmp_ps::<_CMP_GE_OQ>(_mm256_min_ps(u, _mm256_min_ps(v, w)), splat(-1e-5));
            let n = (span.x.end - x).min(8);
            let mut mask = _mm256_movemask_ps(inside) & ((1 << n) - 1);
            if mask == 0 {
                continue;
            }
            let z = _mm256_add_ps(
                _mm256_add_ps(_mm256_mul_ps(u, splat(a[2])), _mm256_mul_ps(v, splat(b[2]))),
                _mm256_mul_ps(w, splat(c[2])),
            );
            let k = row + x;
            if let Some(window) = depth[k..].first_chunk::<8>() {
                // SAFETY: window contains eight f32 values, alignment is unrestricted.
                let old = unsafe { _mm256_loadu_ps(window.as_ptr()) };
                mask &= _mm256_movemask_ps(_mm256_cmp_ps::<_CMP_GT_OQ>(z, old));
                if mask == 0 {
                    continue;
                }
            }
            let lanes = |value| {
                let mut values = [0f32; 8];
                // SAFETY: destination is an entire unaligned vector.
                unsafe { _mm256_storeu_ps(values.as_mut_ptr(), value) };
                values
            };
            let zs = lanes(z);
            let coords = if let (Some(t), Some(uv)) = (span.texture, span.face.uv) {
                let component = |i: usize| {
                    let term = |j: usize, weight| {
                        _mm256_mul_ps(
                            _mm256_mul_ps(splat(uv[j][i]), weight),
                            splat(span.points[j][2]),
                        )
                    };
                    lanes(_mm256_div_ps(
                        _mm256_add_ps(_mm256_add_ps(term(0, u), term(1, v)), term(2, w)),
                        z,
                    ))
                };
                Some((t, component(0), component(1)))
            } else {
                None
            };
            while mask != 0 {
                let j = mask.trailing_zeros() as usize;
                mask &= mask - 1;
                if zs[j] > depth[k + j] {
                    depth[k + j] = zs[j];
                    out.data[k + j] = match &coords {
                        Some((tex, s, t)) => sample(tex, s[j], t[j]),
                        None => span.face.rgb,
                    };
                }
            }
        }
    }
}

#[target_feature(enable = "avx2")]
#[inline]
fn sample(tex: &Image, u: f32, v: f32) -> [u8; 3] {
    let x = (u * tex.w as f32 - 0.5).clamp(0., (tex.w - 1) as f32);
    let y = (v * tex.h as f32 - 0.5).clamp(0., (tex.h - 1) as f32);
    let (ix, iy) = (x as usize, y as usize);
    let fx = _mm_set1_ps(x - ix as f32);
    let fy = _mm_set1_ps(y - iy as f32);
    let row = |j| {
        let load = |i: usize| {
            let [r, g, b] = tex.data[i];
            let bytes = _mm_cvtsi32_si128(i32::from_le_bytes([r, g, b, 0]));
            _mm_cvtepi32_ps(_mm_cvtepu8_epi32(bytes))
        };
        let a = load(j * tex.w + ix);
        let b = load(j * tex.w + (ix + 1).min(tex.w - 1));
        _mm_add_ps(a, _mm_mul_ps(_mm_sub_ps(b, a), fx))
    };
    let values = _mm_add_ps(
        _mm_mul_ps(row(iy), _mm_sub_ps(_mm_set1_ps(1.), fy)),
        _mm_mul_ps(row((iy + 1).min(tex.h - 1)), fy),
    );
    let whole = _mm_floor_ps(values);
    let round_up = _mm_cmpge_ps(_mm_sub_ps(values, whole), _mm_set1_ps(0.5));
    let ints = _mm_sub_epi32(_mm_cvttps_epi32(whole), _mm_castps_si128(round_up));
    let shorts = _mm_packus_epi32(ints, ints);
    let [r, g, b, _] = _mm_cvtsi128_si32(_mm_packus_epi16(shorts, shorts)).to_le_bytes();
    [r, g, b]
}

#[test]
fn bilinear_matches_portable_path_at_borders_and_half_texels() {
    if !std::is_x86_feature_detected!("avx2") {
        return;
    }
    let mut tex = Image::new(31, 11);
    for (i, p) in tex.data.iter_mut().enumerate() {
        *p = [(i * 59) as u8, (i * 131) as u8, (i * 41) as u8];
    }
    for x in -2..=130 {
        for y in -2..=54 {
            let (s, t) = (x as f32 / 124., y as f32 / 44.);
            // SAFETY: AVX2 support checked above.
            assert_eq!(tex.sample(s, t), unsafe { sample(&tex, s, t) });
        }
    }
}
