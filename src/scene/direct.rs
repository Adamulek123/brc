//! Static GLB path with embedded geometry and embedded or local textures.
mod coat;
pub(crate) mod compare;
mod filter;
mod layers;
mod layout;
mod mip;
#[cfg(test)]
mod optics_tests;
pub(super) mod pattern;
mod source_angles;
pub(super) mod strips;
pub(super) mod surface;
mod texture_png;
mod tint;
use super::{Group, Object, Stage, Tile};
use crate::automation::glb::{
    known_layer, valid_image_uri, valid_indices, valid_uv, validate_accessors,
};
use anyhow::{Context, Result, bail, ensure};
use glam::{Mat3, Mat4, Vec2, Vec3};
use layers::{Layers, Map, Sample, texture};
use pattern::{byte, packed_normal, srgb};
use rayon::prelude::*;
use serde_json::{Value, json};
use std::{collections::BTreeMap, fs, path::Path};

pub(super) const SMALL_FIT_BYTES: usize = 384 * 1024;

pub(super) struct Import {
    pub stage: Stage,
    pub atlas: Vec<u8>,
    pub samples: std::sync::Arc<[Vec<[f32; 6]>]>,
}

impl Import {
    pub fn save(&self, dir: &Path) -> Result<()> {
        fs::create_dir(dir)?;
        write_samples(dir, &self.samples)?;
        fs::write(dir.join("atlas.bin"), &self.atlas)?;
        fs::write(dir.join("scene.brcstage"), serde_json::to_vec(&self.stage)?)?;
        Ok(())
    }
}

pub(super) fn write_samples(dir: &Path, samples: &[Vec<[f32; 6]>]) -> Result<()> {
    for (index, vertices) in samples.iter().enumerate() {
        let bytes: Vec<u8> = vertices
            .as_flattened()
            .iter()
            .flat_map(|x| x.to_le_bytes())
            .collect();
        fs::write(dir.join(format!("{index}-0.bin")), bytes)?;
    }
    Ok(())
}

struct Pixels {
    width: usize,
    height: usize,
    data: Vec<u8>,
    alpha: Vec<u8>,
}
impl Pixels {
    fn read(
        image: gltf::Image<'_>,
        bin: &[u8],
        root: &Path,
        budget: &std::sync::atomic::AtomicUsize,
        dependency: &mut Option<Value>,
        keep_alpha: bool,
        div: usize,
    ) -> Result<Self> {
        let contents;
        let (raw, mime_type) = match image.source() {
            gltf::image::Source::View { view, mime_type } => (
                &bin[view.offset()..view.offset() + view.length()],
                mime_type,
            ),
            gltf::image::Source::Uri { uri, .. } => {
                ensure!(valid_image_uri(uri), "expected relative image path");
                let path = root.join(uri).canonicalize()?;
                ensure!(
                    path.starts_with(root)
                        && path.is_file()
                        && path.metadata()?.len() <= 64 * 1024 * 1024,
                    "unsafe or oversized image"
                );
                let mime = match path
                    .extension()
                    .and_then(|v| v.to_str())
                    .unwrap_or_default()
                    .to_ascii_lowercase()
                    .as_str()
                {
                    "png" => "image/png",
                    "jpg" | "jpeg" => "image/jpeg",
                    _ => bail!("unsupported local image"),
                };
                contents = fs::read(path)?;
                *dependency = Some(json!({
                    "index": image.index(), "uri": uri, "sha256": crate::hash(&contents)
                }));
                (contents.as_slice(), mime)
            }
        };
        let reserve = |width: usize, height: usize| -> Result<()> {
            use std::sync::atomic::Ordering;
            mip::check_dimensions(width, height)?;
            let n = width.div_ceil(div) * height.div_ceil(div) * (3 + usize::from(keep_alpha));
            ensure!(
                budget.fetch_add(n, Ordering::Relaxed) + n <= 96 * 1024 * 1024,
                "texture budget exceeded"
            );
            Ok(())
        };
        match mime_type {
            "image/jpeg" => {
                let mut jpeg =
                    zune_jpeg::JpegDecoder::new(zune_core::bytestream::ZCursor::new(raw));
                jpeg.decode_headers()?;
                let (width, height) = jpeg.dimensions().context("missing JPEG size")?;
                reserve(width, height)?;
                let mut data = jpeg.decode()?;
                if data.len() == width * height {
                    data = data.into_iter().flat_map(|x| [x; 3]).collect();
                }
                ensure!(data.len() == width * height * 3, "expected RGB image");
                Ok(Self {
                    width,
                    height,
                    data,
                    alpha: vec![],
                })
            }
            "image/png" => {
                let mut decoder = png::Decoder::new(std::io::Cursor::new(raw));
                decoder.set_transformations(png::Transformations::EXPAND);
                let mut reader = decoder.read_info()?;
                let (width, height) = reader.info().size();
                let (width, height) = (width as usize, height as usize);
                reserve(width, height)?;
                let (color, depth) = reader.output_color_type();
                ensure!(depth == png::BitDepth::Eight, "expected 8-bit texture");
                use png::ColorType::*;
                if matches!(color, Rgb | Rgba)
                    && !(color == Rgba && keep_alpha)
                    && let Some(data) = texture_png::decode(raw, width, height, color.samples())
                {
                    return Ok(Self {
                        width,
                        height,
                        data,
                        alpha: vec![],
                    });
                }
                let mut data = vec![0; reader.output_buffer_size().context("PNG too large")?];
                let info = reader.next_frame(&mut data)?;
                ensure!(
                    info.width as usize == width && info.height as usize == height,
                    "unexpected PNG frame size"
                );
                let channels = color.samples();
                let alpha = if keep_alpha && matches!(color, Rgba | GrayscaleAlpha) {
                    data.chunks_exact(channels)
                        .map(|p| p[channels - 1])
                        .collect()
                } else {
                    vec![]
                };
                match color {
                    Rgb => {}
                    Rgba => {
                        for i in 0..width * height {
                            data.copy_within(4 * i..4 * i + 3, 3 * i);
                        }
                        data.truncate(3 * width * height);
                        data.shrink_to_fit();
                    }
                    Grayscale | GrayscaleAlpha => {
                        data = data
                            .chunks_exact(channels)
                            .flat_map(|p| [p[0]; 3])
                            .collect();
                    }
                    Indexed => bail!("unexpanded palette"),
                }
                Ok(Self {
                    width,
                    height,
                    data,
                    alpha,
                })
            }
            _ => bail!("unsupported texture type"),
        }
    }

    #[inline]
    fn axis(uv: f32, len: usize) -> (usize, usize, f32) {
        let x = uv * len as f32 - 0.5;
        let x = if x >= 0. && x < len as f32 {
            x
        } else {
            x.rem_euclid(len as f32)
        };
        let i = (x as usize).min(len - 1);
        (i, if i + 1 == len { 0 } else { i + 1 }, x - i as f32)
    }

    #[inline]
    fn sample<const ALPHA: bool>(
        &self,
        uv: Vec2,
        nearest: bool,
        linearize: Option<&[f32; 256]>,
        bridge: Option<(Option<usize>, Option<usize>, usize)>,
    ) -> Vec3 {
        let (i, u, fx) = Self::axis(uv.x, self.width);
        let (j, v, fy) = Self::axis(uv.y, self.height);
        let get = |a, b| {
            let k: usize = 3 * (a + b * self.width);
            if ALPHA {
                return Vec3::splat(self.alpha[k / 3] as f32);
            }
            let channel = |x: u8| match linearize {
                Some(table) => table[x as usize],
                None => x as f32,
            };
            Vec3::new(
                channel(self.data[k]),
                channel(self.data[k + 1]),
                channel(self.data[k + 2]),
            )
        };
        let value = if let Some((col, row, side)) = bridge {
            // Blender indexes from the bottom. Exact rational texel centers
            // resolve ties in the opposite direction on the vertical axis.
            let x = col.map_or_else(
                || if fx >= 0.5 { u } else { i },
                |col| (2 * col + 1) * self.width / (2 * side),
            );
            let y = row.map_or_else(
                || if fy > 0.5 { v } else { j },
                |row| self.height - 1 - (2 * (side - row) - 1) * self.height / (2 * side),
            );
            get(x, y)
        } else if nearest {
            get(if fx >= 0.5 { u } else { i }, if fy >= 0.5 { v } else { j })
        } else {
            let row = |b| get(i, b).lerp(get(u, b), fx);
            row(j).lerp(row(v), fy)
        };
        if linearize.is_some() {
            value
        } else {
            value / 255.
        }
    }
}

fn linear(x: f32) -> f32 {
    if x <= 0.04045 {
        x / 12.92
    } else {
        ((x + 0.055) / 1.055).powf(2.4)
    }
}

pub(super) fn decode_table() -> &'static [f32; 256] {
    static TABLE: std::sync::OnceLock<[f32; 256]> = std::sync::OnceLock::new();
    TABLE.get_or_init(|| std::array::from_fn(|i| linear(i as f32 / 255.)))
}

// The target shares a color between reflection and emission. Preserve the
// brighter component per channel, then solve min ||mask * color - glow||².
fn emissive_tint(surface: Vec3, glow: Vec3) -> (Vec3, f32) {
    let color = surface.max(glow);
    (color, emission_mask(color, glow))
}

fn emission_mask(color: Vec3, glow: Vec3) -> f32 {
    (color.dot(glow) / color.length_squared().max(f32::MIN_POSITIVE)).clamp(0., 1.)
}

