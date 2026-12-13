//! Deterministic local inspection of the same packet that goes to Studio.
use crate::{compiler::Packet, pixels::Image};

pub fn render(packet: &Packet, size: usize, samples: u32) -> anyhow::Result<Image> {
    rasterize(packet, size * 4).resolve(size, samples)
}

fn rasterize(packet: &Packet, size: usize) -> Image {
    let mut out = Image::new(size, size);
    let mut depth = vec![0f32; size * size];
    let half = size as f32 / 2.;
    let focal = half / (packet.fov.to_radians() / 2.).tan();
    let points: Vec<_> = packet
        .vertices
        .iter()
        .map(|[x, y, z]| {
            let inv = 1. / (packet.distance - z);
            [half + x * focal * inv, half - y * focal * inv, inv]
        })
        .collect();
    for face in &packet.faces {
        let [a, b, c] = face.ids.map(|i| points[i]);
        let bounds = |i: usize| {
            let lo = a[i].min(b[i]).min(c[i]).floor() as usize;
            let hi = a[i].max(b[i]).max(c[i]).ceil() as usize;
            lo..hi.min(size)
        };
        let det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1]);
        if det.abs() < 1e-7 {
            continue;
        }
        for y in bounds(1) {
            for x in bounds(0) {
                let dx = x as f32 + 0.5 - c[0];
                let dy = y as f32 + 0.5 - c[1];
                let u = ((b[1] - c[1]) * dx + (c[0] - b[0]) * dy) / det;
                let v = ((c[1] - a[1]) * dx + (a[0] - c[0]) * dy) / det;
                let w = 1. - u - v;
                if u.min(v).min(w) < -1e-5 {
                    continue;
                }
                let z = u * a[2] + v * b[2] + w * c[2];
                let k = y * size + x;
                if z > depth[k] {
                    depth[k] = z;
                    out.data[k] = match (&packet.texture, face.uv) {
                        (Some(t), Some(uv)) => {
                            let [s, tv]: [f32; 2] = std::array::from_fn(|i| {
                                (uv[0][i] * u * a[2] + uv[1][i] * v * b[2] + uv[2][i] * w * c[2])
                                    / z
                            });
                            t.image.sample(s, tv)
                        }
                        _ => face.rgb,
                    };
                }
            }
        }
    }
    out
}
