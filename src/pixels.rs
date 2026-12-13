use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use std::{
    fs::File,
    io::{BufReader, BufWriter},
    path::Path,
};

pub struct Image {
    pub w: usize,
    pub h: usize,
    pub data: Vec<[u8; 3]>,
}
impl Image {
    pub fn new(w: usize, h: usize) -> Self {
        Self {
            w,
            h,
            data: vec![[0; 3]; w * h],
        }
    }
    pub fn sample(&self, u: f32, v: f32) -> [u8; 3] {
        let x = (u * self.w as f32 - 0.5).clamp(0., (self.w - 1) as f32);
        let y = (v * self.h as f32 - 0.5).clamp(0., (self.h - 1) as f32);
        let (ix, iy) = (x as usize, y as usize);
        let row = |j: usize, c: usize| {
            let a = self.data[j * self.w + ix][c] as f32;
            let b = self.data[j * self.w + (ix + 1).min(self.w - 1)][c] as f32;
            a + (b - a) * x.fract()
        };
        std::array::from_fn(|c| {
            (row(iy, c) * (1. - y.fract()) + row((iy + 1).min(self.h - 1), c) * y.fract()).round()
                as u8
        })
    }
    pub fn read(path: &Path) -> Result<Self> {
        let mut r = png::Decoder::new(BufReader::new(
            File::open(path).with_context(|| path.display().to_string())?,
        ))
        .read_info()?;
        let info = r.info();
        ensure!(
            info.width <= 4096
                && info.height <= 4096
                && info.bit_depth == png::BitDepth::Eight
                && matches!(info.color_type, png::ColorType::Rgb | png::ColorType::Rgba),
            "expected RGB(A)8 PNG <=4096px"
        );
        let mut buf = vec![0; r.output_buffer_size().context("PNG too large")?];
        let f = r.next_frame(&mut buf)?;
        let mut img = Self::new(f.width as usize, f.height as usize);
        for (dst, src) in img
            .data
            .iter_mut()
            .zip(buf.chunks_exact(f.color_type.samples()))
        {
            ensure!(src.len() == 3 || src[3] == 255, "captures must be opaque");
            dst.copy_from_slice(&src[..3]);
        }
        Ok(img)
    }
    pub fn save(&self, path: &Path) -> Result<()> {
        let mut e = png::Encoder::new(
            BufWriter::new(File::create(path)?),
            self.w as u32,
            self.h as u32,
        );
        e.set_color(png::ColorType::Rgb);
        e.set_depth(png::BitDepth::Eight);
        e.set_compression(png::Compression::Fast);
        let mut w = e.write_header()?;
        w.write_image_data(self.data.as_flattened())?;
        w.finish()?;
        Ok(())
    }
    pub fn resolve(&self, size: usize, samples: u32) -> Result<Self> {
        ensure!(
            self.w >= self.h && self.h >= size,
            "need landscape viewport at least {size}px high"
        );
        ensure!(size == 256 && samples >= 4, "unsupported camera profile");
        let mut out = Self::new(size, size);
        let scale = self.h as f32 / size as f32;
        // A 4-sample Cycles camera has a different jitter pattern per pixel.
        // Measured once on a blank coordinate plane, independently of any scene.
        const OFFSETS: &[u8; 256 * 256 * 8] = include_bytes!("../camera/cycles4.bin");
        let left = (self.w - self.h) as f32 / 2.;
        let to_pixel = |x: f32, y: f32| {
            self.data[(y as usize).min(self.h - 1) * self.w + (x as usize).min(self.w - 1)]
        };
        // Higher sample counts converge towards the reconstruction filter.
        let kernel = |offset: f32| {
            (0..size)
                .map(|p| {
                    let center = offset + (p as f32 + 0.5) * scale;
                    let start = (center - 1.3 * scale).floor() as isize;
                    let end = (center + 1.3 * scale).ceil() as isize;
                    (start..end)
                        .map(|i| {
                            let delta = (i as f32 + 0.5 - center) / scale;
                            (i as f32, (-0.5 * (delta / 0.395).powi(2)).exp())
                        })
                        .collect::<Vec<_>>()
                })
                .collect::<Vec<_>>()
        };
        let cols = kernel(left);
        let rows = kernel(0.);
        for (k, dst) in out.data.iter_mut().enumerate() {
            let mut sum = [0f32; 3];
            let mut weight = 0.;
            let mut add = |p: [u8; 3], w: f32| {
                for j in 0..3 {
                    sum[j] += (p[j] as f32).powi(2) * w;
                }
                weight += w;
            };
            if samples == 4 {
                for pair in OFFSETS[k * 8..k * 8 + 8].chunks_exact(2) {
                    let xy = |p: usize, q: u8| (p as f32 + 0.5 + q as i8 as f32 / 84.) * scale;
                    add(
                        to_pixel(left + xy(k % size, pair[0]), xy(k / size, pair[1])),
                        1.,
                    );
                }
            } else {
                for &(y, wy) in &rows[k / size] {
                    for &(x, wx) in &cols[k % size] {
                        add(to_pixel(x, y), wx * wy);
                    }
                }
            }
            *dst = sum.map(|v| (v / weight).sqrt().round() as u8);
        }
        Ok(out)
    }
}

