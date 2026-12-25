use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use std::{
    fs::File,
    io::{BufRead, BufReader, Seek},
    path::Path,
};

enum PngUse {
    Image,
    Reference,
    Capture,
}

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
    #[inline(always)]
    pub fn sample(&self, u: f32, v: f32) -> [u8; 3] {
        let x = (u * self.w as f32 - 0.5).clamp(0., (self.w - 1) as f32);
        let y = (v * self.h as f32 - 0.5).clamp(0., (self.h - 1) as f32);
        let (ix, iy) = (x as usize, y as usize);
        let (sx, sy) = (x - ix as f32, y - iy as f32);
        let row = |j: usize, c: usize| {
            let a = self.data[j * self.w + ix][c] as f32;
            let b = self.data[j * self.w + (ix + 1).min(self.w - 1)][c] as f32;
            a + (b - a) * sx
        };
        std::array::from_fn(|c| {
            let value = row(iy, c) * (1. - sy) + row((iy + 1).min(self.h - 1), c) * sy;
            let integer = value as u32;
            (integer + u32::from(value - integer as f32 >= 0.5)) as u8
        })
    }
    pub fn read(path: &Path) -> Result<Self> {
        Self::read_png(path, PngUse::Image)
    }
    pub fn decode(reader: impl BufRead + Seek) -> Result<Self> {
        Self::decode_png(reader, PngUse::Image)
    }

    pub fn reference(path: &Path) -> Result<Self> {
        Self::read_png(path, PngUse::Reference)
    }

    pub fn capture(path: &Path) -> Result<Self> {
        Self::read_png(path, PngUse::Capture)
    }

    fn read_png(path: &Path, usage: PngUse) -> Result<Self> {
        let reader = BufReader::new(File::open(path).with_context(|| path.display().to_string())?);
        Self::decode_png(reader, usage)
    }

    fn decode_png(reader: impl BufRead + Seek, usage: PngUse) -> Result<Self> {
        let mut r = png::Decoder::new(reader).read_info()?;
        let info = r.info();
        if matches!(usage, PngUse::Reference) {
            ensure!(
                (info.width, info.height) == (256, 256),
                "reference resolution mismatch"
            );
            ensure!(
                info.trns.is_none(),
                "reference must not use a transparency key"
            );
        } else if matches!(usage, PngUse::Capture) {
            ensure!(
                info.trns.is_none(),
                "capture must not use a transparency key"
            );
        }
        ensure!(
            info.width <= 4096
                && info.height <= 4096
                && info.bit_depth == png::BitDepth::Eight
                && matches!(info.color_type, png::ColorType::Rgb | png::ColorType::Rgba),
            "expected RGB(A)8 PNG <=4096px"
        );
        if info.color_type == png::ColorType::Rgb {
            let mut img = Self::new(info.width as usize, info.height as usize);
            r.next_frame(img.data.as_flattened_mut())?;
            return Ok(img);
        }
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
    pub fn encode(&self) -> Result<Vec<u8>> {
        let mut data = Vec::new();
        let mut e = png::Encoder::new(&mut data, self.w as u32, self.h as u32);
        e.set_color(png::ColorType::Rgb);
        e.set_depth(png::BitDepth::Eight);
        e.set_compression(png::Compression::Fast);
        let mut w = e.write_header()?;
        w.write_image_data(self.data.as_flattened())?;
        w.finish()?;
        Ok(data)
    }
    pub fn resolve(&self, size: usize, samples: u32) -> Result<Self> {
        let resolver = Resolver::new(self.w, self.h, size, samples)?;
        let mut result = Self::new(size, size);
        resolver.rows(self, 0, &mut result.data, size, 0..size);
        Ok(result)
    }
}

#[test]
fn captures_reject_keyed_rgb_without_requiring_reference_size() -> Result<()> {
    use std::io::Cursor;
    let mut bytes = Vec::new();
    let mut encoder = png::Encoder::new(&mut bytes, 320, 256);
    encoder.set_color(png::ColorType::Rgb);
    encoder.set_trns(vec![0, 255, 0, 0, 0, 0]);
    let mut writer = encoder.write_header()?;
    writer.write_image_data(&[255, 0, 0].repeat(320 * 256))?;
    writer.finish()?;
    let keyed = Image::decode_png(Cursor::new(&bytes), PngUse::Capture);
    assert!(matches!(keyed, Err(e) if e.to_string().contains("transparency key")));
    let rgb = Image::decode(Cursor::new(&bytes))?;
    let capture = Image::decode_png(Cursor::new(rgb.encode()?), PngUse::Capture)?;
    assert_eq!(capture.data, rgb.data);
    Ok(())
}

