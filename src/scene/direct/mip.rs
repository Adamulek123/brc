//! Bound retained RGB and alpha planes on large embedded material stacks.
//! Decode and reduce one image at a time when the full stack would exceed
//! the normal allowance. External images still use the ordinary read limit.
use super::{Context, Pixels, Result, ensure};
pub(super) fn divisor(
    images: &[gltf::Image],
    used: &[bool],
    alpha: &[bool],
    bin: &[u8],
) -> Result<usize> {
    const MIB: usize = 1024 * 1024;
    let mut sizes = Vec::new();
    let mut total = 0usize;
    for (i, image) in images.iter().enumerate() {
        if !used[i] {
            continue;
        }
        let gltf::image::Source::View { view, mime_type } = image.source() else {
            continue;
        };
        let raw = &bin[view.offset()..view.offset() + view.length()];
        let (w, h) = match mime_type {
            "image/jpeg" => {
                let mut jpeg =
                    zune_jpeg::JpegDecoder::new(zune_core::bytestream::ZCursor::new(raw));
                jpeg.decode_headers()?;
                jpeg.dimensions().context("missing JPEG size")?
            }
            "image/png" => {
                let header = raw.get(16..24).context("missing PNG size")?;
                (
                    u32::from_be_bytes(header[..4].try_into()?) as usize,
                    u32::from_be_bytes(header[4..].try_into()?) as usize,
                )
            }
            _ => anyhow::bail!("unsupported texture type"),
        };
        ensure!(
            (1..=4096).contains(&w) && (1..=4096).contains(&h),
            "invalid texture size"
        );
        let channels = 3 + usize::from(alpha[i]);
        total += w * h * channels;
        ensure!(total <= 512 * MIB, "texture decode work limit exceeded");
        sizes.push((w, h, channels));
    }
    let mut div = 1;
    while total > 96 * MIB {
        ensure!(div < 4096, "texture budget exceeded");
        div *= 2;
        total = sizes
            .iter()
            .map(|&(w, h, c)| w.div_ceil(div) * h.div_ceil(div) * c)
            .sum();
    }
    Ok(div)
}

// Fixed-point linear RGB avoids powf per source sample. A 4096x4096
// window of u16 texels fits in u64, including half-count rounding.
fn transfers() -> &'static ([u16; 256], Vec<u8>) {
    static TABLES: std::sync::OnceLock<([u16; 256], Vec<u8>)> = std::sync::OnceLock::new();
    TABLES.get_or_init(|| {
        let decode = std::array::from_fn(|i| {
            let x = i as f64 / 255.;
            let y = if x <= 0.04045 {
                x / 12.92
            } else {
                ((x + 0.055) / 1.055).powf(2.4)
            };
            (65535. * y).round() as u16
        });
        let encode = (0..=65535)
            .map(|i| {
                let x = i as f64 / 65535.;
                let y = if x <= 0.0031308 {
                    x * 12.92
                } else {
                    1.055 * x.powf(1. / 2.4) - 0.055
                };
                (255. * y).round() as u8
            })
            .collect();
        (decode, encode)
    })
}

impl Pixels {
    pub(super) fn reduced(self, div: usize, srgb: bool) -> Self {
        if div == 1 {
            return self;
        }
        self.box_filter(div, srgb)
    }

