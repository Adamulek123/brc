use super::*;

pub(super) fn material(data: Value) -> Result<Material> {
    super::tinted_material(data, glam::Vec4::ONE)
}

#[test]
fn repeated_normal_sampling_is_independent_of_translation() {
    let mut normal = material(json!({"normalTexture":{"index":0}}))
        .unwrap()
        .normal
        .unwrap();
    let span = Vec2::new(20., 1.);
    assert!(!coat::undersampled(None, span, [32, 32]));
    assert!(coat::undersampled(Some(normal), span, [32, 32]));
    assert!(!coat::undersampled(Some(normal), span, [44, 32]));
    normal.transform([1., 0.], 0., [1.; 2]).unwrap();
    assert!(coat::undersampled(Some(normal), span, [32, 32]));
}

#[test]
fn shelf_filter_respects_shared_data_channels_and_nearest_minification() {
    let pane = |mut data: Value| {
        data["alphaMode"] = json!("MASK");
        data["pbrMetallicRoughness"] = json!({"baseColorTexture":{"index":0}});
        let mut m = material(data).unwrap();
        m.min = Vec2::ZERO;
        m.max = Vec2::ONE;
        m
    };
    let mut m = pane(json!({}));
    let images = [Some(Pixels {
        width: 2,
        height: 1,
        data: vec![255, 0, 0, 0, 0, 255],
        alpha: vec![0, 255],
    })];
    let mut panel = super::super::panels::Plan::test_shelves();
    panel.layout(124, 76);
    assert!(m.panel_images(&panel, &images, 124, 76).is_some());
    for shared in [
        json!({"normalTexture":{"index":0}}),
        json!({"emissiveTexture":{"index":0}}),
    ] {
        assert!(
            pane(shared)
                .panel_images(&panel, &images, 124, 76)
                .is_none()
        );
    }
    m.color.as_mut().unwrap().point_minification = true;
    assert!(m.panel_images(&panel, &images, 124, 76).is_none());
}

#[test]
fn adaptive_mask_preserves_real_holes_and_the_reflecting_surface() {
    let mut pane = material(json!({
        "alphaMode":"MASK",
        "pbrMetallicRoughness":{"metallicFactor":0,"baseColorTexture":{"index":0}},
        "extensions":{"KHR_materials_transmission":{"transmissionFactor":1}}
    }))
    .unwrap();
    let paint = |m: &Material, options| {
        let pixels = Pixels {
            width: 2,
            height: 1,
            data: vec![255; 6],
            alpha: vec![0, 255],
        };
        m.paint(&[Some(pixels)], [16, 16], &[], options, false, (None, None))
    };
    pane.layers.set_cutout(0, 255);
    let tile = paint(&pane, ADAPTIVE);
    assert_eq!(tile[4][3], 0);
    assert_eq!((tile[11][3], tile[11][7]), (255, 255));
    let regular = paint(
        &pane,
        PaintOptions {
            adaptive: false,
            ..ADAPTIVE
        },
    );
    assert_eq!((regular[4][3], regular[11][3]), (0, 31));
}

#[test]
fn hollow_proxy_requires_a_varying_thickness_channel() {
    let m = material(json!({
        "pbrMetallicRoughness":{"metallicFactor":0,"roughnessFactor":0},
        "extensions":{
            "KHR_materials_transmission":{"transmissionFactor":1},
            "KHR_materials_volume":{"thicknessFactor":0.2,"thicknessTexture":{"index":0}}
        }
    }))
    .unwrap();
    for (a, b) in [(0, 0), (255, 255), (128, 128), (32, 64)] {
        let pixels = Pixels {
            width: 2,
            height: 1,
            data: vec![0, a, 255, 255, b, 0],
            alpha: vec![],
        };
        assert_eq!(m.layers.clear_wall(&[Some(pixels)]), a != b);
    }
}