fn horizontal(pixels: &[[u8; 3]], cols: &[(usize, f32)]) -> [f32; 4] {
    let mut sums = [0f32; 4];
    for &(col, wx) in cols {
        for (sum, &value) in sums.iter_mut().zip(&pixels[col]) {
            *sum += (value as f32).powi(2) * wx;
        }
        sums[3] += wx;
    }
    sums
}

type Axis = Vec<Vec<(usize, f32)>>;
pub struct Resolver {
    scale: f32,
    left: f32,
    height: usize,
    samples: u32,
    cols: Axis,
    rows: Axis,
}
impl Resolver {
    pub fn new(width: usize, height: usize, size: usize, samples: u32) -> Result<Self> {
        ensure!(
            width >= height && height >= size,
            "need landscape viewport at least {size}px high"
        );
        ensure!(size == 256 && samples >= 4, "unsupported camera profile");
        let scale = height as f32 / size as f32;
        let left = (width - height) as f32 / 2.;
        // Higher sample counts converge towards the reconstruction filter.
        let kernel = |offset: f32, limit: usize| {
            if samples == 4 {
                return vec![];
            }
            (0..size)
                .map(|p| {
                    let center = offset + (p as f32 + 0.5) * scale;
                    let start = (center - 1.3 * scale).floor() as isize;
                    let end = (center + 1.3 * scale).ceil() as isize;
                    (start..end)
                        .map(|i| {
                            let delta = (i as f32 + 0.5 - center) / scale;
                            (
                                (i.max(0) as usize).min(limit - 1),
                                (-0.5 * (delta / 0.395).powi(2)).exp(),
                            )
                        })
                        .collect::<Vec<_>>()
                })
                .collect::<Vec<_>>()
        };
        Ok(Self {
            scale,
            left,
            height,
            samples,
            cols: kernel(left, width),
            rows: kernel(0., height),
        })
    }