// For emission-dominated colors the shared tint will also reflect incident
// light. Blend toward a Lambertian surface under unit irradiance, weighting
// the remaining headroom by the ratio of unused to combined energy.
// Fit the mask to the actual sRGB bytes, not the pre-quantization color.
fn luminous_surface(surface: Vec3, glow: Vec3, original: ([u8; 3], u8)) -> ([u8; 3], u8) {
    let headroom = (Vec3::ONE - glow) / (Vec3::ONE + glow);
    let tint = glow + std::f32::consts::FRAC_1_PI * headroom * (surface - glow);
    let rgb = tint.to_array().map(|x| byte(srgb(x)));
    let decode = decode_table();
    let linear = |rgb: [u8; 3]| Vec3::from_array(rgb.map(|i| decode[i as usize]));
    let encoded = linear(rgb);
    let mask = byte(emission_mask(encoded, glow));
    // At high emission the original tint can already be exact. Compare
    // both quantized masks and colors against the authored linear glow.
    let error = |color: Vec3, mask: u8| {
        (color * (f32::from(mask) / 255.) - glow)
            .abs()
            .element_sum()
    };
    if error(encoded, mask) < error(linear(original.0), original.1) {
        (rgb, mask)
    } else {
        original
    }
}

#[derive(Clone, Copy)]
struct PaintOptions {
    blender_atlas: bool,
    adaptive: bool,
    backlit_atlas: bool,
}
const ADAPTIVE: PaintOptions = PaintOptions {
    blender_atlas: false,
    adaptive: true,
    backlit_atlas: false,
};

struct Material {
    tint: Option<tint::Field>,
    base: Vec3,
    alpha: u8,
    color: Option<Map>,
    mr: Option<Map>,
    normal: Option<Map>,
    ao: Option<Map>,
    occlusion_strength: f32,
    ignored_ao: bool,
    emissive: Option<Map>,
    emission: Vec3,
    strength: f32,
    metal: f32,
    rough: f32,
    layers: Layers,
    min: Vec2,
    max: Vec2,
    name: String,
    sides: bool,
}

impl Material {
    fn glow(
        &self,
        emissive: Option<Sample<'_>>,
        uv: Vec2,
        bridge: layers::Bridge,
        decode: &[f32; 256],
    ) -> Vec3 {
        let glow = self.emission
            * emissive.map_or(Vec3::ONE, |i| i.rgb(uv, Some(decode), bridge))
            * self.layers.emissive_strength;
        glow / glow.max_element().max(1.)
    }

    // The bridge leaves AO disconnected. On backlit assemblies baking
    // indirect shadows into the directly lit tint darkens illuminated trim.
    fn active_ao(&self, options: PaintOptions) -> Option<f32> {
        self.ao
            .filter(|_| !self.ignored_ao && !options.blender_atlas && !options.backlit_atlas)
            .map(|_| self.occlusion_strength)
    }

    fn textured_volume(&self, images: &[Option<Pixels>]) -> bool {
        // Adding a constant white texture to either binding must not
        // activate the response for a uniform material. Only roughness
        // (green) matters here, even if the image also carries occlusion.
        let varying = |map: Map, roughness: bool| {
            let data = &images[map.index].as_ref().expect("referenced image").data;
            data.chunks_exact(3).skip(1).any(|p| {
                if roughness {
                    p[1] != data[1]
                } else {
                    p != &data[..3]
                }
            })
        };
        self.layers.uniform_volume()
            && self.layers.is_dielectric_sheet_or_solid()
            && self.color.is_some_and(|m| varying(m, false))
            && self.mr.is_some_and(|m| varying(m, true))
    }

    fn coated_panel(&self, options: PaintOptions) -> bool {
        options.backlit_atlas
            && self.layers.backlit_coating
            && self.layers.emissive_strength > 0.
            && self.layers.coat > 0.
            && self.layers.transmission > 0.
    }

    // A transmissive dielectric diverts some incident light away from
    // diffuse reflection. Straight alpha alone leaves the remaining surface
    // fully diffuse, particularly on deeply tinted solids. Use part of the
    // target specular lobe to carry that tint. Backlit assemblies estimate
    // transmitted radiance through the glow mask instead.
    fn glass_reflection(&self, options: PaintOptions) -> bool {
        options.adaptive
            && !options.blender_atlas
            && !options.backlit_atlas
            && self.layers.is_dielectric_sheet_or_solid()
            && (self.metal < 1. || self.mr.is_some())
            && (self.emission == Vec3::ZERO || self.layers.emissive_strength == 0.)
    }

