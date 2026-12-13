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
    assert!(Image::new(2, 3).square::<3>(2).is_err());
    assert!(Image::new(2, 2).square::<3>(3).is_err());
}
#[test]
fn real_fixture_roundtrip() {
    let src = serde_json::from_str(include_str!("../fixtures/shape/1.json")).unwrap();
    let packet = compiler::compile(src, None).unwrap();
    let actual = preview::render(&packet, 256);
    let expected = Image::read(Path::new("fixtures/shape/1.png")).unwrap();
    assert!(
        pixels::compare(&expected, &actual, None)
            .unwrap()
            .0
            .passes(LIMIT)
    );
}
