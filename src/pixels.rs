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
        let x = ((u * self.w as f32) as usize).min(self.w - 1);
        let y = ((v * self.h as f32) as usize).min(self.h - 1);
        self.data[y * self.w + x]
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
    pub fn square<const N: usize>(&self, size: usize) -> Result<Self> {
        ensure!(
            self.w >= self.h && self.h >= size,
            "need landscape viewport at least {size}px high"
        );
        let mut out = Self::new(size, size);
        let scale = self.h as f32 / size as f32;
        for (k, dst) in out.data.iter_mut().enumerate() {
            let x = (self.w - self.h) as f32 / 2. + (k % size) as f32 * scale;
            let y = (k / size) as f32 * scale;
            // Fixed subpixel grid, same reconstruction for CPU and Studio.
            let mut sum = [0u32; 3];
            for dy in 0..N {
                for dx in 0..N {
                    let row = (y + (dy as f32 + 0.5) * scale / N as f32) as usize;
                    let col = (x + (dx as f32 + 0.5) * scale / N as f32) as usize;
                    let pixel = self.data[row * self.w + col];
                    for j in 0..3 {
                        sum[j] += (pixel[j] as u32).pow(2);
                    }
                }
            }
            *dst = sum.map(|v| (v as f32 / (N * N) as f32).sqrt().round() as u8);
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