    // Sample in global coordinates but write only the supplied output rows.
    pub fn rows(
        &self,
        src: &Image,
        start: usize,
        out: &mut [[u8; 3]],
        size: usize,
        range: std::ops::Range<usize>,
    ) {
        debug_assert_eq!(out.len(), range.len() * size);
        let first = range.start * size;
        if self.samples == 4 {
            const OFFSETS: &[u8; 256 * 256 * 8] = include_bytes!("../camera/cycles4.bin");
            let xy = |p: usize, q: u8| (p as f32 + 0.5 + q as i8 as f32 / 84.) * self.scale;
            for k in range.start * size..range.end * size {
                let mut sum = [0u32; 3];
                for pair in OFFSETS[k * 8..k * 8 + 8].chunks_exact(2) {
                    let x = ((self.left + xy(k % size, pair[0])) as usize).min(src.w - 1);
                    let y = (xy(k / size, pair[1]) as usize).min(self.height - 1);
                    let p = src.data[(y - start) * src.w + x];
                    for j in 0..3 {
                        sum[j] += (p[j] as u32).pow(2);
                    }
                }
                out[k - first] = sum.map(|s| (s as f32 * 0.25).sqrt().round() as u8);
            }
            return;
        }
        // Horizontal sums are shared by all overlapping reconstruction windows.
        // The small ring also bounds storage when scoring large Studio captures.
        let slots = (self.scale * 2.6).ceil() as usize + 3;
        let mut cached = vec![usize::MAX; slots];
        let mut scratch = vec![[0f32; 4]; slots * size];
        let mut vertical = vec![[0f32; 4]; size];
        for y in range {
            vertical.fill([0.; 4]);
            for &(row, wy) in &self.rows[y] {
                let slot = row % slots;
                let line = &mut scratch[slot * size..(slot + 1) * size];
                if cached[slot] != row {
                    let pixels = &src.data[(row - start) * src.w..(row - start + 1) * src.w];
                    if self.scale == 4. && self.left == 0. {
                        // Each group of four source pixels contributes to at most
                        // three adjacent output pixels. Empty groups cost no MACs.
                        let taps = &self.cols[1];
                        let weight: f32 = taps.iter().map(|t| t.1).sum();
                        line.fill([0., 0., 0., weight]);
                        for (i, block) in pixels.chunks_exact(4).enumerate() {
                            if block == [[0u8; 3]; 4] {
                                continue;
                            }
                            let group: [[f32; 4]; 4] = std::array::from_fn(|j| {
                                let [r, g, b] = block[j];
                                [r as f32, g as f32, b as f32, 0.].map(|v| v * v)
                            });
                            let update = |sum: &mut [f32; 4], offset: usize| {
                                let mut value = *sum;
                                for j in 0..4 {
                                    let weight = taps[offset + j].1;
                                    value =
                                        std::array::from_fn(|c| value[c] + group[j][c] * weight);
                                }
                                *sum = value;
                            };
                            if i > 0 {
                                update(&mut line[i - 1], 8);
                            }
                            update(&mut line[i], 4);
                            if i + 1 < size {
                                update(&mut line[i + 1], 0);
                            }
                        }
                        // At the two edges the original kernel repeats pixels.
                        for i in [0, size - 1] {
                            line[i] = horizontal(pixels, &self.cols[i]);
                        }
                    } else {
                        for (dst, cols) in line.iter_mut().zip(&self.cols) {
                            *dst = horizontal(pixels, cols);
                        }
                    }
                    cached[slot] = row;
                }
                for (sum, h) in vertical.iter_mut().zip(line) {
                    for j in 0..4 {
                        sum[j] += h[j] * wy;
                    }
                }
            }
            for (x, sum) in vertical.iter().enumerate() {
                if sum[0] + sum[1] + sum[2] == 0. {
                    continue;
                }
                let values: [f32; 3] = std::array::from_fn(|j| (sum[j] / sum[3]).sqrt());
                // Preserve the original accumulation order at u8 rounding ties.
                out[y * size + x - first] = if values
                    .iter()
                    .any(|v| (*v - (*v as u32) as f32 - 0.5).abs() < 0.008)
                {
                    let mut exact = [0f32; 4];
                    for &(row, wy) in &self.rows[y] {
                        for &(col, wx) in &self.cols[x] {
                            let p = src.data[(row - start) * src.w + col];
                            let weight = wx * wy;
                            for j in 0..3 {
                                exact[j] += (p[j] as f32).powi(2) * weight;
                            }
                            exact[3] += weight;
                        }
                    }
                    std::array::from_fn(|j| (exact[j] / exact[3]).sqrt().round() as u8)
                } else {
                    values.map(|v| v.round() as u8)
                };
            }
        }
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
pub fn compare<const PANEL: bool>(
    a: &Image,
    b: &Image,
    prev: Option<&(Image, Image)>,
) -> Result<(Metrics, Image)> {
    let (metrics, panel, _) = compare_motion::<PANEL>(a, b, prev)?;
    Ok((metrics, panel))
}

// Keep the pinned score unchanged. Relative error reveals missed small movements
// even when most visible pixels remain still between the two frames.
pub fn compare_motion<const PANEL: bool>(
    a: &Image,
    b: &Image,
    prev: Option<&(Image, Image)>,
) -> Result<(Metrics, Image, Option<f64>)> {
    let mut reference_motion = 0u64;
    ensure!((a.w, a.h) == (b.w, b.h), "resolution mismatch");
    if let Some((p, q)) = prev {
        ensure!(
            (a.w, a.h) == (p.w, p.h) && (p.w, p.h) == (q.w, q.h),
            "temporal mismatch"
        );
    }
    let mut panel = Image::new(if PANEL { a.w * 3 } else { 0 }, a.h);
    let (mut union, mut intersection, mut total, mut motion, mut active, mut visible) =
        (0u64, 0, 0u64, 0u64, 0, 0);
    let on = |p: [u8; 3]| p.into_iter().max().unwrap() >= 48;
    for (i, (&x, &y)) in a.data.iter().zip(&b.data).enumerate() {
        if x == [0; 3]
            && y == [0; 3]
            && prev.is_none_or(|(p, q)| p.data[i] == [0; 3] && q.data[i] == [0; 3])
        {
            continue;
        }
        let delta: [u8; 3] = std::array::from_fn(|j| x[j].abs_diff(y[j]));
        if PANEL {
            let k = i / a.w * panel.w + i % a.w;
            panel.data[k] = x;
            panel.data[k + a.w] = y;
            panel.data[k + 2 * a.w] = delta.map(|v| v.saturating_mul(4));
        }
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
                    reference_motion += u64::from(x[j].abs_diff(px[j]));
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
        (reference_motion > 0).then(|| motion as f64 / reference_motion as f64),
    ))
}