#[test]
fn uniform_tinted_wall_splits_one_traversal_across_two_interfaces() {
    let data = json!({
        "extensions":{
            "KHR_materials_transmission":{"transmissionFactor":1},
            "KHR_materials_volume":{
                "thicknessFactor":0.25, "attenuationDistance":0.5,
                "attenuationColor":[0.36,0.64,1.]
            }
        }
    });
    let layers = material(data.clone()).unwrap().layers;
    let (alpha, metal) = layers.tinted_wall(Vec3::ONE).unwrap();
    let pair = (1. - f32::from(alpha) / 255.).powi(2);
    let mean = layers.slab_throughput.powi(2) * (0.36 + 0.64 + 1.) / 3.;
    assert!((pair - mean.sqrt()).abs() < 1. / 255.);
    let reflected = f32::from(alpha) / 255. * (0.04 + 0.96 * f32::from(metal) / 255.);
    assert!((reflected - 0.04).abs() < 0.001);
    assert_eq!(layers.tinted_wall(Vec3::splat(0.5)), None);
    let mut rotated = data.clone();
    rotated["extensions"]["KHR_materials_volume"]["attenuationColor"] = json!([0.64, 1., 0.36]);
    assert_eq!(
        material(rotated).unwrap().layers.tinted_wall(Vec3::ONE),
        Some((alpha, metal))
    );
    for (ext, field, value) in [
        ("volume", "thicknessTexture", json!({"index":0})),
        ("volume", "attenuationColor", json!([1., 1., 1.])),
        ("volume", "thicknessFactor", json!(0.)),
        ("transmission", "transmissionFactor", json!(0.8)),
        ("transmission", "transmissionTexture", json!({"index":0})),
        ("clearcoat", "clearcoatFactor", json!(0.1)),
    ] {
        let mut d = data.clone();
        d["extensions"][format!("KHR_materials_{ext}")][field] = value;
        assert_eq!(material(d).unwrap().layers.tinted_wall(Vec3::ONE), None);
    }
}

#[test]
fn mapped_volume_requires_both_color_and_roughness_variation() {
    let m = material(json!({
        "pbrMetallicRoughness":{"metallicFactor":0,"baseColorTexture":{"index":0},"metallicRoughnessTexture":{"index":0}},
        "extensions":{
            "KHR_materials_transmission":{"transmissionFactor":1},
            "KHR_materials_volume":{"thicknessFactor":0.5}
        }
    })).unwrap();
    let pixels = |data: Vec<u8>| {
        [Some(Pixels {
            width: 2,
            height: 1,
            data,
            alpha: vec![],
        })]
    };
    let constant = pixels(vec![255; 6]);
    assert!(!m.textured_volume(&constant));
    assert!(!m.textured_volume(&pixels(vec![255, 255, 255, 50, 255, 255])));
    assert!(m.textured_volume(&pixels(vec![255, 255, 255, 255, 50, 255])));
    let separate = material(json!({
        "pbrMetallicRoughness":{"metallicFactor":0,"baseColorTexture":{"index":0},"metallicRoughnessTexture":{"index":1}},
        "extensions":{
            "KHR_materials_transmission":{"transmissionFactor":1},
            "KHR_materials_volume":{"thicknessFactor":0.5}
        }
    })).unwrap();
    let [base] = pixels(vec![255; 6]);
    let [roughness] = pixels(vec![255, 255, 255, 255, 50, 255]);
    assert!(!separate.textured_volume(&[base, roughness]));
    let plain = material(json!({
        "pbrMetallicRoughness":{"metallicFactor":0},
        "extensions":{
            "KHR_materials_transmission":{"transmissionFactor":1},
            "KHR_materials_volume":{"thicknessFactor":0.5}
        }
    }))
    .unwrap();
    assert_eq!(
        m.paint(&constant, [16, 16], &[], ADAPTIVE, false, (None, None)),
        plain.paint(&[], [16, 16], &[], ADAPTIVE, false, (None, None))
    );
}