    fn new(m: gltf::Material<'_>, file: &gltf::Document, factor: glam::Vec4) -> Result<Self> {
        let p = m.pbr_metallic_roughness();
        let base = p.base_color_factor();
        let metal = p.metallic_factor();
        let rough = p.roughness_factor();
        ensure!(
            base.iter().all(|c| (0.0..=1.0).contains(c)),
            "invalid base color"
        );
        ensure!((0.0..=1.0).contains(&metal), "invalid metallic factor");
        ensure!((0.0..=1.0).contains(&rough), "invalid roughness factor");
        let layers = Layers::new(&m, file, base[3] * factor.w)?;
        let alpha = layers.opacity(1.);
        let emission = Vec3::from_array(m.emissive_factor());
        let ao = m.occlusion_texture();
        let occlusion_strength = ao.as_ref().map_or(0., |t| t.strength());
        ensure!(
            emission.min_element() >= 0.
                && emission.max_element() <= 1.
                && (0.0..=1.0).contains(&occlusion_strength),
            "invalid AO or emission factor"
        );
        let normal = m.normal_texture();
        let tex = |info: gltf::texture::Info<'_>| {
            let transform = info.texture_transform();
            let set = transform
                .as_ref()
                .and_then(|v| v.tex_coord())
                .unwrap_or_else(|| info.tex_coord());
            let mut map = texture(info.texture(), set, None)?;
            if let Some(t) = transform {
                map.transform(t.offset(), t.rotation(), t.scale())?;
            }
            Ok::<_, anyhow::Error>(map)
        };
        Ok(Self {
            tint: None,
            base: Vec3::from_slice(&base) * factor.truncate(),
            alpha,
            color: p.base_color_texture().map(tex).transpose()?.map(Map::color),
            mr: p.metallic_roughness_texture().map(tex).transpose()?,
            strength: normal.as_ref().map_or(1., |n| n.scale()),
            normal: normal
                .map(|n| {
                    texture(
                        n.texture(),
                        n.tex_coord(),
                        n.extension_value("KHR_texture_transform"),
                    )
                })
                .transpose()?,
            emission,
            emissive: m.emissive_texture().map(tex).transpose()?.map(Map::color),
            occlusion_strength,
            ignored_ao: false,
            ao: ao
                .map(|t| {
                    texture(
                        t.texture(),
                        t.tex_coord(),
                        t.extension_value("KHR_texture_transform"),
                    )
                })
                .transpose()?,
            metal,
            rough,
            layers,
            min: Vec2::splat(f32::INFINITY),
            max: Vec2::splat(f32::NEG_INFINITY),
            name: m.name().unwrap_or("<default>").to_owned(),
            sides: m.double_sided(),
        })
    }

    fn textures(&self) -> impl Iterator<Item = Map> {
        [self.color, self.mr, self.normal, self.ao, self.emissive]
            .into_iter()
            .flatten()
            .chain(self.layers.textures())
    }

    fn panel_images(
        &self,
        panel: &super::panels::Plan,
        images: &[Option<Pixels>],
        width: usize,
        height: usize,
    ) -> Option<Vec<(Map, Pixels)>> {
        if panel.shelves.is_empty() {
            return None;
        }
        let repeat = self.min.min_element() < -0.0001 || self.max.max_element() > 1.0001;
        let coord = |p: Vec2| {
            if repeat {
                self.min + p * (self.max - self.min)
            } else {
                p
            }
        };
        let mut maps = Vec::new();
        for map in self.textures() {
            if map.transform.is_some() || map.nearest || map.point_minification {
                return None;
            }
            if maps.iter().any(|(m, _)| *m == map) {
                continue;
            }
            let src = images[map.index].as_ref()?;
            let alpha = !src.alpha.is_empty();
            // Associate alpha only for the base binding that actually uses
            // it. Data channels can share an RGBA image with a cutout.
            if alpha
                && (Some(map) != self.color
                    || !self.layers.alpha_maps(self.color).any(|m| m == map)
                    || self.textures().filter(|m| m.index == map.index).count() != 1)
            {
                return None;
            }
            let mut out = Pixels {
                width,
                height,
                data: vec![0; width * height * 3],
                alpha: if alpha {
                    vec![0; width * height]
                } else {
                    vec![]
                },
            };
            for shelf in &panel.shelves {
                let [x, y, r, b] = shelf.bounds;
                let chart = filter::chart(
                    src,
                    coord(shelf.lo).to_array(),
                    coord(shelf.hi).to_array(),
                    r - x,
                    b - y,
                )?;
                for j in y.saturating_sub(1)..(b + 1).min(height) {
                    for i in x.saturating_sub(1)..(r + 1).min(width) {
                        let k = (j.clamp(y, b - 1) - y) * (r - x) + i.clamp(x, r - 1) - x;
                        let target = j * width + i;
                        out.data[target * 3..target * 3 + 3]
                            .copy_from_slice(&chart.data[k * 3..k * 3 + 3]);
                        if alpha {
                            out.alpha[target] = chart.alpha[k];
                        }
                    }
                }
            }
            maps.push((map, out));
        }
        Some(maps)
    }

    fn paint(
        &self,
        images: &[Option<Pixels>],
        [width, height]: [usize; 2],
        colors: &[Vec3],
        options: PaintOptions,
        filter: bool,
        (panel, relief): (Option<&super::panels::Plan>, Option<&super::relief::Plan>),
    ) -> Vec<[u8; 10]> {
        let PaintOptions {
            blender_atlas,
            adaptive,
            backlit_atlas,
        } = options;
        let glass_reflection = self.glass_reflection(options);
        // Only change fitted candidates. Leave the automatic control, the
        // bridge, layered materials and spatially varying tints untouched.
        let fit_emission = filter
            && adaptive
            && !blender_atlas
            && !backlit_atlas
            && self.emission != Vec3::ZERO
            && self.metal == 0.
            && self.layers.simple()
            && self.layers.opaque(false)
            && self.layers.coat == 0.
            && self.layers.sheen == Vec3::ZERO
            && self.textures().next().is_none()
            && colors.is_empty();
        let coated = self.coated_panel(options);
        // Only smooth, untextured, untinted dielectrics have a known
        // white specular response at every texel. Keep mapped glass,
        // cutouts and solids on their respective existing paths.
        let clear_sheet = glass_reflection
            && self.layers.clear_sheet()
            && self.base == Vec3::ONE
            && self.metal == 0.
            && self.rough == 0.
            && self.textures().next().is_none()
            && colors.is_empty();
        let span = (self.max - self.min).max(Vec2::splat(1e-4));
        let repeat = self.min.min_element() < -0.0001 || self.max.max_element() > 1.0001;
        let painted_metal = adaptive
            && !blender_atlas
            && !backlit_atlas
            && self.layers.coat > 0.
            && self.layers.transmission == 0.
            && self.emission == Vec3::ZERO;
        let unresolved = painted_metal
            && coat::undersampled(
                self.normal,
                if repeat { span } else { Vec2::ONE },
                [width, height],
            );
        let sheets = panel.and_then(|plan| self.panel_images(plan, images, width - 4, height - 4));
        let filtered_panel = sheets.is_some();
        let mips = if let Some(maps) = sheets {
            maps
        } else if filter && !blender_atlas && panel.is_none() && relief.is_none() {
            mip::filtered(self, images, [width, height])
        } else {
            Vec::new()
        };
        let image = |id: Option<Map>| id.map(|m| Sample::new(m, images, &mips));
        let (color, mr, normal) = (image(self.color), image(self.mr), image(self.normal));
        let (ao, emissive) = (image(self.ao), image(self.emissive));
        let strength = self.active_ao(options).unwrap_or_default();
        let composite = !colors.is_empty()
            || strength > 0.
            || self.emission != Vec3::ZERO
            || self.layers.composite();
        let sheen = self.layers.sheen;
        let tint = sheen.max_element();
        let decode = decode_table();
        let transfer: [[u8; 256]; 3] = if composite {
            [[0; 256]; 3]
        } else {
            std::array::from_fn(|c| {
                let encode = |i: usize| {
                    let x = decode[i] * self.base[c];
                    byte(srgb(x + (sheen[c] - x * tint) * 0.15))
                };
                // Without a base map every lookup uses white, even when
                // other bindings vary across the tile.
                if color.is_none() {
                    [encode(255); 256]
                } else {
                    std::array::from_fn(encode)
                }
            })
        };
        let textured_volume = glass_reflection && self.textured_volume(images);
        let paint = |uv: Vec2, bridge, tint: Vec3| {
            let m = mr.map_or(Vec3::ONE, |i| i.rgb(uv, None, bridge));
            let n = packed_normal(normal.map(|i| i.rgb(uv, None, bridge)), self.strength);
            // Keep the existing base filter and byte quantization independent
            // of AO and emission. Apply the composite in linear light.
            let c = color.map_or(Vec3::ONE, |i| i.rgb(uv, None, bridge));
            let indices = c.to_array().map(|x| byte(x) as usize);
            let pigment = || self.base * Vec3::from_array(indices.map(|i| decode[i])) * tint;
            let sheen = self.layers.sheen_color(uv, bridge, decode, &image);
            let (rgb, mut mask) = if composite {
                let occlusion = if strength == 0. {
                    1.
                } else if self.ao == self.mr {
                    m.x
                } else {
                    ao.map_or(1., |i| i.rgb(uv, None, bridge).x)
                };
                let visibility = 1. + strength * (occlusion - 1.);
                let shaded = self
                    .layers
                    .shade(pigment(), sheen, uv, bridge, decode, &image)
                    * visibility;
                // As in the Blender bridge the runtime has one shared tint
                // and a scalar mask. Occlusion never attenuates emission.
                let glow = self.glow(emissive, uv, bridge, decode);
                let backlit = panel.is_some()
                    || (adaptive
                        && self.layers.backlit_coating
                        && self.layers.transmission > 0.
                        && self.layers.coat > 0.);
                let (c, peak) = if backlit_atlas
                    && self.emission != Vec3::ZERO
                    && self.layers.emissive_strength > 0.
                {
                    // Coated luminous panes already include transmitted light
                    // in the glow. Apply interface loss only to the surface.
                    let surface = if backlit {
                        shaded * self.layers.slab_throughput
                    } else {
                        shaded
                    };
                    emissive_tint(surface, glow)
                } else {
                    let peak = glow.max_element();
                    if backlit {
                        let mask = if adaptive {
                            (peak / shaded.max_element().max(f32::EPSILON)).min(1.)
                        } else {
                            peak
                        };
                        (shaded, mask)
                    } else {
                        (shaded * (1. - peak) + glow, peak)
                    }
                };
                let original = (c.to_array().map(|x| byte(srgb(x))), byte(peak));
                if fit_emission
                    && !backlit
                    // A single bright channel can still be weaker than the
                    // surface across linear RGB. Keep its lit tint in that case.
                    && peak > shaded.max_element()
                    && glow.element_sum() > shaded.element_sum()
                    && shaded.cross(glow).length_squared() > f32::EPSILON
                {
                    luminous_surface(shaded, glow, original)
                } else {
                    original
                }
            } else {
                (
                    std::array::from_fn::<_, 3, _>(|k| transfer[k][indices[k]]),
                    0,
                )
            };
            let rough = m.y * self.rough;
            let f0 = (filter && !blender_atlas && self.layers.coat > 0.).then(|| {
                let metal = m.z * self.metal;
                let albedo = pigment().max_element();
                0.04 * (1. - metal) + albedo * metal
            });
            let (alpha, transmitted) =
                self.layers
                    .optics(color, uv, bridge, &image, adaptive, self.base * tint);
            let (rgb, alpha) = if clear_sheet && rgb == [255; 3] {
                // A white, fully metallic proxy reflects the entire alpha
                // fraction. Split the energy correction evenly between
                // coverage and linear tint: A*g*g = slab reflectance.
                let reflected = (1. - self.layers.slab_throughput) * 255.;
                let gain = (reflected / f32::from(alpha).max(1.)).min(1.).sqrt();
                if gain == 0. {
                    (rgb, 0)
                } else if self.sides {
                    // A second visible face can compound the attenuation.
                    // Give its tint half the log correction and solve for
                    // coverage to retain the same reflected energy.
                    let tint = gain.sqrt();
                    (
                        [byte(srgb(tint)); 3],
                        (reflected.min(f32::from(alpha)) / tint).round() as u8,
                    )
                } else {
                    (
                        [byte(srgb(gain)); 3],
                        (f32::from(alpha) * gain).round() as u8,
                    )
                }
            } else {
                (rgb, alpha)
            };
            let mut volume = None;
            let mut rgb =
                if glass_reflection && mask == 0 && m.z * self.metal == 0. && transmitted > 0. {
                    let linear = Vec3::from_array(rgb.map(|i| decode[i as usize]));
                    let adjusted = self
                        .layers
                        .solid_tint(linear, transmitted)
                        .unwrap_or(linear);
                    let adjusted = if textured_volume {
                        let (c, weight) = self.layers.volume_response(adjusted, rough, transmitted);
                        volume = Some(weight);
                        c
                    } else {
                        adjusted
                    };
                    adjusted.to_array().map(|x| byte(srgb(x)))
                } else {
                    rgb
                };
            let metal = m.z * self.metal;
            let mut metal = if glass_reflection {
                metal + (1. - metal) * volume.unwrap_or(transmitted)
            } else {
                metal
            };
            let rough = self
                .layers
                .specular_width(rough, metal, uv, bridge, &image, decode);
            let (mut width, coat, outer) =
                self.layers.roughness(rough, f0, sheen, uv, bridge, &image);
            let n = if painted_metal && coat > 0. && metal > 0. {
                let base = pigment();
                let (mut weight, normal) = coat::flatten(base, metal, coat, outer, n, unresolved);
                let neutral_coat = unresolved && self.color.is_none() && !composite;
                // Approximate a smooth dielectric coat on unresolved metallic
                // flakes. Pigment is attenuated twice, entering and leaving.
                // Keep a small neutral return for the removed metallic energy.
                if neutral_coat && weight > 0. && weight < metal {
                    let f0 = 0.04_f32;
                    let share = metal / weight - 1.;
                    // Average Schlick's grazing term over incident
                    // directions with cosine weighting. Energy returning
                    // through either interface includes a neutral lobe.
                    let mean = f0 + (1. - f0) / 21.;
                    // The exit interface is approximated at normal incidence.
                    let transfer = (1. - share * mean) * (1. - share * f0);
                    weight = metal / (1. + share * transfer);
                    let neutral = (metal - weight) * f0 * ((f0 + mean) / 2.).sqrt();
                    rgb = base.to_array().map(|x| byte(srgb(x * transfer + neutral)));
                }
                metal = if neutral_coat {
                    coat::neutral_weight(base, metal, coat, outer, weight)
                } else {
                    weight
                };
                normal
            } else {
                n
            };
            if coated && transmitted * coat > 0. {
                // A transmitting substrate contributes less diffuse return.
                // Favor the outer lobe and use a bounded perceptual proxy
                // for slab reflectance, without changing coverage or tint.
                let pane = transmitted * coat;
                let reflection = (1. - self.layers.slab_throughput).sqrt();
                metal += (1. - metal) * pane * reflection;
                width += (outer - width) * pane * (1. - reflection);
                // Approximate light from the paired side by a diffuse
                // hemisphere's mean cosine. Never create glow on dark lead.
                mask = (mask as f32 * (1. + 0.5 * pane)).round() as u8;
                if filtered_panel {
                    let pigment = Vec3::from_array(rgb.map(|c| decode[c as usize]));
                    let peak = *rgb.iter().max().unwrap() as f32 / 255.;
                    let (tint, specular, emission) =
                        coat::backlit(pigment, peak, mask, metal, self.layers.slab_throughput);
                    rgb = tint.to_array().map(|x| byte(srgb(x)));
                    metal = specular;
                    width *= 1. + 0.3 * (mask as f32 * (6. / 255.)).min(1.);
                    mask = byte(emission);
                }
            }
            [
                rgb[0],
                rgb[1],
                rgb[2],
                alpha,
                byte(n.x),
                byte(n.y),
                byte(n.z),
                byte(metal),
                byte(width),
                mask,
            ]
        };
        if colors.is_empty() && self.textures().next().is_none() {
            return vec![paint(Vec2::ZERO, None, Vec3::ONE); width * height];
        }
        let mut pixels = vec![[0u8; 10]; width * height];
        let w = width - 4;
        let center =
            |p: usize, extent: usize| (p.clamp(2, extent + 1) as f32 - 1.5) / extent as f32;
        // The shortcut reuses every channel except RGB. Pigment can alter
        // slab coverage and the coated metal lobe.
        let variable_optics = (adaptive && self.layers.transmissive_solid())
            || ((filter || painted_metal) && self.layers.coat > 0. && self.metal > 0.);
        if width == height
            && !repeat
            && !blender_atlas
            && !composite
            && mr.is_none()
            && normal.is_none()
            && self.layers.simple()
            && !variable_optics
            && let Some(Sample { img, map }) = color
            && map.transform.is_none()
        {
            let axis = |a, len| Pixels::axis(center(a, w), len);
            let cols = (0..width).map(|i| axis(i, img.width)).collect::<Vec<_>>();
            let fixed = paint(Vec2::ZERO, None, Vec3::ONE);
            pixels
                .par_chunks_mut(width)
                .enumerate()
                .for_each(|(y, row)| {
                    let (j, v, fy) = axis(y, img.height);
                    let get = |x: usize, y: usize| {
                        let p = 3 * (y * img.width + x);
                        let d = &img.data[p..p + 3];
                        Vec3::new(d[0] as f32, d[1] as f32, d[2] as f32)
                    };
                    for (p, &(i, u, fx)) in row.iter_mut().zip(&cols) {
                        let sample = |b| get(i, b).lerp(get(u, b), fx);
                        let rgb = if map.nearest {
                            get(if fx >= 0.5 { u } else { i }, if fy >= 0.5 { v } else { j })
                        } else {
                            sample(j).lerp(sample(v), fy)
                        } / 255.;
                        *p = fixed;
                        for c in 0..3 {
                            p[c] = transfer[c][byte(rgb[c]) as usize];
                        }
                    }
                });
            return pixels;
        }
        pixels
            .par_chunks_mut(width)
            .enumerate()
            .for_each(|(y, row)| {
                let v = center(y, height - 4);
                for (x, pixel) in row.iter_mut().enumerate() {
                    let uv = Vec2::new(center(x, w), v);
                    let bridge = blender_atlas.then(|| {
                        let coord = |a: usize, k: usize| {
                            // Integer translations of a unit tile must resolve
                            // the same exact ties as the original tile.
                            (!repeat || (self.min[k].fract() == 0. && span[k] == 1.))
                                .then(|| a.clamp(2, w + 1) - 2)
                        };
                        (coord(x, 0), coord(y, 1), w)
                    });
                    if filtered_panel {
                        *pixel = paint(uv, None, Vec3::ONE);
                        continue;
                    }
                    let uv = panel.map_or(uv, |t| Vec2::from_array(t.source(uv.to_array())));
                    let uv = relief.map_or(uv, |t| Vec2::from_array(t.source(uv.to_array())));
                    let tint = colors.get(y * width + x).copied().unwrap_or(Vec3::ONE);
                    *pixel = paint(if repeat { self.min + uv * span } else { uv }, bridge, tint);
                }
            });
        pixels
    }
}

