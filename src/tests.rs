use super::*;

fn dot_at(i: usize) -> Image {
    let mut img = Image::new(4, 4);
    img.data[i] = [255; 3];
    img
}
#[test]
fn no_background_dilution() {
    let (m, _) = pixels::compare(&dot_at(0), &Image::new(4, 4), None).unwrap();
    assert_eq!(m.iou, 0.);
    assert_eq!(m.color, 1.);
    assert!(pixels::compare(&Image::new(4, 4), &dot_at(0), None).is_err());
}
#[test]
fn catches_frozen_motion() {
    let prev = (dot_at(0), dot_at(0));
    let (m, _) = pixels::compare(&dot_at(1), &dot_at(0), Some(&prev)).unwrap();
    assert_eq!(m.motion, 1.);
    let (m, _) = pixels::compare(&dot_at(1), &dot_at(1), Some(&prev)).unwrap();
    assert_eq!((m.iou, m.color, m.motion), (1., 0., 0.));
}
#[test]
fn bad_frames_cannot_hide_behind_averages() {
    let mut m = LIMIT;
    let bad = Metrics {
        iou: 0.89,
        color: 0.,
        motion: 0.,
    };
    m.worst(bad);
    m.worst(Metrics {
        iou: 1.,
        ..Default::default()
    });
    assert!(!m.passes(LIMIT));
    assert!(regressed(bad, LIMIT));
    assert!(!regressed(LIMIT, LIMIT));
}
#[test]
fn partitions_are_disjoint_and_complete() {
    let cases = || serde_json::from_str::<Vec<Case>>(include_str!("../cases.json")).unwrap();
    let mut seen = std::collections::BTreeSet::new();
    for i in 1..=3 {
        let args = Args::parse_from(["brc", "--all", "--shard", &format!("{i}/3")]);
        for c in select(&args, cases()).unwrap() {
            assert!(seen.insert(c.id));
        }
    }
    assert_eq!(seen.len(), cases().len());
    assert!(select(&Args::parse_from(["brc", "--shard", "0/2"]), cases()).is_err());
    assert!(select(&Args::parse_from(["brc", "--only", "typo"]), cases()).is_err());
}
#[test]
fn reject_invalid_indices_and_viewports() {
    let src=serde_json::from_str(r#"{"fov":36,"distance":8,"lights":[],"meshes":[{"vertices":[[0,0,0]],"triangles":[[0,1,2,0]],"colors":[[1,1,1]]}]}"#).unwrap();
    assert!(compiler::compile(src, None).is_err());
    assert!(Image::new(2, 3).resolve(2, 4).is_err());
    assert!(Image::new(2, 2).resolve(3, 4).is_err());
}
#[test]
fn real_fixture_roundtrip() {
    let src = serde_json::from_str(include_str!("../fixtures/shape/1.json")).unwrap();
    let packet = compiler::compile(src, None).unwrap();
    let actual = preview::render(&packet, 256, 4).unwrap();
    let expected = Image::read(Path::new("fixtures/shape/1.png")).unwrap();
    assert!(
        pixels::compare(&expected, &actual, None)
            .unwrap()
            .0
            .passes(LIMIT)
    );
}

#[test]
fn albedo_interpolates_across_texels_and_keeps_uv_seams() {
    let img = Image {
        w: 2,
        h: 2,
        data: vec![[0, 0, 0], [200, 0, 0], [0, 200, 0], [200, 200, 0]],
    };
    assert_eq!(img.sample(0.5, 0.5), [100, 100, 0]);
    let source = r#"{"meshes":[{"colors":[[1,1,1]],"vertices":[[-1,0,0],[0,0,1],[1,0,0],[0,0,-1]],
        "triangles":[[0,1,2,0],[0,2,3,0]],"uv":[[[0,0],[0,1],[1,0]],[[1,1],[0,1],[0,0]]]}],
        "lights":[],"distance":8,"fov":36}"#;
    let packet = compiler::compile(serde_json::from_str(source).unwrap(), Some(&img)).unwrap();
    assert_eq!(packet.faces[0].uv.unwrap()[0], [0., 1.]);
    assert_eq!(packet.faces[1].uv.unwrap()[0], [1., 0.]);
    assert!(compiler::compile(serde_json::from_str(source).unwrap(), None).is_err());
}

#[test]
fn calibration_preserves_a_constant_field_and_centers_the_crop() {
    let mut image = Image::new(768, 512);
    for row in image.data.chunks_exact_mut(768) {
        row[128..640].fill([201, 83, 147]);
    }
    for samples in [4, 32, 48] {
        let out = image.resolve(256, samples).unwrap();
        for row in out.data.chunks_exact(256) {
            assert!(row[2..254].iter().all(|p| *p == [201, 83, 147]));
        }
    }
}

#[test]
fn corpus_covers_each_pinned_frame_and_all_library_clips() {
    let cases: Vec<Case> = serde_json::from_str(include_str!("../cases.json")).unwrap();
    let mut ids = std::collections::BTreeSet::new();
    for case in &cases {
        assert!(ids.insert(&case.id));
        assert!(case.frames.windows(2).all(|p| p[0] < p[1]));
        let mut sources = std::collections::HashSet::new();
        for frame in &case.frames {
            let base = Path::new("fixtures").join(&case.id).join(frame.to_string());
            assert!(base.with_extension("png").exists());
            assert!(
                sources.insert(hash(&fs::read(base.with_extension("json")).unwrap())),
                "duplicate pose in {}",
                case.id
            );
        }
    }
    for pack in ["library", "rigs"] {
        let models: Vec<Case> =
            serde_json::from_slice(&fs::read(format!("assets/{pack}/cases.json")).unwrap())
                .unwrap();
        for model in models {
            let case = cases.iter().find(|c| c.id == model.id).unwrap();
            assert_eq!(case.frames, model.frames);
            assert_eq!(case.group, model.group);
        }
    }
}
