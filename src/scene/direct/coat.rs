//! A single metallic BRDF cannot reproduce both a colored conductor and
//! the white dielectric highlight on top of it. Redistribute part of the
//! metallic lobe instead of whitening the base map. This is a material-space
//! approximation, independent of the camera or any reference image.
use super::{Map, Vec2, Vec3};

/// Approximate a backlit coated pane with one tint shared by the reflected
/// and emitted light. The coefficients are an empirical fit for filtered
/// panels. Keep the two lobes separate until after applying interface loss.
pub(super) fn backlit(
    pigment: Vec3,
    encoded_peak: f32,
    mask: u8,
    metal: f32,
    throughput: f32,
) -> (Vec3, f32, f32) {
    let loss = 1. - throughput;
    let emission = mask as f32 / 255. * throughput;
    let glow = (6. * emission).min(1.);
    let attenuation = (loss * (1. + 0.25 * (1. - encoded_peak))).min(1.);
    let neutral = Vec3::splat(pigment.element_sum() / 3.);
    // Account for entry and exit on luminous glass. Retain the reflected
    // return on opaque separators without giving them any emission.
    let tint = pigment.lerp(neutral, (1.2 * loss * glow).min(1.))
        * (1. - attenuation * glow).powf(2.25)
        * (1. + 1.5 * loss * (1. - glow));
    // Bright transmitted regions should not also carry a strong reflection.
    let specular = metal + (1. - metal) * glow * (0.75 - emission);
    let gain = 1. + glow * (2. * attenuation + 1.5 * loss * (emission - 0.5));
    (
        tint.min(Vec3::ONE),
        specular.max(0.),
        (emission * gain).min(1.),
    )
}

#[test]
fn luminous_glass_separates_emission_from_specular_return() {
    let tint = Vec3::new(0.7, 0.2, 0.05);
    let pane = |mask| backlit(tint, 0.85, mask, 0.3, 12. / 13.);
    let (_, dark, off) = pane(0);
    assert_eq!((dark, off), (0.3, 0.));
    let (a, mid, partial) = pane(110);
    let (b, bright, full) = pane(255);
    assert!(a.x > a.y && a.y > a.z && b.x < tint.x);
    assert!(bright < dark && dark < mid);
    assert!(0. < partial && partial < full && full <= 1.);
}

pub(super) fn undersampled(map: Option<Map>, span: Vec2, size: [usize; 2]) -> bool {
    let Some(map) = map else {
        return false;
    };
    let m = map.transform.unwrap_or(glam::Affine2::IDENTITY).matrix2;
    (m.x_axis.length() * span.x * 2. > (size[0] - 4) as f32)
        || (m.y_axis.length() * span.y * 2. > (size[1] - 4) as f32)
}

pub(super) fn flatten(
    base: Vec3,
    metal: f32,
    coat: f32,
    outer: f32,
    normal: Vec3,
    unresolved: bool,
) -> (f32, Vec3) {
    // Neutral conductors need no chroma correction. The 4% dielectric F0
    // regularizes the relative chroma of near-black materials. Let a
    // full smooth coat take at most half the metal weight.
    let peak = base.max_element();
    let chroma = (peak - base.min_element()) / (peak + 0.04);
    let share = metal * coat * (1. - outer) * chroma;
    let n = if unresolved && share > 0. {
        // Below two samples per repeat, avoid imprinting aliases in
        // the coat's otherwise smooth specular lobe.
        normal.lerp(Vec3::new(0.5, 0.5, 1.), share)
    } else {
        normal
    };
    (metal / (1. + share), n)
}

/// Cap the metal weight after pigment transfer for unresolved coated flakes.
/// A dark neutral conductor can reflect less than the clearcoat even with
/// zero chroma. Compare their normal-incidence returns, bounding the ratio
/// at one so a full smooth coat takes at most half the substrate weight.
pub(super) fn neutral_weight(base: Vec3, metal: f32, coat: f32, outer: f32, weight: f32) -> f32 {
    let f0 = 0.04;
    let share = metal * coat * (1. - outer) * f0 / base.max_element().max(f0);
    weight.min(metal / (1. + share))
}

#[test]
fn neutral_coat_return_is_bounded_and_fades_on_bright_metals() {
    let dark = Vec3::splat(0.03);
    assert_eq!(neutral_weight(Vec3::ZERO, 1., 1., 0., 1.), 0.5);
    assert_eq!(neutral_weight(dark, 1., 0.25, 0., 1.), 0.8);
    assert_eq!(neutral_weight(Vec3::ONE, 1., 1., 0., 1.), 1. / 1.04);
    assert_eq!(neutral_weight(dark, 0.5, 1., 0., 0.5), 0.5 / 1.5);
}

#[test]
fn neutral_cap_preserves_stronger_pigment_corrections_and_inactive_coats() {
    let red = Vec3::new(0.7, 0., 0.);
    assert_eq!(neutral_weight(red, 1., 1., 0., 0.55), 0.55);
    let dark = Vec3::splat(0.03);
    assert_eq!(neutral_weight(dark, 1., 0., 0., 1.), 1.);
    assert_eq!(neutral_weight(dark, 1., 1., 1., 1.), 1.);
    assert_eq!(neutral_weight(dark, 0., 1., 0., 0.), 0.);
}

#[test]
fn colored_metal_and_smooth_coat_share_a_lobe() {
    let n = Vec3::new(0.8, 0.5, 0.9);
    for grey in [0., 0.5, 1.] {
        assert_eq!(flatten(Vec3::splat(grey), 1., 1., 0., n, true), (1., n));
    }
    let base = Vec3::new(0.7, 0., 0.);
    assert_eq!(flatten(base, 0., 1., 0., n, true), (0., n));
    assert_eq!(flatten(base, 1., 0., 0., n, true), (1., n));
    assert_eq!(flatten(base, 1., 1., 1., n, true), (1., n));
    let (a, fine) = flatten(base, 1., 1., 0., n, false);
    let (b, coarse) = flatten(base, 1., 1., 0., n, true);
    assert_eq!(a, b);
    assert!((0.5..1.).contains(&b));
    assert_eq!(fine, n);
    assert!(coarse.x < fine.x && coarse.z > fine.z);
}