#[derive(Clone)]
pub(super) struct Source {
    pub sha256: String,
    pub external_images: Vec<Value>,
    pub scene: Scene,
}

#[derive(Clone)]
pub(super) struct Scene {
    pub structure: Option<std::sync::Arc<super::structure::Source>>,
    export_blocker: Option<&'static str>,
    objects: std::sync::Arc<[Object]>,
    pub(super) samples: std::sync::Arc<[Vec<[f32; 6]>]>,
    audit: Vec<String>,
    basis: Mat4,
    lo: Vec3,
    hi: Vec3,
    grid: usize,
    materials: std::sync::Arc<[Material]>,
    images: std::sync::Arc<[Option<Pixels>]>,
}

pub(super) fn decode(input: &Path, smallest: usize) -> Result<Source> {
    decode_fit(input, smallest, false)
}

pub(super) fn decode_fit(input: &Path, smallest: usize, preserve: bool) -> Result<Source> {
    use sha2::{Digest, Sha256};
    use std::io::Read;
    let input = input.canonicalize()?;
    let root = input.parent().context("missing GLB directory")?;
    let mut file = fs::File::open(&input)?;
    let physical = file.metadata()?.len();
    ensure!(
        !preserve || physical <= 256 << 20,
        "structured GLB exceeds 256 MiB"
    );
    let mut header = [0; 12];
    file.read_exact(&mut header)?;
    ensure!(
        &header[..8] == b"glTF\x02\0\0\0",
        "expected a binary glTF 2.0 file"
    );
    let length = u32::from_le_bytes(header[8..].try_into().unwrap()) as usize;
    ensure!(
        length >= header.len() && length as u64 <= physical,
        "invalid GLB length"
    );
    // Keep only the declared container. The reader API ignores trailing bytes
    // when parsing, but source_sha256 covers them too.
    let mut bytes = vec![0; length];
    bytes[..12].copy_from_slice(&header);
    file.read_exact(&mut bytes[12..])?;
    let (decoded, digest) = rayon::join(
        || std::panic::catch_unwind(|| read_fit(root, &bytes, smallest, preserve)),
        || Sha256::new_with_prefix(&bytes),
    );
    let (scene, external_images) =
        decoded.map_err(|_| anyhow::anyhow!("invalid GLB structure"))??;
    // Hash only the original extent. An invalid scene must never drain a
    // large suffix and appends must not keep the worker busy indefinitely.
    let sha256 = if physical == length as u64 {
        crate::hex(&digest.finalize())
    } else {
        let mut tail = file.take(physical - length as u64);
        let hash = super::digest_stream(digest, &mut tail)?;
        ensure!(tail.limit() == 0, "truncated GLB suffix");
        hash
    };
    Ok(Source {
        scene,
        external_images,
        sha256,
    })
}

fn embedded_buffer<'a>(file: &gltf::Document, bin: &'a [u8]) -> Result<&'a [u8]> {
    let mut buffers = file.buffers();
    let buffer = buffers.next().context("expected one embedded GLB buffer")?;
    ensure!(
        buffers.next().is_none()
            && matches!(buffer.source(), gltf::buffer::Source::Bin)
            && buffer.length() <= bin.len(),
        "expected one embedded GLB buffer"
    );
    // The BIN chunk may contain alignment padding beyond the buffer.
    let bin = &bin[..buffer.length()];
    for view in file.views() {
        ensure!(
            view.offset()
                .checked_add(view.length())
                .is_some_and(|end| end <= bin.len()),
            "invalid GLB view"
        );
    }
    Ok(bin)
}

#[cfg(test)]
fn read_scene(root: &Path, bytes: &[u8], smallest: usize) -> Result<(Scene, Vec<Value>)> {
    read_fit(root, bytes, smallest, false)
}

