//! A single metallic BRDF cannot reproduce both a colored conductor and
//! the white dielectric highlight on top of it. Redistribute part of the
//! metallic lobe instead of whitening the base map. This is a material-space
//! approximation, independent of the camera or any reference image.
use super::{Map, Vec2, Vec3};

pub(super) fn undersampled(map: Option<Map>, span: Vec2, size: [usize; 2]) -> bool {
    let Some(transform) = map.and_then(|m| m.transform) else {
        return false;
    };
    let m = transform.matrix2;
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
    // Neutral conductors already reflect white. The 4% dielectric F0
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
