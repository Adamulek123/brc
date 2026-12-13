//! Deterministic local inspection of the same packet that goes to Studio.
use crate::{
    compiler::Packet,
    pixels::{Image, Resolver},
};

pub fn render(packet: &Packet, size: usize, samples: u32) -> anyhow::Result<Image> {
    // Keep only one band of supersampled color and depth live. Include the
    // reconstruction filter's halo so no edge changes at a band boundary.
    const ROWS: usize = 12;
    const SCALE: usize = 4;
    const HALO: usize = 8;
    let full = size * SCALE;
    let band_height = ROWS * SCALE + 2 * HALO;
    let mut out = Image::new(full, band_height);
    let mut depth = vec![0f32; full * band_height];
    let mut resolved = Image::new(size, size);
    let resolver = Resolver::new(full, full, size, samples)?;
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
        let first = by.start.saturating_sub(HALO) / (ROWS * SCALE);
        let last = (by.end + HALO).div_ceil(ROWS * SCALE).min(bins.len());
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
    for (band, bin) in bins.into_iter().enumerate() {
        if bin.is_empty() {
            continue;
        }
        let top = band * ROWS;
        let start = (top * SCALE).saturating_sub(HALO);
        let end = (start + band_height).min(full);
        depth.fill(0.);
        out.data.fill([0; 3]);
        for (index, bounds, det) in bin {
            let face = &packet.faces[index as usize];
            let [x0, x1, y0, y1] = bounds.map(usize::from);
            let [a, b, c] = face.ids.map(|i| points[i]);
            for y in y0.max(start)..y1.min(end) {
                for x in x0..x1 {
                    let dx = x as f32 + 0.5 - c[0];
                    let dy = y as f32 + 0.5 - c[1];
                    let u = ((b[1] - c[1]) * dx + (c[0] - b[0]) * dy) / det;
                    let v = ((c[1] - a[1]) * dx + (a[0] - c[0]) * dy) / det;
                    let w = 1. - u - v;
                    if u.min(v).min(w) < -1e-5 {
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
        resolver.rows(&out, start, &mut resolved, top..(top + ROWS).min(size));
    }
    Ok(resolved)
}