fn read_fit(
    root: &Path,
    bytes: &[u8],
    smallest: usize,
    preserve: bool,
) -> Result<(Scene, Vec<Value>)> {
    // Gltf::from_slice would copy the entire BIN. Borrow it through image decode.
    let glb = gltf::binary::Glb::from_slice(bytes)?;
    ensure!(
        !preserve || glb.json.len() <= 8 << 20,
        "structured GLB metadata exceeds 8 MiB"
    );
    let file = crate::automation::glb::document(&glb.json)?;
    let bin = embedded_buffer(
        &file,
        glb.bin.as_deref().context("missing GLB binary chunk")?,
    )?;
    validate_accessors(&file, "missing accessor view")?;
    ensure!(
        file.skins().len() == 0 && file.animations().len() == 0,
        "animated GLB requires Blender"
    );
    let mut structure = preserve
        .then(|| super::structure::Source::new(&file))
        .transpose()?;
    let mut audit = vec![];
    for ext in file.extensions_used() {
        // Exporters can declare optional extensions without applying them.
        // A material actually using unlit still requires the Blender path.
        if ext == "KHR_materials_unlit"
            && file.materials().all(|m| m.extension_value(ext).is_none())
        {
            continue;
        }
        if ext == "KHR_texture_transform" {
            continue;
        }
        // A variant set does not affect the default material bindings.
        // Validate the extensions on each selected material below as well.
        ensure!(
            known_layer(ext)
                || matches!(ext, "KHR_materials_variants" | "KHR_materials_iridescence"),
            "unsupported extension {ext}"
        );
        audit.push(ext.to_owned());
    }
    let scene = file
        .default_scene()
        .or_else(|| file.scenes().next())
        .context("no scene")?;
    let basis = Mat4::from_rotation_x((-72_f32).to_radians())
        * Mat4::from_rotation_z((-28_f32).to_radians());
    let transform = basis * Mat4::from_rotation_x(std::f32::consts::FRAC_PI_2);
    let mut stack: Vec<_> = scene.nodes().map(|n| (n, transform)).collect();
    stack.reverse();
    let mut export_blocker = (file.scenes().len() > 1 && file.default_scene().is_none())
        .then_some("multiple scenes without a default scene");
    let mut seen = vec![false; file.nodes().len()];
    let mut lo = Vec3::splat(f32::INFINITY);
    let mut hi = Vec3::splat(f32::NEG_INFINITY);
    let mut materials = Vec::new();
    let mut tint_budget = tint::Budget::default();
    let mut ids = BTreeMap::new();
    let mut objects = vec![];
    let mut samples = vec![];
    while let Some((node, parent)) = stack.pop() {
        ensure!(
            !std::mem::replace(&mut seen[node.index()], true),
            "repeated node"
        );
        let world = parent * Mat4::from_cols_array_2d(&node.transform().matrix());
        let start = stack.len();
        stack.extend(node.children().map(|c| (c, world)));
        stack[start..].reverse();
        if node.extension_value("EXT_mesh_gpu_instancing").is_some() {
            export_blocker = Some("unrealized GPU instances");
        }
        let Some(mesh) = node.mesh() else { continue };
        let axes = Mat3::from_mat4(world);
        let determinant = axes.determinant();
        ensure!(
            determinant.abs() > 1e-20 && world.is_finite(),
            "singular transform"
        );
        let transpose = axes.inverse().transpose();
        for p in mesh.primitives() {
            if p.attributes()
                .any(|(s, _)| matches!(s, gltf::Semantic::Joints(_) | gltf::Semantic::Weights(_)))
            {
                export_blocker = Some("joint or weight attributes");
            }
            ensure!(
                p.mode() == gltf::mesh::Mode::Triangles && p.morph_targets().len() == 0,
                "unsupported primitive"
            );
            use gltf::accessor::{DataType as T, Dimensions as D};
            for kind in [gltf::Semantic::Positions, gltf::Semantic::Normals] {
                let a = p.get(&kind).context("missing positions or normals")?;
                ensure!(
                    a.dimensions() == D::Vec3 && a.data_type() == T::F32 && !a.normalized(),
                    "invalid vertex accessor"
                );
            }
            if let Some(a) = p.indices() {
                ensure!(valid_indices(&a), "invalid index accessor");
            }
            if let Some(a) = p.get(&gltf::Semantic::TexCoords(0)) {
                ensure!(valid_uv(&a), "invalid UV accessor");
            }
            let reader = p.reader(|_| Some(bin));
            let pos = reader.read_positions().context("missing positions")?;
            let normals = reader.read_normals().context("missing normals")?;
            ensure!(pos.len() == normals.len(), "normal count");
            let mut v: Vec<_> = pos
                .zip(normals)
                .map(|(p, n)| {
                    let p = world.transform_point3(Vec3::from_array(p));
                    let n = (transpose * Vec3::from_array(n)).normalize();
                    [p.x, p.y, p.z, n.x, n.y, n.z]
                })
                .collect();
            ensure!(
                v.iter().flatten().all(|x| x.is_finite()),
                "invalid position or normal"
            );
            let mut idx: Vec<_> = match reader.read_indices() {
                Some(i) => i.into_u32().collect(),
                None => (0..v.len() as u32).collect(),
            };
            ensure!(
                idx.len().is_multiple_of(3) && idx.iter().all(|i| (*i as usize) < v.len()),
                "bad indices"
            );
            let mut compact = vec![u32::MAX; v.len()];
            for &corner in &idx {
                compact[corner as usize] = 0;
            }
            if let Some(graph) = &mut structure {
                graph.record(
                    node.index(),
                    mesh.index(),
                    p.index(),
                    &compact,
                    determinant < 0.,
                    reader
                        .read_positions()
                        .context("missing local positions")?
                        .zip(reader.read_normals().context("missing local normals")?),
                )?;
            }
            let mat = p.material();
            let (factor, mut colors) = tint_budget.read(&p, bin, &compact)?;
            // A tint belongs to a primitive, even if several share one material.
            let distinct = (!colors.is_empty() || factor != glam::Vec4::ONE)
                .then_some((mesh.index(), p.index()));
            let key = (mat.index(), distinct);
            let id = match ids.get(&key) {
                Some(&i) => i,
                None => {
                    let i = materials.len();
                    ids.insert(key, i);
                    for (key, value) in mat.extensions().into_iter().flatten() {
                        ensure!(
                            known_layer(key) && value.is_object(),
                            "unsupported material extension {key}"
                        );
                        if !audit.contains(key) {
                            audit.push(key.clone());
                        }
                    }
                    materials.push(Material::new(mat, &file, factor)?);
                    i
                }
            };
            let m = &mut materials[id];
            let mut primary = [m.color, m.mr, m.normal, m.emissive]
                .into_iter()
                .flatten()
                .chain(m.layers.textures());
            let set = primary.next().or(m.ao).map_or(0, |t| t.set);
            ensure!(
                primary.all(|t| t.set == set),
                "mixed UV sets require Blender"
            );
            for t in m.textures() {
                let a = p
                    .get(&gltf::Semantic::TexCoords(t.set))
                    .context("missing texture coordinates")?;
                ensure!(valid_uv(&a) && a.count() == v.len(), "invalid UV accessor");
            }
            // A second unwrap can't share the base atlas coordinates. For
            // transmissive surfaces, multiplying indirect occlusion into the
            // shared tint would also attenuate transmitted and direct light.
            if m.ao.is_some_and(|t| t.set != set)
                || m.layers.transmission > 0.
                || m.layers.diffuse > 0.
            {
                m.ignored_ao = true;
                m.occlusion_strength = 0.;
            }
            let mut uv = match reader.read_tex_coords(set) {
                Some(r) => r.into_f32().collect::<Vec<_>>(),
                None => {
                    ensure!(m.textures().next().is_none(), "missing texture coordinates");
                    vec![[0.; 2]; v.len()]
                }
            };
            ensure!(uv.len() == v.len(), "UV count");
            ensure!(uv.iter().flatten().all(|x| x.is_finite()), "non-finite UV");
            let mut kept = 0;
            for (i, key) in compact.iter_mut().enumerate() {
                if *key == u32::MAX {
                    continue;
                }
                *key = kept as u32;
                let point = Vec3::from_slice(&v[i]);
                lo = lo.min(point);
                hi = hi.max(point);
                v[kept] = v[i];
                uv[kept] = uv[i];
                if !colors.is_empty() {
                    colors[kept] = colors[i];
                }
                kept += 1;
                let p = Vec2::from_array(uv[i]);
                m.min = m.min.min(p);
                m.max = m.max.max(p);
            }
            // Separate primitives often share a large accessor while using
            // disjoint ranges. Release the unused tail after validation, but
            // leave small-input pairing (which checks capacity) unchanged.
            let trim =
                bytes.len() > SMALL_FIT_BYTES && kept <= v.len() / 2 && v.len() - kept >= 8192;
            v.truncate(kept);
            uv.truncate(kept);
            for corner in &mut idx {
                *corner = compact[*corner as usize];
            }
            if !colors.is_empty() {
                colors.truncate(kept);
                let generated = p.get(&gltf::Semantic::TexCoords(set)).is_none();
                if generated {
                    ensure!(
                        !preserve,
                        "preserve_structure requires authored UVs for varying vertex colors"
                    );
                    tint::unwrap(&mut v, &mut uv, &mut colors, &mut idx)?;
                }
                if m.tint.is_none() {
                    if trim {
                        colors.shrink_to_fit();
                    }
                    m.tint = Some(tint::Field {
                        object: objects.len(),
                        colors,
                        generated,
                    });
                }
            }
            if trim {
                v.shrink_to_fit();
                uv.shrink_to_fit();
            }
            // Generate UVs in source order so mirrored instances can share
            // the same color bake. Only reverse the final triangle winding.
            if determinant < 0. {
                for tri in idx.chunks_exact_mut(3) {
                    tri.swap(0, 2)
                }
            }
            objects.push(Object {
                name: node
                    .name()
                    .or_else(|| mesh.name())
                    .unwrap_or("Mesh")
                    .to_owned(),
                skin: None,
                cloth: None,
                mesh_collider: false,
                self_distance: None,
                groups: vec![Group {
                    indices: idx,
                    material: id,
                }],
                uv,
                samples: vec![[samples.len(), 0]],
            });
            samples.push(v);
        }
    }
    ensure!(
        !objects.is_empty() && (hi - lo).max_element() > 0.,
        "empty scene"
    );
    let grid = (materials.len() as f64).sqrt().ceil() as usize;
    if materials.iter().any(|m| m.tint.is_some()) {
        audit.push("baked_vertex_colors".to_owned());
    }
    ensure!(smallest / grid >= 8, "increase atlas size");
    for o in &mut objects {
        let m = &materials[o.groups[0].material];
        let repeat = m.min.min_element() < -0.0001 || m.max.max_element() > 1.0001;
        for uv in &mut o.uv {
            let mut v = Vec2::from_array(*uv);
            if repeat {
                v = (v - m.min) / (m.max - m.min).max(Vec2::splat(1e-4))
            }
            *uv = v.clamp(Vec2::ZERO, Vec2::ONE).to_array()
        }
    }
    let mut usage = vec![mip::Usage::default(); file.images().len()];
    for m in &materials {
        for map in m.layers.alpha_maps(m.color) {
            usage[map.index].alpha = true;
        }
        for id in m.textures() {
            usage[id.index].color |= id.srgb;
            usage[id.index].data |= !id.srgb;
        }
    }
    if materials.iter().any(|m| m.ao.is_some()) {
        audit.push("occlusionTexture".into());
    }
    if materials
        .iter()
        .any(|m| m.emission != Vec3::ZERO || m.emissive.is_some())
    {
        audit.push("approximate_lobe Emission Strength".into());
    }
    let budget = std::sync::atomic::AtomicUsize::new(0);
    let images: Vec<_> = file.images().collect();
    let mut dependencies = vec![None; images.len()];
    let div = mip::divisor(&images, &usage, bin)?;
    let read = |(i, dependency): (usize, &mut Option<Value>)| {
        // Never discount an external file or force one interpretation on
        // shared RGB channels. Fit can filter each binding independently.
        let planes = usage[i];
        let div =
            if matches!(images[i].source(), gltf::image::Source::View { .. }) && !planes.mixed() {
                div
            } else {
                1
            };
        planes
            .used()
            .then(|| {
                Pixels::read(
                    images[i].clone(),
                    bin,
                    root,
                    &budget,
                    dependency,
                    planes.alpha,
                    div,
                )
                .map(|p| p.reduced(div, planes.color))
            })
            .transpose()
    };
    let images = if div == 1 {
        dependencies
            .par_iter_mut()
            .enumerate()
            .map(read)
            .collect::<Result<Vec<_>>>()?
    } else {
        audit.push(format!("source_texture_reduction x{div}"));
        dependencies
            .iter_mut()
            .enumerate()
            .map(read)
            .collect::<Result<Vec<_>>>()?
    };
    // A MASK flag alone is also valid on fully transparent glass without
    // holes. Preserve coverage only when the image actually crosses the
    // material cutoff. Shared textures need at most one scan per import.
    let mut bounds = vec![None; images.len()];
    for m in &mut materials {
        if m.layers.transmission > 0.
            && let Some(map) = m.color
            && let Some(image) = &images[map.index]
            && !image.alpha.is_empty()
        {
            let (lo, hi) = *bounds[map.index].get_or_insert_with(|| {
                image
                    .alpha
                    .iter()
                    .fold((255u8, 0u8), |(lo, hi), &v| (lo.min(v), hi.max(v)))
            });
            m.layers.set_cutout(lo, hi);
        }
    }
    Ok((
        Scene {
            export_blocker,
            structure: structure.map(std::sync::Arc::new),
            objects: objects.into(),
            samples: samples.into(),
            audit,
            basis,
            lo,
            hi,
            grid,
            materials: materials.into(),
            images: images.into(),
        },
        dependencies.into_iter().flatten().collect(),
    ))
}

