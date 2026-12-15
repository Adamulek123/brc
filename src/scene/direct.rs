//! Static GLB path with embedded geometry and embedded or local textures.
mod texture_png;
use super::{Group, Object, Stage, Tile};
use anyhow::{Context, Result, bail, ensure};
use glam::{Mat3, Mat4, Vec2, Vec3};
use rayon::prelude::*;
use serde_json::{Value, json};
use std::{collections::BTreeMap, fs, path::Path};

pub(super) struct Import {
    pub stage: Stage,
    pub atlas: Vec<u8>,
    pub samples: std::sync::Arc<[Vec<[f32; 6]>]>,
}

impl Import {
    pub fn save(&self, dir: &Path) -> Result<()> {
        fs::create_dir(dir)?;
        for (index, vertices) in self.samples.iter().enumerate() {
            let bytes: Vec<u8> = vertices
                .as_flattened()
                .iter()
                .flat_map(|x| x.to_le_bytes())
                .collect();
            fs::write(dir.join(format!("{index}-0.bin")), bytes)?;
        }
        fs::write(dir.join("atlas.bin"), &self.atlas)?;
        fs::write(dir.join("scene.brcstage"), serde_json::to_vec(&self.stage)?)?;
        Ok(())
    }
}

struct Pixels {
    width: usize,
    height: usize,
    data: Vec<u8>,
}
impl Pixels {
    fn read(
        image: gltf::Image<'_>,
        bin: &[u8],
        root: &Path,
        budget: &std::sync::atomic::AtomicUsize,
        dependency: &mut Option<Value>,
    ) -> Result<Self> {
        let contents;
        let (raw, mime_type) = match image.source() {
            gltf::image::Source::View { view, mime_type } => (
                &bin[view.offset()..view.offset() + view.length()],
                mime_type,
            ),
            gltf::image::Source::Uri { uri, .. } => {
                ensure!(
                    !uri.is_empty()
                        && uri.split('/').all(|v| !v.is_empty()
                            && v != "."
                            && v != ".."
                            && v.bytes()
                                .all(|c| c.is_ascii_alphanumeric() || b"._- ".contains(&c))),
                    "expected relative image path"
                );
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
            ensure!(
                (1..=4096).contains(&width) && (1..=4096).contains(&height),
                "invalid texture size"
            );
            let n = width * height * 3;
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
                let data = jpeg.decode()?;
                ensure!(data.len() == width * height * 3, "expected RGB image");
                Ok(Self {
                    width,
                    height,
                    data,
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
                ensure!(
                    depth == png::BitDepth::Eight
                        && matches!(color, png::ColorType::Rgb | png::ColorType::Rgba),
                    "expected RGB(A)8 image"
                );
                let channels = if color == png::ColorType::Rgba { 4 } else { 3 };
                if let Some(data) = texture_png::decode(raw, width, height, channels) {
                    return Ok(Self {
                        width,
                        height,
                        data,
                    });
                }
                let mut data = vec![0; reader.output_buffer_size().context("PNG too large")?];
                reader.next_frame(&mut data)?;
                if color == png::ColorType::Rgba {
                    // OPAQUE glTF materials ignore the source alpha channel.
                    for i in 0..width * height {
                        data.copy_within(4 * i..4 * i + 3, 3 * i);
                    }
                    data.truncate(3 * width * height);
                }
                Ok(Self {
                    width,
                    height,
                    data,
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
    fn sample(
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

#[derive(Clone, Copy, PartialEq)]
struct Map {
    index: usize,
    nearest: bool,
}
fn texture(t: gltf::Texture<'_>, set: u32, transform: Option<&Value>) -> Result<Map> {
    use gltf::texture::WrappingMode::Repeat;
    let sampler = t.sampler();
    ensure!(
        set == 0 && sampler.wrap_s() == Repeat && sampler.wrap_t() == Repeat,
        "expected repeating TEXCOORD_0"
    );
    if let Some(value) = transform {
        ensure!(
            value
                .as_object()
                .is_some_and(|o| o.keys().all(|k| k == "texCoord"))
                && value.get("texCoord").is_none_or(|s| s.as_u64() == Some(0)),
            "unsupported UV transform"
        );
    }
    Ok(Map {
        index: t.source().index(),
        nearest: sampler.mag_filter() == Some(gltf::texture::MagFilter::Nearest),
    })
}

struct Material {
    base: Vec3,
    alpha: u8,
    color: Option<Map>,
    mr: Option<Map>,
    normal: Option<Map>,
    ao: Option<Map>,
    occlusion_strength: f32,
    emissive: Option<Map>,
    emission: Vec3,
    strength: f32,
    metal: f32,
    rough: f32,
    coat: f32,
    coat_rough: f32,
    sheen: Vec3,
    min: Vec2,
    max: Vec2,
    name: String,
    sides: bool,
}

fn factor(v: &Value, key: &str) -> f32 {
    v[key].as_f64().unwrap_or_default() as f32
}

impl Material {
    fn new(m: gltf::Material<'_>) -> Result<Self> {
        let p = m.pbr_metallic_roughness();
        let base = p.base_color_factor();
        use gltf::material::AlphaMode;
        let alpha = match m.alpha_mode() {
            AlphaMode::Opaque => 255,
            _ if p.base_color_texture().is_some() => {
                bail!("textured transparency requires Blender")
            }
            AlphaMode::Blend => (base[3].clamp(0., 1.) * 255.).round() as u8,
            AlphaMode::Mask => {
                if base[3] >= m.alpha_cutoff().unwrap_or(0.5) {
                    255
                } else {
                    0
                }
            }
        };
        let emission = Vec3::from_array(m.emissive_factor());
        let ao = m.occlusion_texture();
        let occlusion_strength = ao.as_ref().map_or(0., |t| t.strength());
        ensure!(
            emission.min_element() >= 0.
                && emission.max_element() <= 1.
                && (0.0..=1.0).contains(&occlusion_strength),
            "invalid AO or emission factor"
        );
        ensure!(
            m.extension_value("KHR_materials_emissive_strength")
                .is_none(),
            "unsupported emissive strength"
        );
        let coat = m
            .extension_value("KHR_materials_clearcoat")
            .unwrap_or(&Value::Null);
        let sheen = m
            .extension_value("KHR_materials_sheen")
            .unwrap_or(&Value::Null);
        for ext in [coat, sheen] {
            ensure!(
                ext.as_object()
                    .is_none_or(|o| o.keys().all(|k| !k.ends_with("Texture"))),
                "textured extension"
            );
        }
        let tint = &sheen["sheenColorFactor"];
        let normal = m.normal_texture();
        let tex = |info: gltf::texture::Info<'_>| {
            texture(
                info.texture(),
                info.tex_coord(),
                info.extension_value("KHR_texture_transform"),
            )
        };
        Ok(Self {
            base: Vec3::from_slice(&base),
            alpha,
            color: p.base_color_texture().map(tex).transpose()?,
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
            emissive: m.emissive_texture().map(tex).transpose()?,
            occlusion_strength,
            ao: ao
                .map(|t| {
                    texture(
                        t.texture(),
                        t.tex_coord(),
                        t.extension_value("KHR_texture_transform"),
                    )
                })
                .transpose()?,
            metal: p.metallic_factor(),
            rough: p.roughness_factor(),
            coat: factor(coat, "clearcoatFactor"),
            coat_rough: factor(coat, "clearcoatRoughnessFactor"),
            sheen: Vec3::from_array(std::array::from_fn(|i| {
                tint[i].as_f64().unwrap_or_default() as f32
            })),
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
    }

    fn paint(&self, images: &[Option<Pixels>], width: usize, blender_atlas: bool) -> Vec<[u8; 10]> {
        let span = (self.max - self.min).max(Vec2::splat(1e-4));
        let repeat = self.min.min_element() < -0.0001 || self.max.max_element() > 1.0001;
        let mut pixels = vec![[0u8; 10]; width * width];
        let image = |id: Option<Map>| {
            id.map(|i| {
                (
                    images[i.index].as_ref().unwrap(),
                    blender_atlas || i.nearest,
                )
            })
        };
        let (color, mr, normal) = (image(self.color), image(self.mr), image(self.normal));
        let (ao, emissive) = (image(self.ao), image(self.emissive));
        // The bridge samples image pixels at point centers and leaves glTF
        // occlusion disconnected. This policy belongs to one profile only.
        let strength = if blender_atlas {
            0.
        } else {
            self.occlusion_strength
        };
        let composite = strength > 0. || self.emission != Vec3::ZERO;
        let linear = |x: f32| {
            if x <= 0.04045 {
                x / 12.92
            } else {
                ((x + 0.055) / 1.055).powf(2.4)
            }
        };
        let srgb = |x: f32| {
            if x <= 0.0031308 {
                x * 12.92
            } else {
                1.055 * x.powf(1. / 2.4) - 0.055
            }
        };
        let byte = |x: f32| (x * 255. + 0.5) as u8;
        let tint = self.sheen.max_element();
        let decode: [f32; 256] = std::array::from_fn(|i| linear(i as f32 / 255.));
        let transfer: [[u8; 256]; 3] = if composite {
            [[0; 256]; 3]
        } else {
            std::array::from_fn(|c| {
                std::array::from_fn(|i| {
                    let x = decode[i] * self.base[c];
                    byte(srgb(x + (self.sheen[c] - x * tint) * 0.15))
                })
            })
        };
        let paint = |uv: Vec2, bridge| {
            let m = mr.map_or(Vec3::ONE, |(i, f)| i.sample(uv, f, None, bridge));
            let n = normal.map_or(Vec3::new(0.5, 0.5, 1.), |(i, f)| {
                let v = (i.sample(uv, f, None, bridge) * 2. - Vec3::ONE)
                    * Vec3::new(self.strength, self.strength, 1.);
                v.normalize_or_zero() * 0.5 + Vec3::splat(0.5)
            });
            // Keep the existing base filter and byte quantization independent
            // of AO and emission. Apply the composite in linear light.
            let c = color.map_or(Vec3::ONE, |(i, f)| i.sample(uv, f, None, bridge));
            let indices = c.to_array().map(|x| byte(x) as usize);
            let (rgb, mask) = if composite {
                let base = self.base * Vec3::from_array(indices.map(|i| decode[i]));
                let occlusion = if strength == 0. {
                    1.
                } else if self.ao == self.mr {
                    m.x
                } else {
                    ao.map_or(1., |(i, f)| i.sample(uv, f, None, bridge).x)
                };
                let visibility = 1. + strength * (occlusion - 1.);
                let shaded = (base + (self.sheen - base * tint) * 0.15) * visibility;
                let glow = self.emission
                    * emissive.map_or(Vec3::ONE, |(i, f)| i.sample(uv, f, Some(&decode), bridge));
                // As in the Blender bridge the runtime has one shared tint
                // and a scalar mask. Occlusion never attenuates emission.
                let peak = glow.max_element();
                let c = shaded * (1. - peak) + glow;
                (c.to_array().map(|x| byte(srgb(x))), byte(peak))
            } else {
                (
                    std::array::from_fn::<_, 3, _>(|k| transfer[k][indices[k]]),
                    0,
                )
            };
            let rough = m.y * self.rough;
            [
                rgb[0],
                rgb[1],
                rgb[2],
                self.alpha,
                byte(n.x),
                byte(n.y),
                byte(n.z),
                byte(m.z * self.metal),
                byte(rough + self.coat * (self.coat_rough - rough)),
                mask,
            ]
        };
        if self.textures().next().is_none() {
            pixels.fill(paint(Vec2::ZERO, None));
            return pixels;
        }
        let w = width - 4;
        // A single color texture over the unit square can share coordinate
        // arithmetic across the tile. Preserve texel rounding and lerp order.
        if !repeat
            && !blender_atlas
            && !composite
            && mr.is_none()
            && normal.is_none()
            && let Some((img, nearest)) = color
        {
            let axis = |a: usize, len: usize| {
                let uv = (a.clamp(2, w + 1) as f32 - 1.5) / w as f32;
                Pixels::axis(uv, len)
            };
            let cols = (0..width).map(|i| axis(i, img.width)).collect::<Vec<_>>();
            let fixed = paint(Vec2::ZERO, None);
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
                        let rgb = if nearest {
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
                for (x, pixel) in row.iter_mut().enumerate() {
                    let axis = |a: usize| (a.clamp(2, w + 1) as f32 - 1.5) / w as f32;
                    let uv = Vec2::new(axis(x), axis(y));
                    let bridge = blender_atlas.then(|| {
                        let coord = |a: usize, k: usize| {
                            // Integer translations of a unit tile must resolve
                            // the same exact ties as the original tile.
                            (!repeat || (self.min[k].fract() == 0. && span[k] == 1.))
                                .then(|| a.clamp(2, w + 1) - 2)
                        };
                        (coord(x, 0), coord(y, 1), w)
                    });
                    *pixel = paint(if repeat { self.min + uv * span } else { uv }, bridge);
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
    objects: std::sync::Arc<[Object]>,
    samples: std::sync::Arc<[Vec<[f32; 6]>]>,
    audit: Vec<String>,
    basis: Mat4,
    lo: Vec3,
    hi: Vec3,
    grid: usize,
    materials: std::sync::Arc<[Material]>,
    images: std::sync::Arc<[Option<Pixels>]>,
}

pub(super) fn decode(input: &Path, smallest: usize) -> Result<Source> {
    use sha2::{Digest, Sha256};
    use std::io::Read;
    let input = input.canonicalize()?;
    let root = input.parent().context("missing GLB directory")?;
    let mut file = fs::File::open(&input)?;
    let physical = file.metadata()?.len();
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
        || std::panic::catch_unwind(|| read_scene(root, &bytes, smallest)),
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

fn read_scene(root: &Path, bytes: &[u8], smallest: usize) -> Result<(Scene, Vec<Value>)> {
    // Gltf::from_slice would copy the entire BIN. Borrow it through image decode.
    let glb = gltf::binary::Glb::from_slice(bytes)?;
    let file = gltf::Document::from_json(gltf::json::deserialize::from_slice(&glb.json)?)?;
    let bin = glb.bin.as_deref().context("missing GLB binary chunk")?;
    ensure!(file.buffers().len()==1 && file.buffers().all(|b|matches!(b.source(),gltf::buffer::Source::Bin) && b.length()<=bin.len()),"expected one embedded GLB buffer");
    for view in file.views() {
        ensure!(
            view.offset()
                .checked_add(view.length())
                .is_some_and(|end| end <= bin.len()),
            "invalid GLB view"
        );
    }
    for a in file.accessors() {
        let v = a.view().context("missing accessor view")?;
        let stride = v.stride().unwrap_or(a.size());
        ensure!(
            a.sparse().is_none()
                && a.count() > 0
                && stride >= a.size()
                && (a.count() - 1)
                    .checked_mul(stride)
                    .and_then(|n| n.checked_add(a.size()))
                    .and_then(|n| n.checked_add(a.offset()))
                    .is_some_and(|end| end <= v.length()),
            "invalid or sparse accessor"
        );
    }
    ensure!(
        file.skins().len() == 0 && file.animations().len() == 0,
        "animated GLB requires Blender"
    );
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
        ensure!(
            matches!(
                ext,
                "KHR_materials_clearcoat" | "KHR_materials_sheen" | "KHR_materials_ior"
            ),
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
    let mut seen = vec![false; file.nodes().len()];
    let mut lo = Vec3::splat(f32::INFINITY);
    let mut hi = Vec3::splat(f32::NEG_INFINITY);
    let mut materials = Vec::new();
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
        let Some(mesh) = node.mesh() else { continue };
        let axes = Mat3::from_mat4(world);
        ensure!(
            axes.determinant().abs() > 1e-20 && world.is_finite(),
            "singular transform"
        );
        let transpose = axes.inverse().transpose();
        for p in mesh.primitives() {
            ensure!(
                p.mode() == gltf::mesh::Mode::Triangles
                    && p.morph_targets().len() == 0
                    && p.get(&gltf::Semantic::Colors(0)).is_none(),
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
                ensure!(
                    a.dimensions() == D::Scalar
                        && matches!(a.data_type(), T::U8 | T::U16 | T::U32)
                        && !a.normalized(),
                    "invalid index accessor"
                );
            }
            if let Some(a) = p.get(&gltf::Semantic::TexCoords(0)) {
                ensure!(
                    a.dimensions() == D::Vec2
                        && matches!(
                            (a.data_type(), a.normalized()),
                            (T::F32, false) | (T::U8 | T::U16, true)
                        ),
                    "invalid UV accessor"
                );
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
            let mat = p.material();
            let id = match ids.get(&mat.index()) {
                Some(&i) => i,
                None => {
                    let i = materials.len();
                    ids.insert(mat.index(), i);
                    materials.push(Material::new(mat)?);
                    i
                }
            };
            let m = &mut materials[id];
            let mut idx: Vec<_> = match reader.read_indices() {
                Some(i) => i.into_u32().collect(),
                None => (0..v.len() as u32).collect(),
            };
            ensure!(
                idx.len().is_multiple_of(3) && idx.iter().all(|i| (*i as usize) < v.len()),
                "bad indices"
            );
            if axes.determinant() < 0. {
                for tri in idx.chunks_exact_mut(3) {
                    tri.swap(0, 2)
                }
            }
            let mut uv = match reader.read_tex_coords(0) {
                Some(r) => r.into_f32().collect::<Vec<_>>(),
                None => {
                    ensure!(m.textures().next().is_none(), "missing texture coordinates");
                    vec![[0.; 2]; v.len()]
                }
            };
            ensure!(uv.len() == v.len(), "UV count");
            ensure!(uv.iter().flatten().all(|x| x.is_finite()), "non-finite UV");
            let mut compact = vec![u32::MAX; v.len()];
            for &corner in &idx {
                compact[corner as usize] = 0;
            }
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
                kept += 1;
                let p = Vec2::from_array(uv[i]);
                m.min = m.min.min(p);
                m.max = m.max.max(p);
            }
            v.truncate(kept);
            uv.truncate(kept);
            for corner in &mut idx {
                *corner = compact[*corner as usize];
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
    let mut used = vec![false; file.images().len()];
    for m in &materials {
        for id in m.textures() {
            used[id.index] = true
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
    let images = images
        .into_par_iter()
        .zip(used)
        .zip(&mut dependencies)
        .map(|((image, needed), dependency)| {
            needed
                .then(|| Pixels::read(image, bin, root, &budget, dependency))
                .transpose()
        })
        .collect::<Result<Vec<_>>>()?;
    Ok((
        Scene {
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

impl Scene {
    // Two small models can share the worker pool. Check actual retained
    // allocations, including the alpha capacity of compacted RGBA images.
    pub(super) fn compact_fit(&self) -> bool {
        if self.objects.len() > 32
            || self.materials.len() != 1
            || self.materials[0].alpha != 255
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
            .map(|p| p.data.capacity())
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
            && geometry <= 384 * 1024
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

    pub(super) fn paint(
        self,
        size: usize,
        blender_atlas: bool,
        reuse: Option<Vec<u8>>,
    ) -> Result<Import> {
        // A second verdict may request a smaller atlas than the first.
        self.check_size(size)?;
        std::panic::catch_unwind(|| self.build(size, blender_atlas, reuse))
            .map_err(|_| anyhow::anyhow!("invalid GLB structure"))
    }

    fn build(self, size: usize, blender_atlas: bool, reuse: Option<Vec<u8>>) -> Import {
        let Scene {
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
        for (i, m) in materials.iter().enumerate() {
            let x = i % grid * stride;
            let y = i / grid * stride;
            if reuse.is_none() {
                let pixels = m.paint(&images, stride, blender_atlas);
                if grid == 1 {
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
            if blender_atlas && m.ao.is_some() {
                issues.push(json!({"code":"ignored_occlusion","material":m.name}));
            }
            for (channel, active) in [
                ("Sheen Weight", m.sheen.max_element() > 0.),
                ("Coat Weight", m.coat > 0.),
                (
                    "Ambient Occlusion",
                    m.occlusion_strength > 0. && !blender_atlas,
                ),
                ("Emission Strength", m.emission != Vec3::ZERO),
            ] {
                if active {
                    issues.push(
                        json!({"code":"approximate_lobe","material":m.name,"channel":channel}),
                    );
                }
            }
            tiles.push(Tile {
                name: m.name.clone(),
                rect: [x + 2, y + 2, stride - 4],
                double_sided: m.sides,
            });
        }
        Import {
            samples,
            atlas: reuse.unwrap_or_else(|| atlas.into_flattened()),
            stage: Stage {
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
        }
    }
}