#[test]
fn double_sided_glass_preserves_reflected_energy() {
    let pane = material(json!({
        "doubleSided":true,
        "pbrMetallicRoughness":{"metallicFactor":0, "roughnessFactor":0},
        "extensions":{"KHR_materials_transmission":{"transmissionFactor":1}}
    }))
    .unwrap();
    let pixel = pane.paint(&[], [16, 16], &[], ADAPTIVE, true, (None, None))[0];
    assert!(pixel[0] > 231 && pixel[3] < 25);
    let linear = ((f32::from(pixel[0]) / 255. + 0.055) / 1.055).powf(2.4);
    let response = linear * f32::from(pixel[3]) / 255.;
    assert!((response - (1. - pane.layers.slab_throughput)).abs() < 0.002);
}

#[test]
fn clear_sheet_conserves_reflected_energy() {
    let pane = material(json!({
        "pbrMetallicRoughness":{"metallicFactor":0, "roughnessFactor":0},
        "extensions":{"KHR_materials_transmission":{"transmissionFactor":1}}
    }))
    .unwrap();
    let pixel = pane.paint(&[], [16, 16], &[], ADAPTIVE, true, (None, None))[0];
    // IOR 1.5 gives 1/13 slab reflectance. The correction takes alpha from 31 to 25.
    assert_eq!(pixel[..4], [231, 231, 231, 25]);
    let linear = ((f32::from(pixel[0]) / 255. + 0.055) / 1.055).powf(2.4);
    let response = linear * f32::from(pixel[3]) / 255.;
    assert!((response - (1. - pane.layers.slab_throughput)).abs() < 0.002);
    let legacy = PaintOptions {
        adaptive: false,
        ..ADAPTIVE
    };
    assert_eq!(
        pane.paint(&[], [16, 16], &[], legacy, true, (None, None))[0][..4],
        [255, 255, 255, 31]
    );
}

#[test]
fn independent_glow_uses_the_best_scalar_mask() {
    let tint = Vec3::new(1., 0.3, 0.2);
    let glow = Vec3::new(0.1, 0.6, 0.25);
    let (c, mask) = emissive_tint(tint, glow);
    assert_eq!(c, Vec3::new(1., 0.6, 0.25));
    assert!((glow - mask * c).dot(c).abs() < 1e-6);
    assert_eq!(emissive_tint(Vec3::ZERO, glow), (glow, 1.));
    assert_eq!(emissive_tint(tint, Vec3::ZERO), (tint, 0.));
    assert_eq!(emissive_tint(Vec3::ZERO, Vec3::ZERO), (Vec3::ZERO, 0.));
    let m = material(json!({"emissiveFactor":[0.5,0.,0.]})).unwrap();
    let paint = |backlit_atlas| {
        m.paint(
            &[],
            [16, 16],
            &[],
            PaintOptions {
                backlit_atlas,
                ..ADAPTIVE
            },
            true,
            (None, None),
        )
    };
    assert_eq!(paint(true)[0][9], 43);
    assert_eq!(paint(false)[0][9], 128);
}