#[test]
fn shared_accessors_keep_only_drawn_rows_but_validate_all() -> Result<()> {
    let rows = 16_384;
    let stride = 44;
    let mut raw = Vec::new();
    for i in 0..rows {
        let x = f32::from(i == rows / 2);
        let y = f32::from(i == rows - 1);
        let row = [x, y, 0., 0., 0., 1., x, y, x, y, 1.];
        raw.extend(row.into_iter().flat_map(f32::to_le_bytes));
    }
    let offset = raw.len();
    raw.extend(
        [0u32, rows / 2, rows - 1]
            .into_iter()
            .flat_map(u32::to_le_bytes),
    );
    let doc = json!({
        "asset":{"version":"2.0"},"scenes":[{"nodes":[0]}],"nodes":[{"mesh":0}],
        "meshes":[{"primitives":[{"attributes":{"POSITION":0,"NORMAL":1,"TEXCOORD_0":2,"COLOR_0":3},"indices":4}]}],
        "buffers":[{"byteLength":raw.len()}],
        "bufferViews":[{"buffer":0,"byteLength":offset,"byteStride":stride},{"buffer":0,"byteOffset":offset,"byteLength":12}],
        "accessors":[
            {"bufferView":0,"componentType":5126,"count":rows,"type":"VEC3","min":[0,0,0],"max":[1,1,0]},
            {"bufferView":0,"byteOffset":12,"componentType":5126,"count":rows,"type":"VEC3"},
            {"bufferView":0,"byteOffset":24,"componentType":5126,"count":rows,"type":"VEC2"},
            {"bufferView":0,"byteOffset":32,"componentType":5126,"count":rows,"type":"VEC3"},
            {"bufferView":1,"componentType":5125,"count":3,"type":"SCALAR"}
        ]
    });
    let load = |bytes: &[u8]| read_scene(Path::new("."), &super::test_glb(&doc, bytes), 32);
    let (scene, _) = load(&raw)?;
    let object = &scene.objects[0];
    assert_eq!(object.groups[0].indices, [0, 1, 2]);
    assert_eq!(object.uv, [[0., 0.], [1., 0.], [0., 1.]]);
    assert!(scene.samples[0].capacity() < 64 && object.uv.capacity() < 64);
    assert!(scene.materials[0].tint.as_ref().unwrap().colors.capacity() < 64);
    raw[stride..stride + 4].copy_from_slice(&f32::NAN.to_le_bytes());
    assert!(load(&raw).is_err());
    Ok(())
}

#[test]
fn views_must_end_before_bin_padding() {
    let doc = |length| {
        gltf::Document::from_json(
            serde_json::from_value(json!({
                "asset":{"version":"2.0"},
                "buffers":[{"byteLength":length}],
                "bufferViews":[{"buffer":0, "byteOffset":72, "byteLength":6}]
            }))
            .unwrap(),
        )
        .unwrap()
    };
    let bin = [0; 80];
    assert_eq!(embedded_buffer(&doc(78), &bin).unwrap().len(), 78);
    assert!(embedded_buffer(&doc(77), &bin).is_err());
    assert!(embedded_buffer(&doc(81), &bin).is_err());
}

#[cfg(test)]
fn tinted_material(data: Value, factor: glam::Vec4) -> Result<Material> {
    let doc = gltf::Document::from_json(serde_json::from_value(json!({
        "asset":{"version":"2.0"},
        "images":[{"uri":"test.png"},{"uri":"roughness.png"}],
        "textures":[{"source":0},{"source":1}],
        "materials":[data]
    }))?)?;
    Material::new(doc.materials().next().unwrap(), &doc, factor)
}

#[test]
fn validate_unit_factors_before_vertex_tint() {
    let load = |pbr| {
        tinted_material(
            json!({"alphaMode":"BLEND", "pbrMetallicRoughness":pbr}),
            glam::Vec4::splat(0.25),
        )
    };
    for pbr in [
        json!({"baseColorFactor":[1,1,1,2]}),
        json!({"baseColorFactor":[-0.1,1,1,1]}),
        json!({"metallicFactor":1.1}),
        json!({"roughnessFactor":-0.1}),
    ] {
        assert!(load(pbr).is_err());
    }
    let m =
        load(json!({"baseColorFactor":[1,0,1,1],"metallicFactor":0,"roughnessFactor":1})).unwrap();
    assert_eq!(m.alpha, 64);
}

#[test]
fn implicit_white_matches_a_white_base_map_with_sheen() {
    let images = [
        Some(Pixels {
            width: 1,
            height: 1,
            data: vec![255; 3],
            alpha: vec![],
        }),
        Some(Pixels {
            width: 2,
            height: 1,
            data: vec![0, 0, 255, 0, 255, 0],
            alpha: vec![],
        }),
    ];
    let mut m = tinted_material(
        json!({
            "pbrMetallicRoughness":{
                "baseColorFactor":[0.03,0.42,0.87,1],
                "baseColorTexture":{"index":0},
                "metallicRoughnessTexture":{"index":1}
            },
            "extensions":{"KHR_materials_sheen":{"sheenColorFactor":[0.7,0.1,0.3]}}
        }),
        glam::Vec4::ONE,
    )
    .unwrap();
    let paint = |m: &Material| m.paint(&images, [16, 16], &[], ADAPTIVE, false, (None, None));
    let white = m.color.take();
    let varying = paint(&m);
    assert_ne!(varying[4][7], varying[11][7]);
    m.color = white;
    assert_eq!(paint(&m), varying);
    m.mr = None;
    let uniform = paint(&m);
    m.color = None;
    assert_eq!(paint(&m), uniform);
}

#[test]
fn square_tiles_preserve_pigment_dependent_optics() {
    let images = [Some(Pixels {
        width: 2,
        height: 1,
        data: vec![255, 255, 255, 255, 0, 0],
        alpha: vec![],
    })];
    let paint = |metal, extensions| {
        let mut m = tinted_material(
            json!({
                "pbrMetallicRoughness":{"metallicFactor":metal,"baseColorTexture":{"index":0}},
                "extensions":extensions
            }),
            glam::Vec4::ONE,
        )
        .unwrap();
        m.color.as_mut().unwrap().nearest = true;
        m.paint(&images, [16, 16], &[], ADAPTIVE, true, (None, None))
    };
    let glass = paint(
        0,
        json!({
            "KHR_materials_transmission":{"transmissionFactor":1},
            "KHR_materials_volume":{"thicknessFactor":1}
        }),
    );
    assert_eq!((glass[4][3], glass[11][3]), (20, 255));
    assert!(glass[11][0] < 255 && glass[11][1] > 0);
    let coat = paint(1, json!({"KHR_materials_clearcoat":{"clearcoatFactor":1}}));
    assert_eq!((coat[4][7], coat[11][7]), (255, 130));
}

#[test]
fn backlit_trim_has_no_active_occlusion() {
    let m = tinted_material(json!({"occlusionTexture":{"index":0}}), glam::Vec4::ONE).unwrap();
    assert_eq!(m.active_ao(ADAPTIVE), Some(1.));
    assert_eq!(
        m.active_ao(PaintOptions {
            backlit_atlas: true,
            ..ADAPTIVE
        }),
        None
    );
}

