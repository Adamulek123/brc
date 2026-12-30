//! Native material layers. Keep texture coordinates and filtering on each
//! binding: one image can be reused by several maps with different transforms.
use super::{Context, Pixels, Result, Value, Vec2, Vec3, ensure};
use glam::Affine2;
use gltf::material::AlphaMode;
use serde::Deserialize;

pub(super) type Bridge = Option<(Option<usize>, Option<usize>, usize)>;

#[derive(Clone, Copy, PartialEq)]
pub(super) struct Map {
    pub index: usize,
    pub set: u32,
    pub srgb: bool,
    pub nearest: bool,
    pub point_minification: bool,
    pub transform: Option<Affine2>,
}

impl Map {
    pub fn color(mut self) -> Self {
        self.srgb = true;
        self
    }

    pub fn transform(&mut self, offset: [f32; 2], rotation: f32, scale: [f32; 2]) -> Result<()> {
        let t = Affine2::from_scale_angle_translation(scale.into(), rotation, offset.into());
        ensure!(t.is_finite(), "invalid texture transform");
        self.transform = (t != Affine2::IDENTITY).then_some(t);
        Ok(())
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Transform {
    #[serde(default)]
    offset: [f32; 2],
    #[serde(default)]
    rotation: f32,
    #[serde(default = "unit")]
    scale: [f32; 2],
    tex_coord: Option<u32>,
}
fn unit() -> [f32; 2] {
    [1., 1.]
}

pub(super) fn texture(t: gltf::Texture<'_>, set: u32, transform: Option<&Value>) -> Result<Map> {
    use gltf::texture::MinFilter::{Nearest, NearestMipmapLinear, NearestMipmapNearest};
    use gltf::texture::WrappingMode::Repeat;
    let sampler = t.sampler();
    ensure!(
        sampler.wrap_s() == Repeat && sampler.wrap_t() == Repeat,
        "expected repeating texture"
    );
    let mut map = Map {
        index: t.source().index(),
        srgb: false,
        set,
        nearest: sampler.mag_filter() == Some(gltf::texture::MagFilter::Nearest),
        point_minification: matches!(
            sampler.min_filter(),
            Some(Nearest | NearestMipmapNearest | NearestMipmapLinear)
        ),
        transform: None,
    };
    if let Some(raw) = transform {
        ensure!(raw.is_object(), "invalid texture transform");
        let p = Transform::deserialize(raw)?;
        map.set = p.tex_coord.unwrap_or(set);
        map.transform(p.offset, p.rotation, p.scale)?;
    }
    Ok(map)
}

#[derive(Clone, Copy)]
pub(super) struct Sample<'a> {
    pub img: &'a Pixels,
    pub map: Map,
}
impl<'a> Sample<'a> {
    pub fn new(map: Map, images: &'a [Option<Pixels>], mips: &'a [(Map, Pixels)]) -> Self {
        Self {
            img: mips.iter().find(|(m, _)| *m == map).map_or_else(
                || images[map.index].as_ref().expect("referenced image"),
                |(_, pixels)| pixels,
            ),
            map,
        }
    }
    fn get<const ALPHA: bool>(
        self,
        mut uv: Vec2,
        decode: Option<&[f32; 256]>,
        mut bridge: Bridge,
    ) -> Vec3 {
        if let Some(t) = self.map.transform {
            uv = t.transform_point2(uv);
            bridge = bridge.map(|(_, _, s)| (None, None, s));
        }
        self.img
            .sample::<ALPHA>(uv, self.map.nearest, decode, bridge)
    }
    pub fn rgb(self, uv: Vec2, decode: Option<&[f32; 256]>, bridge: Bridge) -> Vec3 {
        self.get::<false>(uv, decode, bridge)
    }
    fn alpha(self, uv: Vec2, bridge: Bridge) -> f32 {
        if self.img.alpha.is_empty() {
            1.
        } else {
            self.get::<true>(uv, None, bridge).x
        }
    }
}

pub(super) struct Layers {
    mode: AlphaMode,
    cutoff: f32,
    opacity: f32,
    specular: Vec3,
    specular_map: Option<Map>,
    specular_color: Option<Map>,
    pub coat: f32,
    coat_rough: f32,
    coat_map: Option<Map>,
    coat_rough_map: Option<Map>,
    pub sheen: Vec3,
    sheen_rough: f32,
    sheen_map: Option<Map>,
    sheen_rough_map: Option<Map>,
    pub transmission: f32,
    pub slab_throughput: f32,
    transmission_map: Option<Map>,
    emits: bool,
    has_cutout: bool,
    pub(super) backlit_coating: bool,
    pub diffuse: f32,
    diffuse_map: Option<Map>,
    diffuse_tint: Vec3,
    diffuse_color: Option<Map>,
    thickness: f32,
    thickness_map: Option<Map>,
    attenuation: Vec3,
    distance: f32,
    pub emissive_strength: f32,
}

impl Layers {
    // Restrict the vessel approximation to clear, uncoated, untinted
    // interfaces. A color absorption map or a varying transmission mask
    // must keep its authored UVs and the ordinary material path.
    pub(super) fn clear_wall(&self, images: &[Option<Pixels>]) -> bool {
        self.mode == AlphaMode::Opaque
            && self.transmission == 1.
            && self.transmission_map.is_none()
            && self.thickness > 0.
            && self.attenuation == Vec3::ONE
            && self.coat == 0.
            && self.sheen == Vec3::ZERO
            && self.diffuse == 0.
            && (0.90..=0.94).contains(&self.slab_throughput)
            // Only green encodes thickness. Constant masks, including a
            // zero-thickness sheet, must match the unmapped material path.
            && self.thickness_map.is_some_and(|map| {
                let data = &images[map.index].as_ref().expect("referenced image").data;
                data.chunks_exact(3).skip(1).any(|p| p[1] != data[1])
            })
    }