#[test]
fn contrasting_glow_fits_the_encoded_tint_only_on_opaque_adaptive_candidates() {
    let mut m = material(json!({
        "pbrMetallicRoughness":{"metallicFactor":0.0, "baseColorFactor":[0.15,0.08,0.04,1.]},
        "emissiveFactor":[0.02,0.7,0.25]
    }))
    .unwrap();
    let paint = |m: &Material, options, filter| {
        m.paint(&[], [16, 16], &[], options, filter, (None, None))[0]
    };
    let original = paint(&m, ADAPTIVE, false);
    let candidate = paint(&m, ADAPTIVE, true);
    assert_eq!(original[9], byte(0.7));
    assert_eq!(candidate[3..9], original[3..9]);
    let decoded =
        |p: [u8; 10]| Vec3::from_array(std::array::from_fn(|i| decode_table()[p[i] as usize]));
    let emitted = |p: [u8; 10]| decoded(p) * (f32::from(p[9]) / 255.);
    assert_eq!(
        candidate[9],
        byte(emission_mask(decoded(candidate), m.emission))
    );
    assert!(emitted(candidate).distance(m.emission) < emitted(original).distance(m.emission));
    for opts in [
        PaintOptions {
            adaptive: false,
            ..ADAPTIVE
        },
        PaintOptions {
            blender_atlas: true,
            ..ADAPTIVE
        },
        PaintOptions {
            backlit_atlas: true,
            ..ADAPTIVE
        },
    ] {
        assert_eq!(paint(&m, opts, true), paint(&m, opts, false));
    }
    for mode in ["BLEND", "MASK"] {
        let alpha = material(json!({
            "alphaMode":mode, "pbrMetallicRoughness":{"metallicFactor":0.0,
            "baseColorFactor":[0.15,0.08,0.04,0.6]}, "emissiveFactor":[0.02,0.7,0.25]
        }))
        .unwrap();
        assert_eq!(
            paint(&alpha, ADAPTIVE, true),
            paint(&alpha, ADAPTIVE, false)
        );
    }
    for glow in [Vec3::ZERO, m.base * 3., Vec3::Y * 0.1] {
        m.emission = glow;
        assert_eq!(paint(&m, ADAPTIVE, true), paint(&m, ADAPTIVE, false));
    }
}

#[test]
fn adaptive_glass_preserves_alpha_and_reduces_the_diffuse_share() {
    let m = material(json!({
        "pbrMetallicRoughness":{"metallicFactor":0.25},
        "extensions":{"KHR_materials_transmission":{
            "transmissionFactor":0.75,"transmissionTexture":{"index":0}
        }}
    }))
    .unwrap();
    let paint = |options, red| {
        let pixels = Pixels {
            width: 1,
            height: 1,
            data: vec![red, 0, 0],
            alpha: vec![],
        };
        m.paint(&[Some(pixels)], [16, 16], &[], options, false, (None, None))[0]
    };
    let mut expected = paint(
        PaintOptions {
            adaptive: false,
            ..ADAPTIVE
        },
        255,
    );
    assert_eq!((expected[3], expected[7]), (87, 64));
    assert_eq!(
        paint(
            PaintOptions {
                blender_atlas: true,
                ..ADAPTIVE
            },
            255
        ),
        expected
    );
    assert_eq!(
        paint(
            PaintOptions {
                backlit_atlas: true,
                ..ADAPTIVE
            },
            255
        ),
        expected
    );
    expected[7] = 207; // round(255 * (0.25 + 0.75 * 0.75))
    assert_eq!(paint(ADAPTIVE, 255), expected);
    let opaque = paint(ADAPTIVE, 0);
    assert_eq!((opaque[3], opaque[7]), (255, 64));
    assert_eq!(paint(ADAPTIVE, 128)[7], 136);
    for mode in ["BLEND", "MASK"] {
        let pane = material(json!({
            "alphaMode":mode, "pbrMetallicRoughness":{"metallicFactor":0},
            "extensions":{"KHR_materials_transmission":{"transmissionFactor":1}}
        }))
        .unwrap();
        assert!(!pane.glass_reflection(ADAPTIVE));
    }
}