    fn box_filter(&self, div: usize, srgb: bool) -> Self {
        let tables = srgb.then(transfers);
        let width = self.width.div_ceil(div);
        let height = self.height.div_ceil(div);
        let mut data = Vec::with_capacity(width * height * 3);
        let mut alpha = Vec::with_capacity(if self.alpha.is_empty() {
            0
        } else {
            width * height
        });
        for y in (0..self.height).step_by(div) {
            for x in (0..self.width).step_by(div) {
                let w = div.min(self.width - x);
                let h = div.min(self.height - y);
                let n = (w * h) as u64;
                let mut sum = [n / 2; 4];
                for row in y..y + h {
                    let start = row * self.width + x;
                    for p in self.data[3 * start..3 * (start + w)].chunks_exact(3) {
                        for c in 0..3 {
                            sum[c] += tables.map_or(u64::from(p[c]), |(decode, _)| {
                                u64::from(decode[p[c] as usize])
                            });
                        }
                    }
                    if !self.alpha.is_empty() {
                        sum[3] += self.alpha[start..start + w]
                            .iter()
                            .map(|&a| u64::from(a))
                            .sum::<u64>();
                    }
                }
                for c in &sum[..3] {
                    let avg = (c / n) as usize;
                    data.push(tables.map_or(avg as u8, |(_, encode)| encode[avg]));
                }
                if !self.alpha.is_empty() {
                    alpha.push((sum[3] / n) as u8);
                }
            }
        }
        Self {
            width,
            height,
            data,
            alpha,
        }
    }
}

// Keep filtered images local to one tile. For an anisotropic footprint
// choose the shorter axis to avoid discarding detail along that direction.
pub(super) fn filtered(
    material: &super::Material,
    images: &[Option<Pixels>],
    width: usize,
) -> Vec<(super::Map, Pixels)> {
    use super::Vec2;
    let span = if material.min.min_element() < -0.0001 || material.max.max_element() > 1.0001 {
        (material.max - material.min).max(Vec2::splat(1e-4))
    } else {
        Vec2::ONE
    };
    let mut budget = 8 * 1024 * 1024;
    let mut filtered = Vec::new();
    for map in material.textures() {
        if map.nearest
            || map.point_minification
            || (map.transform.is_none() && material.normal.is_none() && material.mr.is_none())
            || filtered.iter().any(|(m, _)| *m == map)
        {
            continue;
        }
        let image = images[map.index].as_ref().expect("referenced image");
        let size = Vec2::new(image.width as f32, image.height as f32);
        let matrix = map.transform.unwrap_or_default().matrix2;
        let minification = ((size * matrix.x_axis).length() * span.x)
            .min((size * matrix.y_axis).length() * span.y)
            / (width - 4) as f32;
        if minification < 4. {
            continue;
        }
        // The bilinear atlas sample already blends two neighboring mip
        // texels per axis. Preserve one more octave of color detail before
        // interpolation to reduce averaging across unrelated UV islands.
        let div = 1usize << ((minification as usize).ilog2().min(12) - u32::from(map.srgb));
        let bytes = image.width.div_ceil(div)
            * image.height.div_ceil(div)
            * (3 + usize::from(!image.alpha.is_empty()));
        if bytes <= budget {
            budget -= bytes;
            filtered.push((map, image.box_filter(div, map.srgb)));
        }
    }
    filtered
}

#[test]
fn box_filter_preserves_partial_edges_and_optional_alpha() {
    let image = Pixels {
        width: 3,
        height: 2,
        data: vec![
            0, 10, 20, 1, 11, 21, 100, 200, 244, 2, 12, 22, 3, 13, 23, 101, 201, 245,
        ],
        alpha: vec![0, 0, 255, 255, 255, 255],
    }
    .reduced(2, false);
    assert_eq!((image.width, image.height), (2, 1));
    assert_eq!(image.data, [2, 12, 22, 101, 201, 245]);
    assert_eq!(image.alpha, [128, 255]);
    let rgb = Pixels {
        alpha: vec![],
        ..image
    }
    .reduced(4, false);
    assert_eq!(rgb.data, [52, 107, 134]);
    assert!(rgb.alpha.is_empty());
}

#[test]
fn srgb_reductions_average_linear_light_and_keep_alpha_linear() {
    let image = Pixels {
        width: 2,
        height: 1,
        data: vec![0, 0, 0, 255, 255, 255],
        alpha: vec![0, 255],
    };
    let color = image.box_filter(2, true);
    assert_eq!(color.data, [188; 3]);
    assert_eq!(color.alpha, [128]);
    assert_eq!(image.box_filter(2, false).data, [128; 3]);
}