    // For a wall with two visible boundaries the product of their straight
    // throughputs should match one traversal of the material. A single alpha
    // cannot filter RGB independently. Preserve mean transmitted energy
    // across two walls (four interfaces) in a hollow vessel.
    pub(super) fn tinted_wall(&self, base: Vec3) -> Option<(u8, u8)> {
        if self.mode != AlphaMode::Opaque
            || self.transmission != 1.
            || !self.uniform_volume()
            || !self.distance.is_finite()
            || self.attenuation.min_element() == self.attenuation.max_element()
            || self.coat != 0.
            || self.sheen != Vec3::ZERO
            || self.diffuse != 0.
            || self.specular != Vec3::ONE
            || !(0.90..=0.94).contains(&self.slab_throughput)
        {
            return None;
        }
        let tint = base * self.attenuation.powf(self.thickness / self.distance);
        if tint.min_element() < 0.5 {
            return None;
        }
        let rms = (tint.length_squared() / 3.).sqrt();
        let alpha = super::byte(1. - (self.slab_throughput * rms).sqrt());
        // Recover single-interface Fresnel reflectance from slab throughput.
        // Reserve only this fraction of the covered energy for reflection.
        // The metal proxy interpolates between a dielectric and a white
        // mirror before tinting. Solve against quantized alpha.
        let f0 = (1. - self.slab_throughput) / (1. + self.slab_throughput);
        let reflected = (f0 * 255. / f32::from(alpha)).min(1.);
        let metal = super::byte((reflected - f0) / (1. - f0));
        Some((alpha, metal))
    }

    pub(super) fn uniform_volume(&self) -> bool {
        self.transmission > 0.
            && self.transmission_map.is_none()
            && self.thickness > 0.
            && self.thickness_map.is_none()
            && self.slab_throughput > 0.
    }

    // Fit a single reflective lobe to a textured slab. Use roughness to
    // soften broad returns, roll off saturated pigment, and deduct the
    // interface loss at both boundaries. This does not model refraction.
    pub(super) fn volume_response(&self, c: Vec3, rough: f32, t: f32) -> (Vec3, f32) {
        // The first-order fit is only useful for moderate attenuation.
        // Bound its loss to retain pigment even at unit roughness.
        let gain = (1. + 2. * t * (1. / 3. - rough) - t * t * c.max_element()).max(1. / 3.);
        let rgb = c * (Vec3::ONE - c * (t / 3.)) * gain;
        let metal = t * (1. - 2. * t * (1. - self.slab_throughput)).max(0.);
        (rgb.min(Vec3::ONE), metal)
    }