#[test]
fn coated_panel_keeps_the_opaque_tint_and_respects_coat_coverage() {
    let panel = material(json!({
        "alphaMode": "MASK",
        "pbrMetallicRoughness":{"metallicFactor":0.0, "roughnessFactor":0.8},
        "emissiveFactor":[0.25,0.25,0.25],
        "emissiveTexture":{"index":0},
        "extensions":{
            "KHR_materials_transmission":{"transmissionFactor":1.0},
            "KHR_materials_clearcoat":{"clearcoatFactor":1.0, "clearcoatTexture":{"index":0}}
        }
    }))
    .unwrap();
    let opts = PaintOptions {
        backlit_atlas: true,
        ..ADAPTIVE
    };
    assert!(panel.coated_panel(opts));
    assert!(!panel.coated_panel(ADAPTIVE));
    let paint = |options, b| {
        let px = Pixels {
            width: 1,
            height: 1,
            data: vec![b; 3],
            alpha: vec![],
        };
        panel.paint(&[Some(px)], [16, 16], &[], options, true, (None, None))[0]
    };
    let dark = paint(opts, 0);
    assert_eq!((dark[7], dark[8], dark[9]), (0, 204, 0));
    let full = paint(opts, 255);
    assert_eq!(full[3], 245);
    assert_eq!(full[..3], [246; 3]);
    assert_eq!(full[7], 71);
    assert!(full[8] < dark[8]);
    assert_eq!(full[9], 104);
    assert_eq!(paint(ADAPTIVE, 255)[7], 0);
}

#[test]
fn solid_ior_changes_only_adaptive_transmission() {
    let pane = |ior, thickness| {
        material(json!({"extensions":{
            "KHR_materials_ior":{"ior":ior},
            "KHR_materials_volume":{"thicknessFactor":thickness},
            "KHR_materials_transmission":{"transmissionFactor":1}
        }}))
    };
    let alpha = |m: Material, adaptive| {
        m.layers
            .optics(None, Vec2::ZERO, None, &|_| None, adaptive, Vec3::ONE)
            .0
    };
    assert_eq!(alpha(pane(1.5, 1.).unwrap(), true), 20);
    assert_eq!(alpha(pane(1., 1.).unwrap(), true), 0);
    assert_eq!(alpha(pane(1.5, 0.).unwrap(), true), 31);
    assert_eq!(alpha(pane(1., 1.).unwrap(), false), 31);
    assert!(pane(0.9, 1.).is_err());
    let varying = material(json!({"extensions":{
        "KHR_materials_volume":{"thicknessFactor":1,"thicknessTexture":{"index":0}},
        "KHR_materials_transmission":{"transmissionFactor":1}
    }}))
    .unwrap();
    assert_eq!(alpha(varying, true), 31);
    let absorbing = material(json!({"extensions":{
        "KHR_materials_volume":{"thicknessFactor":1,"thicknessTexture":{"index":0},
            "attenuationDistance":1,"attenuationColor":[0.5,1,1]},
        "KHR_materials_transmission":{"transmissionFactor":1}
    }}))
    .unwrap();
    for (green, expected) in [(0, 31), (255, 143)] {
        let images = [Some(Pixels {
            width: 1,
            height: 1,
            data: vec![120, green, 80],
            alpha: vec![],
        })];
        let image = |map: Option<Map>| map.map(|m| Sample::new(m, &images, &[]));
        let (alpha, _) = absorbing
            .layers
            .optics(None, Vec2::ZERO, None, &image, true, Vec3::ONE);
        assert_eq!(alpha, expected);
    }
}

#[test]
fn backlit_layout_shares_small_cells_without_overlaps() {
    let ao = json!({"occlusionTexture":{"index":0}});
    let ornament = json!({"normalTexture":{"index":0}});
    for size in [128, 256, 512] {
        for n in 1..=14 {
            let materials: Vec<_> = (0..16)
                .map(|i| material(if i < n { ao.clone() } else { ornament.clone() }).unwrap())
                .collect();
            let Some(rects) = layout::featured(&materials, 15, size) else {
                assert!(8 * n > size / 2);
                continue;
            };
            for (i, &(x, y, w, h)) in rects.iter().enumerate() {
                assert!(x + w <= size && y + h <= size && w >= 8 && h >= 8);
                assert!(
                    rects[..i]
                        .iter()
                        .all(|&(a, b, u, v)| x + w <= a || a + u <= x || y + h <= b || b + v <= y)
                );
            }
            assert!(rects[0].3 < rects[n].3);
        }
    }
}
