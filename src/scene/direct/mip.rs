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
        use rayon::prelude::*;
        let mut data = vec![0; width * height * 3];
        let mut alpha = if self.alpha.is_empty() {
            vec![]
        } else {
            vec![0; width * height]
        };
        // Each task writes complete, disjoint rows. Avoid temporary planes,
        // nested pools and parallel dispatch for small textures.
        let row = |r: usize, rgb: &mut [u8], mut coverage: Option<&mut [u8]>| {
            let y = r * div;
            let h = div.min(self.height - y);
            for (i, pixel) in rgb.chunks_exact_mut(3).enumerate() {
                let x = i * div;
                let w = div.min(self.width - x);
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
                    if coverage.is_some() {
                        sum[3] += self.alpha[start..start + w]
                            .iter()
                            .map(|&a| u64::from(a))
                            .sum::<u64>();
                    }
                }
                for c in 0..3 {
                    let avg = (sum[c] / n) as usize;
                    pixel[c] = tables.map_or(avg as u8, |(_, encode)| encode[avg]);
                }
                if let Some(a) = coverage.as_deref_mut() {
                    a[i] = (sum[3] / n) as u8;
                }
            }
        };
        let stride = width * 3;
        if self.width * self.height < 512 * 512 || height < 4 {
            for (i, rgb) in data.chunks_exact_mut(stride).enumerate() {
                row(i, rgb, alpha.get_mut(i * width..(i + 1) * width))
            }
        } else if alpha.is_empty() {
            data.par_chunks_mut(stride)
                .enumerate()
                .for_each(|(i, rgb)| row(i, rgb, None));
        } else {
            data.par_chunks_mut(stride)
                .zip(alpha.par_chunks_mut(width))
                .enumerate()
                .for_each(|(i, (rgb, a))| row(i, rgb, Some(a)));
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

#[test]
fn parallel_filter_matches_individual_strips() {
    let (w, h) = (523usize, 515usize);
    for alpha in [false, true] {
        let p = Pixels {
            width: w,
            height: h,
            data: (0..3 * w * h)
                .map(|i| (i.wrapping_mul(17) ^ (i >> 8)) as u8)
                .collect(),
            alpha: if alpha {
                (0..w * h).map(|i| (i / 7) as u8).collect()
            } else {
                vec![]
            },
        };
        for s in [false, true] {
            let out = p.box_filter(8, s);
            for (i, rows) in p.data.chunks(w * 3 * 8).enumerate() {
                let single = Pixels {
                    width: w,
                    height: rows.len() / (3 * w),
                    data: rows.to_vec(),
                    alpha: if alpha {
                        p.alpha[i * 8 * w..((i + 1) * 8 * w).min(w * h)].to_vec()
                    } else {
                        vec![]
                    },
                }
                .box_filter(8, s);
                let n = out.width;
                assert_eq!(single.data, out.data[i * 3 * n..(i + 1) * 3 * n]);
                if alpha {
                    assert_eq!(single.alpha, out.alpha[i * n..(i + 1) * n]);
                }
            }
        }
    }
}