    pub fn new(m: &gltf::Material<'_>, file: &gltf::Document, opacity: f32) -> Result<Self> {
        let ext = |key| m.extension_value(key).unwrap_or(&Value::Null);
        let spec = ext("KHR_materials_specular");
        let coat = ext("KHR_materials_clearcoat");
        let sheen = ext("KHR_materials_sheen");
        let transmission = ext("KHR_materials_transmission");
        let diffuse = ext("KHR_materials_diffuse_transmission");
        let volume = ext("KHR_materials_volume");
        let number = |obj: &Value, key: &str, default: f32, max: f32| -> Result<f32> {
            let Some(v) = obj.get(key) else {
                return Ok(default);
            };
            let x = f32::deserialize(v)?;
            ensure!((0.0..=max).contains(&x), "invalid {key}");
            Ok(x)
        };
        let factor = |obj, key| number(obj, key, 0., 1.);
        let color = |obj: &Value, key: &str, default: Vec3| -> Result<Vec3> {
            let Some(v) = obj.get(key) else {
                return Ok(default);
            };
            let x = Vec3::from_array(<[f32; 3]>::deserialize(v)?);
            ensure!(
                x.is_finite() && x.min_element() >= 0. && x.max_element() <= 1.,
                "invalid {key}"
            );
            Ok(x)
        };
        let map = |obj: &Value, key: &str| -> Result<Option<Map>> {
            let Some(info) = obj.get(key) else {
                return Ok(None);
            };
            let index = usize::deserialize(&info["index"])?;
            let tex = file
                .textures()
                .nth(index)
                .with_context(|| format!("invalid {key} index"))?;
            let set = info
                .get("texCoord")
                .map(u32::deserialize)
                .transpose()?
                .unwrap_or(0);
            let transform = info
                .get("extensions")
                .and_then(|e| e.get("KHR_texture_transform"));
            Ok(Some(texture(tex, set, transform)?))
        };
        ensure!(
            coat.get("clearcoatNormalTexture").is_none(),
            "independent clearcoat normals require Blender"
        );
        let distance = number(volume, "attenuationDistance", f32::INFINITY, f32::MAX)?;
        ensure!(distance > 0., "invalid attenuationDistance");
        let ior = number(ext("KHR_materials_ior"), "ior", 1.5, f32::MAX)?;
        ensure!(
            crate::automation::glb::valid_ior(ior),
            "invalid refractive index"
        );
        let cutoff = m.alpha_cutoff().unwrap_or(0.5);
        let emits = m.emissive_factor().iter().any(|&v| v > 0.);
        ensure!(
            cutoff >= 0. && (0.0..=1.0).contains(&opacity),
            "invalid alpha"
        );
        Ok(Self {
            mode: m.alpha_mode(),
            opacity,
            cutoff,
            specular: color(spec, "specularColorFactor", Vec3::ONE)?
                * number(spec, "specularFactor", 1., 1.)?,
            specular_map: map(spec, "specularTexture")?,
            specular_color: map(spec, "specularColorTexture")?.map(Map::color),
            coat: factor(coat, "clearcoatFactor")?,
            coat_rough: factor(coat, "clearcoatRoughnessFactor")?,
            coat_map: map(coat, "clearcoatTexture")?,
            coat_rough_map: map(coat, "clearcoatRoughnessTexture")?,
            sheen: color(sheen, "sheenColorFactor", Vec3::ZERO)?,
            sheen_rough: factor(sheen, "sheenRoughnessFactor")?,
            sheen_map: map(sheen, "sheenColorTexture")?.map(Map::color),
            sheen_rough_map: map(sheen, "sheenRoughnessTexture")?,
            transmission: factor(transmission, "transmissionFactor")?,
            slab_throughput: slab_throughput(ior),
            transmission_map: map(transmission, "transmissionTexture")?,
            emits,
            has_cutout: false,
            backlit_coating: m.alpha_mode() == AlphaMode::Mask
                && m.emissive_texture().is_some()
                && emits,
            diffuse: factor(diffuse, "diffuseTransmissionFactor")?,
            diffuse_map: map(diffuse, "diffuseTransmissionTexture")?,
            diffuse_color: map(diffuse, "diffuseTransmissionColorTexture")?.map(Map::color),
            diffuse_tint: color(diffuse, "diffuseTransmissionColorFactor", Vec3::ONE)?,
            thickness: number(volume, "thicknessFactor", 0., f32::MAX)?,
            thickness_map: map(volume, "thicknessTexture")?,
            attenuation: color(volume, "attenuationColor", Vec3::ONE)?,
            distance,
            emissive_strength: number(
                ext("KHR_materials_emissive_strength"),
                "emissiveStrength",
                1.,
                f32::MAX,
            )?,
        })
    }