// In the fallback grid, fit candidates can stretch columns that have fewer
// rows. Adaptive and featured layouts supply their own rectangles.
fn tile_height(size: usize, grid: usize, count: usize, column: usize, stretch: bool) -> usize {
    let rows = if stretch {
        (count - column).div_ceil(grid)
    } else {
        grid
    };
    size / rows
}

#[test]
fn variable_tile_rows_use_all_whole_pixels_in_each_column() {
    for size in [32, 64, 128, 256] {
        for count in 1..=64 {
            let grid = (count as f64).sqrt().ceil() as usize;
            if size / grid < 8 {
                continue;
            }
            for col in 0..grid {
                let rows = (count - col).div_ceil(grid);
                let h = tile_height(size, grid, count, col, true);
                assert!(h >= size / grid && h * rows <= size && size - h * rows < rows);
                assert_eq!(tile_height(size, grid, count, col, false), size / grid);
            }
        }
    }
}

#[test]
fn stretched_column_and_partial_row_retain_two_pixel_gutters() {
    let scene = Scene {
        export_blocker: None,
        structure: None,
        objects: [].into(),
        samples: [].into(),
        images: [].into(),
        audit: vec![],
        basis: Mat4::IDENTITY,
        lo: Vec3::ZERO,
        hi: Vec3::ONE,
        grid: 2,
        materials: [Vec3::X, Vec3::Y, Vec3::Z]
            .map(|c| tinted_material(json!({}), c.extend(1.)).unwrap())
            .into(),
    };
    let import = scene
        .paint_with_layout(128, false, None, true, false)
        .unwrap();
    let tiles = &import.stage.tiles;
    assert_eq!(
        (tiles[1].rect, tiles[1].fit_height),
        ([66, 2, 60], Some(124))
    );
    assert_eq!(
        (tiles[2].rect, tiles[2].fit_height),
        ([2, 66, 60], Some(60))
    );
    for (x, y, rgb) in [
        (63usize, 63usize, [255, 0, 0]),
        (63, 64, [0, 0, 255]),
        (64, 127, [0, 255, 0]),
    ] {
        let pos = (y * 128 + x) * 10;
        assert_eq!(import.atlas[pos..pos + 3], rgb);
    }
}

impl Scene {
    // A conservative proxy for fine markings, independent of adaptive layout.
    // Probe at most 64K base-color texels, inside the material's UV bounds.
    pub(super) fn fine_contrast(&self, atlas: usize) -> Option<Value> {
        let mut remaining = 65_536;
        for (id, m) in self.materials.iter().enumerate() {
            let Some(map) = m.color else { continue };
            if map.transform.is_some()
                || m.min.min_element() < 0.
                || m.max.max_element() > 1.
                || m.base.max_element() < 0.25
            {
                continue;
            }
            let Some(tex) = &self.images[map.index] else {
                continue;
            };
            if tex.width.max(tex.height) <= atlas {
                continue;
            }
            let dimensions = Vec2::new(tex.width as f32, tex.height as f32);
            let [x, y] = (m.min * dimensions).ceil().as_usizevec2().to_array();
            let [u, v] = (m.max * dimensions).floor().as_usizevec2().to_array();
            if u <= x + 4 || v <= y + 4 {
                continue;
            }
            let width = u - x - 4;
            let area = width * (v - y - 4);
            let step = area.div_ceil(16_384) | 1;
            let mut hits = [0; 2];
            let brightness = |i: usize| {
                let rgb = &tex.data[i * 3..i * 3 + 3];
                (i32::from(rgb[0]) + 2 * i32::from(rgb[1]) + i32::from(rgb[2])) / 4
            };
            for i in (0..area).step_by(step) {
                if remaining == 0 {
                    return None;
                }
                remaining -= 1;
                let k = (y + 2 + i / width) * tex.width + x + 2 + i % width;
                let center = brightness(k);
                for (n, d) in hits.iter_mut().zip([2, 2 * tex.width]) {
                    // Both neighbors must differ strongly in the same direction.
                    let a = center - brightness(k - d);
                    let b = center - brightness(k + d);
                    *n += usize::from(a.min(b) >= 96 || a.max(b) <= -96);
                }
            }
            if hits.iter().all(|&n| n >= 8) {
                return Some(
                    json!({"material_index":id,"decoded_base_color":[tex.width,tex.height],
                    "atlas_size":atlas,"narrow_contrast_samples_xy":hits}),
                );
            }
        }
        None
    }

    pub(super) fn check_export(&self) -> Result<Option<String>> {
        // A module cannot reconstruct missing instances or disambiguate a scene.
        if let Some(reason) = self.export_blocker {
            anyhow::bail!("Static GLB cannot export {reason}. Supply a single static prop");
        }
        for m in self.materials.iter() {
            let has_alpha = m.color.is_some_and(|map| {
                self.images[map.index]
                    .as_ref()
                    .is_none_or(|p| !p.alpha.is_empty())
            });
            if !m.layers.opaque(has_alpha)
                || (m.emission != Vec3::ZERO && m.layers.emissive_strength != 0.)
            {
                return Ok(Some(format!(
                    "GLB export requires opaque, non-emissive materials. Use module output for transparency, transmission or emission on {:?}",
                    m.name
                )));
            }
        }
        Ok(None)
    }

    // Two small models can share the worker pool. Check actual retained
    // allocations, including the alpha capacity of compacted RGBA images.
    pub(super) fn compact_fit(&self) -> bool {
        if self.objects.len() > 32
            || self.materials.len() != 1
            || self.materials[0].alpha != 255
            || self.materials[0].tint.is_some()
            || self.materials[0].name.capacity() > 1024
            || self.objects.iter().any(|o| o.name.capacity() > 1024)
            || self.images.len() > 4
            || self.audit.len() > 16
        {
            return false;
        }
        let texture: usize = self
            .images
            .iter()
            .flatten()
            .map(|p| p.data.capacity() + p.alpha.capacity())
            .sum();
        let geometry: usize = self
            .objects
            .iter()
            .map(|o| o.name.capacity() + o.uv.capacity() * 8 + o.groups[0].indices.capacity() * 4)
            .sum::<usize>()
            + self
                .samples
                .iter()
                .map(|v| v.capacity() * 24)
                .sum::<usize>();
        texture <= 1024 * 1024
            && geometry <= SMALL_FIT_BYTES
            && self
                .objects
                .iter()
                .map(|o| o.groups[0].indices.len())
                .sum::<usize>()
                <= 4096 * 3
    }

    pub(super) fn check_size(&self, size: usize) -> Result<()> {
        ensure!(size / self.grid >= 8, "increase atlas size");
        Ok(())
    }

    pub(super) fn paint_with_layout(
        self,
        size: usize,
        blender_atlas: bool,
        reuse: Option<Vec<u8>>,
        filter: bool,
        adaptive: bool,
    ) -> Result<Import> {
        // A second verdict may request a smaller atlas than the first.
        self.check_size(size)?;
        std::panic::catch_unwind(|| self.build(size, blender_atlas, reuse, filter, adaptive))
            .map_err(|_| anyhow::anyhow!("invalid GLB structure"))?
    }