#[derive(Serialize, Deserialize, Default, Clone, Copy, Debug)]
pub struct Metrics {
    pub iou: f64,
    pub color: f64,
    pub motion: f64,
}
impl Metrics {
    pub fn passes(&self, limit: Self) -> bool {
        self.iou >= limit.iou && self.color <= limit.color && self.motion <= limit.motion
    }
    pub fn worst(&mut self, other: Self) {
        self.iou = self.iou.min(other.iou);
        self.color = self.color.max(other.color);
        self.motion = self.motion.max(other.motion);
    }
}
pub fn compare(a: &Image, b: &Image, prev: Option<&(Image, Image)>) -> Result<(Metrics, Image)> {
    ensure!((a.w, a.h) == (b.w, b.h), "resolution mismatch");
    if let Some((p, q)) = prev {
        ensure!(
            (a.w, a.h) == (p.w, p.h) && (p.w, p.h) == (q.w, q.h),
            "temporal mismatch"
        );
    }
    let mut panel = Image::new(a.w * 3, a.h);
    let (mut union, mut intersection, mut total, mut motion, mut active, mut visible) =
        (0u64, 0, 0u64, 0u64, 0, 0);
    let on = |p: [u8; 3]| p.into_iter().max().unwrap() >= 48;
    for (i, (&x, &y)) in a.data.iter().zip(&b.data).enumerate() {
        let k = i / a.w * panel.w + i % a.w;
        panel.data[k] = x;
        panel.data[k + a.w] = y;
        let delta: [u8; 3] = std::array::from_fn(|j| x[j].abs_diff(y[j]));
        panel.data[k + 2 * a.w] = delta.map(|v| v.saturating_mul(4));
        visible += on(x) as usize;
        intersection += (on(x) && on(y)) as u64;
        if on(x) || on(y) {
            union += 1;
            total += delta.into_iter().map(u64::from).sum::<u64>();
        }
        if let Some((p, q)) = prev {
            let (px, py) = (p.data[i], q.data[i]);
            if on(x) || on(y) || on(px) || on(py) {
                active += 1;
                for j in 0..3 {
                    motion += ((x[j] as i32 - px[j] as i32) - (y[j] as i32 - py[j] as i32))
                        .unsigned_abs() as u64;
                }
            }
        }
    }
    ensure!(visible > 0, "empty reference");
    Ok((
        Metrics {
            iou: intersection as f64 / union as f64,
            color: total as f64 / (765. * union as f64),
            motion: motion as f64 / (765. * active.max(1) as f64),
        },
        panel,
    ))
}