    pub fn textures(&self) -> impl Iterator<Item = Map> {
        [
            self.specular_map,
            self.specular_color,
            self.coat_map,
            self.coat_rough_map,
            self.sheen_map,
            self.sheen_rough_map,
            self.transmission_map,
            self.diffuse_map,
            self.diffuse_color,
            self.thickness_map,
        ]
        .into_iter()
        .flatten()
    }
    pub fn alpha_maps(&self, base: Option<Map>) -> impl Iterator<Item = Map> {
        [
            self.specular_map,
            base.filter(|_| self.mode != AlphaMode::Opaque),
            self.diffuse_map,
            self.sheen_rough_map,
        ]
        .into_iter()
        .flatten()
    }
    pub(super) fn opaque(&self, has_alpha_plane: bool) -> bool {
        // Some exporters mark an RGB JPEG as BLEND even when base and
        // vertex opacity are exactly one. Do not infer this from fitted
        // texels, which can miss small transparent regions in the source.
        let solid = match self.mode {
            AlphaMode::Opaque => true,
            AlphaMode::Blend => !has_alpha_plane && self.opacity == 1.,
            AlphaMode::Mask => !has_alpha_plane && self.opacity >= self.cutoff,
        };
        solid && self.transmission == 0. && self.diffuse == 0.
    }
    pub fn simple(&self) -> bool {
        self.mode == AlphaMode::Opaque && self.textures().next().is_none()
    }
    pub(super) fn transmissive_solid(&self) -> bool {
        self.transmission > 0. && self.thickness > 0.
    }
    pub fn composite(&self) -> bool {
        self.sheen_map.is_some() || self.diffuse > 0. || self.distance.is_finite()
    }
    pub fn opacity(&self, alpha: f32) -> u8 {
        let a = match self.mode {
            AlphaMode::Opaque => 1.,
            AlphaMode::Blend => self.opacity * alpha,
            AlphaMode::Mask => u8::from(self.opacity * alpha >= self.cutoff) as f32,
        };
        (a * 255.).round() as u8
    }
    pub fn is_dielectric_sheet_or_solid(&self) -> bool {
        self.transmission > 0. && (self.mode == AlphaMode::Opaque || self.cutout_sheet())
    }

    pub(super) fn clear_sheet(&self) -> bool {
        self.mode == AlphaMode::Opaque
            && self.transmission == 1.
            && self.transmission_map.is_none()
            && self.thickness == 0.
            && self.coat == 0.
    }

    // A metalness proxy colors the reflection with the full pigment. For a
    // tinted dielectric slab some of that return is neutral interface light.
    // Mix in an achromatic component at constant mean intensity, then account
    // for the outbound and return traversals in linear light. Leave clear
    // slabs and variable path lengths to the coverage calculation.
    pub(super) fn solid_tint(&self, linear: Vec3, transmitted: f32) -> Option<Vec3> {
        if self.thickness == 0.
            || self.thickness_map.is_some()
            || self.slab_throughput == 0.
            || transmitted == 0.
        {
            return None;
        }
        let high = linear.max_element();
        let low = linear.min_element();
        if high == low {
            return None;
        }
        let saturation = (high - low) / high;
        let loss = transmitted * saturation * (1. - self.slab_throughput);
        let neutral = Vec3::splat(linear.element_sum() / 3.);
        Some(linear.lerp(neutral, loss) * (1. - loss).powi(2))
    }

    pub(super) fn set_cutout(&mut self, lo: u8, hi: u8) {
        self.has_cutout =
            self.opacity(f32::from(lo) / 255.) == 0 && self.opacity(f32::from(hi) / 255.) == 255;
    }