    fn build(
        self,
        size: usize,
        blender_atlas: bool,
        reuse: Option<Vec<u8>>,
        filter: bool,
        adaptive: bool,
    ) -> Result<Import> {
        let Scene {
            export_blocker: _,
            structure: _,
            objects,
            samples,
            audit,
            basis,
            lo,
            hi,
            grid,
            materials,
            images,
        } = self;
        let stride = size / grid;
        let mut tiles = vec![];
        let mut atlas = Vec::new();
        let mut issues = vec![];
        if blender_atlas {
            issues.push(json!({"code":"blender_atlas","filter":"nearest"}));
        }
        if audit.iter().any(|ext| ext == "KHR_materials_ior") {
            issues.push(json!({"code":"approximate_lobe","channel":"IOR"}));
        }
        for ext in &audit {
            match ext.as_str() {
                "KHR_materials_specular" => {
                    issues.push(json!({"code":"approximate_lobe","channel":"Specular"}))
                }
                "KHR_materials_volume" => {
                    issues.push(json!({"code":"approximate_lobe","channel":"Volume"}))
                }
                "KHR_materials_variants" => issues.push(json!({"code":"default_variant_only"})),
                _ => {
                    if let Some(div) = ext.strip_prefix("source_texture_reduction x") {
                        issues.push(json!({"code":"source_texture_reduction","divisor":div.parse::<usize>().ok()}))
                    }
                }
            }
        }
        // A shared geometry may be used for several atlas dimensions.
        // Discover the same charts for every requested size.
        let mut panel = None;
        if (filter || adaptive) && !blender_atlas && materials.len() > 1 {
            for (id, m) in materials.iter().enumerate() {
                if m.tint.is_some()
                    || m.layers.transmission == 0.
                    || m.emissive.is_none()
                    || (adaptive && (m.emission == Vec3::ZERO || m.layers.emissive_strength == 0.))
                {
                    continue;
                }
                let Some(base) = m.color else { continue };
                let Some(object) = super::sole_material_user(&objects, id) else {
                    continue;
                };
                let color = Sample::new(base, &images, &[]);
                let emissive = m.emissive.map(|map| Sample::new(map, &images, &[]));
                let decode = decode_table();
                let span = (m.max - m.min).max(Vec2::splat(1e-4));
                let sample = |uv| {
                    let mut p = Vec2::from_array(uv);
                    if m.min.min_element() < -0.0001 || m.max.max_element() > 1.0001 {
                        p = m.min + p * span;
                    }
                    let rgb = color.rgb(p, None, None) * 255.;
                    let (alpha, _) = m.layers.optics(
                        Some(color),
                        p,
                        None,
                        &|id: Option<Map>| id.map(|t| Sample::new(t, &images, &[])),
                        adaptive,
                        m.base,
                    );
                    let rgba = [
                        rgb.x.round() as u8,
                        rgb.y.round() as u8,
                        rgb.z.round() as u8,
                        alpha,
                    ];
                    let glow = m.glow(emissive, p, None, decode);
                    (rgba, glow.to_array().map(|c| (c * 255.).round() as u8))
                };
                if let Some(plan) = super::panels::Plan::new(
                    &object.groups[0].indices,
                    &samples[object.samples[0][0]],
                    &object.uv,
                    sample,
                ) {
                    panel = Some((id, plan));
                    issues.push(json!({"code":"paired_uv_panels","material":m.name}));
                    break;
                }
            }
        }
        let featured = panel
            .as_ref()
            .map(|(i, _)| *i)
            .filter(|_| size >= 128 && stride >= 24);
        let mut allocation = if adaptive && !blender_atlas {
            if let Some(main) = featured {
                layout::featured(&materials, main, size)
            } else if panel.is_none() {
                layout::plan(&materials, &images, size)
            } else {
                None
            }
        } else {
            None
        };
        let mut strips = None;
        if adaptive
            && filter
            && size == 256
            && (grid == 1
                || allocation
                    .as_ref()
                    .is_some_and(|r| r.iter().all(|&a| a == (0, 0, size, size))))
        {
            let plan = strips::Plan::detect(&objects, &materials, &images);
            if plan.width() > 0 {
                let width = size - plan.width();
                let shared = |i: usize| {
                    materials[i].paint(&images, [width, size], &[], ADAPTIVE, true, (None, None))
                };
                if grid == 1 || shared(0) == shared(1) {
                    allocation = Some(vec![(0, 0, width, size); materials.len()]);
                    if plan.labels() > 0 {
                        issues.push(json!({"code":"protected_label_tiles","count":plan.labels()}));
                    }
                    if plan.strip_width() > 0 {
                        issues.push(json!({"code":"directional_texture_strips","columns":plan.strip_width()}));
                    }
                    strips = Some(std::sync::Arc::new(plan));
                }
            }
        }
        let mut relief = None;
        if let (Some(main), Some(rects)) = (featured, &mut allocation)
            && size >= 256
        {
            for (id, m) in materials.iter().enumerate() {
                if id == main
                    || m.normal.is_none()
                    || m.sides
                    || m.tint.is_some()
                    || m.textures().any(|t| t.transform.is_some())
                    || (m.max - m.min).max_element() <= 1.
                {
                    continue;
                }
                let Some(obj) = super::sole_material_user(&objects, id) else {
                    continue;
                };
                let raw: Vec<_> = obj
                    .uv
                    .iter()
                    .map(|&v| (m.min + Vec2::from_array(v) * (m.max - m.min)).to_array())
                    .collect();
                if let Some(plan) =
                    super::relief::plan(&obj.groups[0].indices, &samples[obj.samples[0][0]], &raw)
                {
                    // Dedicate the wider part of the trim row to the repeating
                    // normal map. Keep a minimum of eight pixels per sibling.
                    let mut rest: Vec<_> = (0..materials.len())
                        .filter(|&i| i != id && i != main)
                        .collect();
                    rest.sort_by_key(|&i| std::cmp::Reverse(rects[i].2 * rects[i].3));
                    let y = rects[main].3;
                    let h = size - y;
                    let w = size / 4;
                    if rest.len() > h / 8 + 1 {
                        continue;
                    }
                    rects[id] = (w, y, size - w, h);
                    if rest.len() == 1 {
                        rects[rest[0]] = (0, y, w, h);
                    } else {
                        let n = rest.len() - 1;
                        let col = (h / n).min(w / 2);
                        rects[rest[0]] = (0, y, w - col, h);
                        for (j, &i) in rest[1..].iter().enumerate() {
                            rects[i] = (w - col, y + j * (h / n), col, h / n);
                        }
                    }
                    issues.push(json!({"code":"repeat_relief","material":m.name}));
                    relief = Some((id, plan));
                    break;
                }
            }
        }
        if let Some(rects) = &allocation {
            issues.push(json!({"code":"adaptive_atlas","rectangles":rects}));
        }
        let mut raster_budget = 32_000_000;
        let backlit_atlas = featured.is_some() && allocation.is_some();
        let paint_options = PaintOptions {
            blender_atlas,
            adaptive,
            backlit_atlas,
        };
        for (i, m) in materials.iter().enumerate() {
            let default_height = tile_height(
                size,
                grid,
                materials.len(),
                i % grid,
                filter && !blender_atlas,
            );
            let (x, y, stride, height) = if let Some(r) = &allocation {
                r[i]
            } else if let Some(main) = featured {
                let rows = (materials.len() - 1).div_ceil(grid);
                let h = (size / 4 / rows).max(8);
                if i == main {
                    (0, 0, size, size - rows * h)
                } else {
                    let k = i - usize::from(i > main);
                    (k % grid * stride, size - (rows - k / grid) * h, stride, h)
                }
            } else {
                (
                    i % grid * stride,
                    i / grid * default_height,
                    stride,
                    default_height,
                )
            };
            let mut plan = panel.take_if(|(id, _)| *id == i).map(|(_, plan)| plan);
            if backlit_atlas && let Some(p) = &mut plan {
                p.layout(stride - 4, height - 4);
            }
            let emboss = relief.take_if(|(id, _)| *id == i).map(|(_, plan)| plan);
            if m.tint.is_some() {
                issues.push(json!({"code":"baked_vertex_colors","material":m.name}));
            }
            if reuse.is_none() {
                let colors = match &m.tint {
                    Some(field) => {
                        field.raster(&objects[field.object], stride, height, &mut raster_budget)?
                    }
                    None => Vec::new(),
                };
                let pixels = m.paint(
                    &images,
                    [stride, height],
                    &colors,
                    paint_options,
                    filter,
                    (plan.as_ref(), emboss.as_ref()),
                );
                if grid == 1 && strips.is_none() {
                    atlas = pixels;
                } else {
                    if i == 0 {
                        atlas = vec![pixels[0]; size * size];
                    }
                    for (row, data) in pixels.chunks_exact(stride).enumerate() {
                        let a = (y + row) * size + x;
                        atlas[a..a + stride].copy_from_slice(data);
                    }
                }
            }
            let active_ao = m.active_ao(paint_options);
            if active_ao.is_none() && m.ao.is_some() {
                issues.push(json!({"code":"ignored_occlusion","material":m.name}));
            }
            if m.glass_reflection(paint_options) {
                issues.push(json!({"code":"glass_specular_proxy","material":m.name}));
                if m.layers.cutout_sheet() {
                    issues.push(json!({"code":"reflective_cutout","material":m.name}));
                }
            }
            if m.coated_panel(paint_options) {
                issues.push(json!({"code":"coated_panel_proxy","material":m.name}));
            }
            for (channel, active) in [
                ("Sheen Weight", m.layers.sheen.max_element() > 0.),
                ("Coat Weight", m.layers.coat > 0.),
                ("Transmission Weight", m.layers.transmission > 0.),
                ("Diffuse Transmission", m.layers.diffuse > 0.),
                ("Ambient Occlusion", active_ao.is_some_and(|s| s > 0.)),
                ("Emission Strength", m.emission != Vec3::ZERO),
            ] {
                if active {
                    issues.push(
                        json!({"code":"approximate_lobe","material":m.name,"channel":channel}),
                    );
                }
            }
            let wall = if m.glass_reflection(paint_options)
                && materials.len() <= 16
                && m.metal == 0.
                && m.tint.is_none()
                && !m.sides
                && strips.is_none()
            {
                if m.base == Vec3::ONE
                    && m.rough == 0.
                    && m.textures().count() == 1
                    && m.layers.clear_wall(&images)
                {
                    Some(super::hollow::Wall::Clear(m.layers.slab_throughput))
                } else if m.rough <= 0.2 && m.textures().next().is_none() {
                    m.layers
                        .tinted_wall(m.base)
                        .map(|(alpha, metal)| super::hollow::Wall::Tinted { alpha, metal })
                } else {
                    None
                }
            } else {
                None
            };
            tiles.push(Tile {
                name: m.name.clone(),
                rect: [x + 2, y + 2, stride - 4],
                fit_height: Some(height - 4),
                wall,
                strips: strips.clone(),
                constant: m.tint.is_none() && m.textures().next().is_none(),
                clear_sheet: m.glass_reflection(paint_options)
                    && m.layers.clear_sheet()
                    && m.metal == 0.
                    && m.rough == 0.
                    && m.textures().next().is_none(),
                glossy_coat: if adaptive && m.mr.is_none() && m.layers.transmission == 0. {
                    (m.layers.coat * m.metal * (1. - m.rough)).clamp(0., 1.)
                } else {
                    0.
                },
                panel: plan,
                relief: emboss,
                double_sided: m.sides,
            });
        }
        if reuse.is_none()
            && let Some(s) = strips
        {
            s.fill(&mut atlas, &materials, &images);
        }
        Ok(Import {
            samples,
            atlas: reuse.unwrap_or_else(|| atlas.into_flattened()),
            stage: Stage {
                meters_per_unit: None,
                basis: Some(basis.transpose().to_cols_array_2d()),
                size,
                tiles,
                objects,
                issues,
                center: ((lo + hi) * 0.5).to_array(),
                scale: 3.65 / (hi - lo).max_element(),
                lamps: vec![],
                probes: vec![],
                obstacles: vec![],
                colliders: vec![],
                times: vec![1],
                fps: 24.,
                bones: json!({}),
                particles: vec![vec![]],
                clips: vec![],
                material_audit: Some(audit),
            },
        })
    }
}
