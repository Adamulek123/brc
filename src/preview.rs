//! Deterministic local inspection of the same packet that goes to Studio.
#[cfg(target_arch = "x86_64")]
mod vector;
use crate::{
    compiler::Packet,
    pixels::{Image, Resolver},
};

const ROWS: usize = 12;
const SCALE: usize = 4;

struct Band<'a> {
    top: usize,
    bin: Vec<(u32, [u16; 4], f32)>,
    pixels: &'a mut [[u8; 3]],
}

// Benchmarks with multiple concurrent cases use one lane per preview.
pub fn render(packet: &Packet, size: usize, samples: u32) -> anyhow::Result<Image> {
    render_with_workers(packet, size, samples, 1)
}

// Standalone conversions can use the existing pool after shading finishes.
pub fn snapshot(packet: &Packet, samples: u32) -> anyhow::Result<Image> {
    render_with_workers(packet, 256, samples, rayon::current_num_threads().min(4))
}

pub(super) fn render_with_workers(
    packet: &Packet,
    size: usize,
    samples: u32,
    workers: usize,
) -> anyhow::Result<Image> {
    use rayon::prelude::*;
    let halo: usize = if samples == 4 { 6 } else { 4 };
    let full = size * SCALE;
    let resolver = Resolver::new(full, full, size, samples)?;
    let mut resolved = Image::new(size, size);
    let half = full as f32 / 2.;
    let focal = half / (packet.fov.to_radians() / 2.).tan();
    let points: Vec<_> = packet
        .vertices
        .iter()
        .map(|[x, y, z]| {
            let inv = 1. / (packet.distance - z);
            [half + x * focal * inv, half - y * focal * inv, inv]
        })
        .collect();
    let mut bins = vec![Vec::new(); size.div_ceil(ROWS)];
    for (index, face) in packet.faces.iter().enumerate() {
        let [a, b, c] = face.ids.map(|i| points[i]);
        let bounds = |i: usize| {
            let lo = a[i].min(b[i]).min(c[i]).floor() as usize;
            let hi = a[i].max(b[i]).max(c[i]).ceil() as usize;
            lo..hi.min(full)
        };
        let det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1]);
        if det.abs() < 1e-7 {
            continue;
        }
        let bx = bounds(0);
        let by = bounds(1);
        if bx.is_empty() || by.is_empty() {
            continue;
        }
        let first = by.start.saturating_sub(halo) / (ROWS * SCALE);
        let last = (by.end + halo).div_ceil(ROWS * SCALE).min(bins.len());
        for bin in &mut bins[first..last] {
            bin.push((
                index as u32,
                [
                    bx.start as u16,
                    bx.end as u16,
                    by.start as u16,
                    by.end as u16,
                ],
                det,
            ));
        }
    }
    let bands = bins
        .into_iter()
        .zip(resolved.data.chunks_mut(ROWS * size))
        .enumerate()
        .filter(|(_, (bin, _))| !bin.is_empty())
        .map(|(i, (bin, pixels))| Band {
            top: i * ROWS,
            bin,
            pixels,
        });
    if workers == 1 {
        draw(packet, &points, &resolver, size, halo, bands);
    } else {
        // Stripe short runs across workers to distribute dense center rows.
        // Each worker owns disjoint output slices and one reusable scratch band.
        let mut lanes: Vec<Vec<_>> = (0..workers).map(|_| Vec::new()).collect();
        for (i, band) in bands.enumerate() {
            lanes[(i / 2) % workers].push(band);
        }
        lanes
            .into_par_iter()
            .filter(|lane| !lane.is_empty())
            .for_each(|lane| {
                draw(packet, &points, &resolver, size, halo, lane);
            });
    }
    Ok(resolved)
}

fn draw<'a>(
    packet: &Packet,
    points: &[[f32; 3]],
    resolver: &Resolver,
    size: usize,
    halo: usize,
    bands: impl IntoIterator<Item = Band<'a>>,
) {
    let full = size * SCALE;
    let band_height = ROWS * SCALE + 2 * halo;
    let mut out = Image::new(full, band_height);
    let mut depth = vec![0f32; full * band_height];
    let mut previous_end = 0;
    for Band { top, bin, pixels } in bands {
        let start = (top * SCALE).saturating_sub(halo);
        let end = ((top + ROWS) * SCALE + halo).min(full);
        // Only adjacent bands overlap. After a gap or worker boundary, redraw
        // the complete halo using this bin's original face order.
        let draw_start = previous_end.max(start);
        let carry = (draw_start - start) * full;
        if carry > 0 {
            let old_start = ((top - ROWS) * SCALE).saturating_sub(halo);
            out.data.copy_within(
                (start - old_start) * full..(draw_start - old_start) * full,
                0,
            );
        }
        previous_end = end;
        depth[carry..].fill(0.);
        out.data[carry..].fill([0; 3]);
        for (index, bounds, det) in bin {
            let face = &packet.faces[index as usize];
            let [x0, x1, y0, y1] = bounds.map(usize::from);
            if y1 <= draw_start {
                continue;
            }
            let [a, b, c] = face.ids.map(|i| points[i]);
            #[cfg(target_arch = "x86_64")]
            if std::is_x86_feature_detected!("avx2") && x1 - x0 >= 6 {
                let span = vector::Span {
                    face,
                    points: [a, b, c],
                    det,
                    texture: packet.texture,
                    x: x0..x1,
                    y: y0.max(draw_start)..y1.min(end),
                    start,
                };
                // SAFETY: AVX2 support checked above.
                unsafe { vector::draw(span, &mut out, &mut depth) };
                continue;
            }
            for y in y0.max(draw_start)..y1.min(end) {
                for x in x0..x1 {
                    let dx = x as f32 + 0.5 - c[0];
                    let dy = y as f32 + 0.5 - c[1];
                    let u = ((b[1] - c[1]) * dx + (c[0] - b[0]) * dy) / det;
                    let v = ((c[1] - a[1]) * dx + (a[0] - c[0]) * dy) / det;
                    let w = 1. - u - v;
                    if (u < -1e-5) | (v < -1e-5) | (w < -1e-5) {
                        continue;
                    }
                    let z = u * a[2] + v * b[2] + w * c[2];
                    let k = (y - start) * full + x;
                    if z > depth[k] {
                        depth[k] = z;
                        out.data[k] = match (&packet.texture, face.uv) {
                            (Some(t), Some(uv)) => {
                                let [s, tv]: [f32; 2] = std::array::from_fn(|i| {
                                    (uv[0][i] * u * a[2]
                                        + uv[1][i] * v * b[2]
                                        + uv[2][i] * w * c[2])
                                        / z
                                });
                                t.sample(s, tv)
                            }
                            _ => face.rgb,
                        };
                    }
                }
            }
        }
        resolver.rows(&out, start, pixels, size, top..(top + ROWS).min(size));
    }
}