    pub(super) fn cutout_sheet(&self) -> bool {
        self.mode == AlphaMode::Mask && self.thickness == 0. && !self.emits && self.has_cutout
    }

    // Sample the transmission texture once. The same factor drives both
    // straight-alpha coverage and the optional reflected-light proxy.
    pub fn optics<'a>(
        &self,
        base: Option<Sample>,
        uv: Vec2,
        bridge: Bridge,
        image: &impl Fn(Option<Map>) -> Option<Sample<'a>>,
        adaptive: bool,
        volume_tint: Vec3,
    ) -> (u8, f32) {
        let coverage = self.opacity(base.map_or(1., |i| i.alpha(uv, bridge)));
        let transmitted = self.transmission
            * image(self.transmission_map).map_or(1., |i| i.rgb(uv, None, bridge).x);
        if !adaptive {
            return (
                (coverage as f32 * (1. - 0.88 * transmitted)).round() as u8,
                transmitted,
            );
        }
        if transmitted <= 0. || coverage == 0 {
            return (coverage, 0.);
        }
        // MASK defines holes independently of transmission. On a thin sheet,
        // reserve alpha for that binary coverage and carry the surviving
        // surface's tint through the specular proxy. This keeps the cutout
        // readable but cannot show objects through the reflective regions.
        if self.cutout_sheet() {
            return (coverage, transmitted);
        }
        // A straight-alpha surface cannot refract or filter the background.
        // For colored solids, only the least-transmitted fraction of white
        // light may pass unchanged. Thin sheets keep the bridge policy.
        let throughput = if self.thickness > 0. {
            let tint = volume_tint
                * base.map_or(Vec3::ONE, |i| i.rgb(uv, None, bridge).map(super::linear));
            let d = self.thickness
                * image(self.thickness_map).map_or(1., |i| i.rgb(uv, None, bridge).y);
            if d > 0. {
                let absorption = if self.distance.is_finite() {
                    self.attenuation.powf(d / self.distance)
                } else {
                    Vec3::ONE
                };
                // A thickness map describes varying path lengths. Don't
                // assume parallel interfaces on curved or hollow shells.
                let interfaces = if self.thickness_map.is_none() {
                    self.slab_throughput
                } else {
                    0.88
                };
                interfaces * (tint * absorption).min_element().clamp(0., 1.)
            } else {
                0.88
            }
        } else {
            0.88
        };
        // On backlit, coated cutouts the emissive texture already supplies
        // transmitted radiance. Letting the full background through as well
        // makes the opposite side visible and attenuates the emitted light.
        let coat = if self.backlit_coating && self.emissive_strength > 0. {
            self.coat * image(self.coat_map).map_or(1., |i| i.rgb(uv, None, bridge).x)
        } else {
            0.
        };
        (
            approximate_alpha(coverage, transmitted, throughput, coat),
            transmitted,
        )
    }
    pub fn sheen_color<'a>(
        &self,
        uv: Vec2,
        bridge: Bridge,
        decode: &[f32; 256],
        image: &impl Fn(Option<Map>) -> Option<Sample<'a>>,
    ) -> Vec3 {
        self.sheen * image(self.sheen_map).map_or(Vec3::ONE, |i| i.rgb(uv, Some(decode), bridge))
    }
    pub fn shade<'a>(
        &self,
        base: Vec3,
        sheen: Vec3,
        uv: Vec2,
        bridge: Bridge,
        decode: &[f32; 256],
        image: &impl Fn(Option<Map>) -> Option<Sample<'a>>,
    ) -> Vec3 {
        let color = |map| image(map).map_or(Vec3::ONE, |i| i.rgb(uv, Some(decode), bridge));
        let mut c = base + (sheen - base * sheen.max_element()) * 0.15;
        // A single color map can encode the diffuse transmission tint but
        // cannot move the illumination to the back face.
        let diffuse = self.diffuse * image(self.diffuse_map).map_or(1., |i| i.alpha(uv, bridge));
        c *= Vec3::ONE.lerp(self.diffuse_tint * color(self.diffuse_color), diffuse);
        if self.distance.is_finite() && self.thickness > 0. {
            let thickness = self.thickness
                * image(self.thickness_map).map_or(1., |i| i.rgb(uv, None, bridge).y);
            c *= self.attenuation.powf(thickness / self.distance);
        }
        c
    }
    // Roblox has no independent dielectric F0 map. Match the GGX peak
    // (proportional to F0 / roughness^4) using a broader lobe. Preserve
    // the metallic fraction and leave the base color and opacity alone.
    pub fn specular_width<'a>(
        &self,
        rough: f32,
        metal: f32,
        uv: Vec2,
        bridge: Bridge,
        image: &impl Fn(Option<Map>) -> Option<Sample<'a>>,
        decode: &[f32; 256],
    ) -> f32 {
        if metal >= 1.
            || (self.specular == Vec3::ONE
                && self.specular_map.is_none()
                && self.specular_color.is_none())
        {
            return rough;
        }
        let color = self.specular
            * image(self.specular_color).map_or(Vec3::ONE, |i| i.rgb(uv, Some(decode), bridge));
        let weight = image(self.specular_map).map_or(1., |i| i.alpha(uv, bridge));
        let gain = weight * color.dot(Vec3::new(0.2126, 0.7152, 0.0722));
        if gain >= 1. {
            return rough;
        }
        let width = if gain <= 0. {
            1.
        } else {
            (rough.max(0.045) / gain.sqrt().sqrt()).min(1.)
        };
        rough + (width - rough) * (1. - metal)
    }

    pub fn roughness<'a>(
        &self,
        rough: f32,
        substrate_f0: Option<f32>,
        sheen: Vec3,
        uv: Vec2,
        bridge: Bridge,
        image: &impl Fn(Option<Map>) -> Option<Sample<'a>>,
    ) -> (f32, f32, f32) {
        let coat = self.coat * image(self.coat_map).map_or(1., |i| i.rgb(uv, None, bridge).x);
        let target =
            self.coat_rough * image(self.coat_rough_map).map_or(1., |i| i.rgb(uv, None, bridge).y);
        let mut r = match substrate_f0 {
            Some(f0) if coat > 0. => coated_roughness(rough, target, coat, f0),
            _ => rough + coat * (target - rough),
        };
        if sheen != Vec3::ZERO {
            let target =
                self.sheen_rough * image(self.sheen_rough_map).map_or(1., |i| i.alpha(uv, bridge));
            r += 0.15 * sheen.max_element() * (target - r);
        }
        (r, coat, target)
    }
}

// Normal incidence in air. Sum the transmitted paths through two interfaces,
// including repeated internal reflections. glTF uses IOR zero for F0 = 1.
fn slab_throughput(ior: f32) -> f32 {
    let f0 = ((ior - 1.) / (ior + 1.)).powi(2);
    (1. - f0) / (1. + f0)
}

fn approximate_alpha(coverage: u8, transmitted: f32, throughput: f32, coat: f32) -> u8 {
    let throughput = throughput.min(1. - 0.96 * coat.clamp(0., 1.));
    (coverage as f32 * (1. - throughput * transmitted)).round() as u8
}

#[test]
fn adaptive_thin_mask_keeps_holes_distinct_from_transmission() {
    let mut layers = super::optics_tests::material(serde_json::json!({
        "alphaMode":"MASK",
        "extensions":{"KHR_materials_transmission":{"transmissionFactor":1.0}}
    }))
    .unwrap()
    .layers;
    let sample = |layers: &Layers, adaptive| {
        layers.optics(None, Vec2::ZERO, None, &|_| None, adaptive, Vec3::ONE)
    };
    assert_eq!(sample(&layers, true), (31, 1.));
    layers.set_cutout(128, 255);
    assert_eq!(sample(&layers, true), (31, 1.));
    layers.set_cutout(0, 255);
    assert!(layers.is_dielectric_sheet_or_solid());
    assert_eq!(sample(&layers, true), (255, 1.));
    assert_eq!(sample(&layers, false), (31, 1.));
    layers.opacity = 0.4;
    assert_eq!(sample(&layers, true), (0, 0.));
    layers.opacity = 1.;
    layers.mode = AlphaMode::Blend;
    assert_eq!(sample(&layers, true), (31, 1.));
    layers.mode = AlphaMode::Mask;
    layers.thickness = 1.;
    assert_eq!(sample(&layers, true), (20, 1.));
    layers.thickness = 0.;
    layers.emits = true;
    assert!(!layers.is_dielectric_sheet_or_solid());
    assert_eq!(sample(&layers, true), (31, 1.));
    layers.backlit_coating = true;
    assert!(!layers.is_dielectric_sheet_or_solid());
    assert_eq!(sample(&layers, true), (31, 1.));
}

#[test]
fn solid_reflection_uses_linear_pigment_and_neutral_interface_light() {
    let mut layers = super::optics_tests::material(serde_json::json!({
        "extensions":{
            "KHR_materials_volume":{"thicknessFactor":1.0},
            "KHR_materials_transmission":{"transmissionFactor":1.0}
        }
    }))
    .unwrap()
    .layers;
    let pigment = Vec3::new(1., 0.25, 0.);
    assert_eq!(layers.solid_tint(Vec3::ONE, 1.), None);
    assert_eq!(layers.solid_tint(pigment, 0.), None);
    let corrected = layers.solid_tint(pigment, 1.).unwrap();
    assert!(layers.uniform_volume());
    assert_eq!(layers.volume_response(pigment, 0.3, 0.), (pigment, 0.));
    for c in [Vec3::ZERO, Vec3::ONE, pigment, Vec3::splat(0.5)] {
        let (smooth, specular) = layers.volume_response(c, 0., 0.75);
        let (rough, weight) = layers.volume_response(c, 1., 0.75);
        assert!(smooth.cmple(Vec3::ONE).all() && rough.cmpge(Vec3::ZERO).all());
        assert!(rough.cmple(smooth).all());
        assert_eq!(weight, specular);
        assert!((0.0..0.75).contains(&weight));
        if c != Vec3::ZERO {
            for r in [0.5, 1.] {
                assert!(layers.volume_response(c, r, 1.).0.max_element() > 0.);
            }
        }
    }
    assert!(corrected.x < pigment.x && corrected.z > 0.);
    assert!(
        (corrected.element_sum() - pigment.element_sum() * layers.slab_throughput.powi(2)).abs()
            < 1e-6
    );
    layers.thickness = 0.;
    assert!(!layers.uniform_volume());
    assert_eq!(layers.solid_tint(pigment, 1.), None);
}

#[test]
fn tinted_glass_retains_coverage_and_cutouts() {
    assert_eq!(approximate_alpha(255, 1., 0.88, 0.), 31);
    assert_eq!(approximate_alpha(255, 1., 0.88 * 0.2, 0.), 210);
    assert_eq!(approximate_alpha(255, 1., slab_throughput(1.), 0.), 0);
    assert_eq!(approximate_alpha(255, 1., slab_throughput(1.5), 0.), 20);
    assert_eq!(approximate_alpha(255, 1., slab_throughput(0.), 0.), 255);
    assert!(slab_throughput(1.4) > slab_throughput(1.52));
    assert_eq!(approximate_alpha(255, 1., 1., 1.), 245);
    assert_eq!(approximate_alpha(0, 1., 1., 1.), 0);
    assert_eq!(approximate_alpha(123, 0., 0.5, 1.), 123);
    assert_eq!(approximate_alpha(255, 1., 0., 0.), 255);
}

// A full coating still reflects only about 4% at normal incidence. The
// underlying reflection traverses it twice. Approximate both lobes with
// one RMS microfacet width (width = perceptual roughness squared).
fn coated_roughness(rough: f32, target: f32, coat: f32, substrate_f0: f32) -> f32 {
    let outer = 0.04 * coat;
    let inner = substrate_f0 * (1. - outer).powi(2);
    let share = outer / (outer + inner).max(f32::EPSILON);
    ((1. - share) * rough.powi(4) + share * target.powi(4))
        .sqrt()
        .sqrt()
}

#[test]
fn smooth_coat_keeps_the_rough_substrate_lobe() {
    let metal = coated_roughness(0.5, 0., 1., 0.6);
    let dielectric = coated_roughness(0.5, 0., 1., 0.04);
    assert!(0. < dielectric && dielectric < metal && metal < 0.5);
    assert_eq!(coated_roughness(0.5, 0.5, 1., 0.6), 0.5);
    assert_eq!(coated_roughness(0.5, 1., 0., 0.6), 0.5);
}
