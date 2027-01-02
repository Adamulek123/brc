//! One packet-aware retry before quartering the texture area.
use super::*;

pub(super) fn target(row: &Value, cap: u64) -> Option<usize> {
    if row["violations"] != json!(["packet_bytes"])
        || !matches!(row["atlas_size"].as_u64(), Some(128 | 256))
    {
        return None;
    }
    let actual = &row["actual"];
    let packet = actual["packet_bytes"].as_u64()?;
    let texture = actual["texture_rgba_bytes"].as_u64()?;
    let triangles = actual["triangles"].as_u64()?;
    // Separate the fixed Base64 payload from geometry and JSON. Padding,
    // part metadata and seam duplication make this an estimate only.
    let payload = texture.checked_mul(4)?.div_ceil(3);
    if packet <= cap || cap <= payload || triangles < 64 || texture < 65_536 {
        return None;
    }
    // Leave 3% slack and avoid targeting less than three quarters of the mesh.
    let next = u128::from(triangles) * u128::from(cap - payload) * 97
        / (u128::from(packet - payload) * 100);
    (next * 4 >= u128::from(triangles) * 3).then_some(next as usize)
}

pub(super) fn configure(job: &mut Args, row: &Value, target: usize) {
    // Reducing the mesh can destroy thin texture strips. Spend the same
    // single retry on shorter UVs while preserving their topology.
    if row["decisions"]["directional_strips"] == true {
        job.fit_compact_uv = true;
    } else {
        job.budget = Some(target);
    }
}

pub(super) enum Output {
    Packet(String),
    Glb(Export),
}

pub(super) struct Candidate {
    pub row: Value,
    pub data: Output,
    pub manifest: Value,
}

impl Candidate {
    // Compare only passes from the same generated lit control. A larger atlas
    // needs a meaningful color gain with at most a small change in silhouette.
    pub fn choose(self, ordinary: Self) -> (Self, Value) {
        let metric = |c: &Self, key: &str| c.row["metrics"][key].as_f64().unwrap_or(f64::NAN);
        let color = metric(&ordinary, "color");
        let gain = color - metric(&self, "color");
        if self.row["atlas_size"].as_u64() > ordinary.row["atlas_size"].as_u64()
            && gain >= 0.003
            && gain >= 0.12 * color
            && metric(&self, "iou") >= metric(&ordinary, "iou") - 0.003
        {
            (self, ordinary.row)
        } else {
            (ordinary, self.row)
        }
    }

    pub fn publish(self, compared: bool) -> Result<Value> {
        let Self {
            mut row,
            data,
            mut manifest,
        } = self;
        let dir = Path::new(
            manifest["evidence"]
                .as_str()
                .context("missing candidate path")?,
        );
        let path = dir.join("manifest.json");
        ensure!(
            manifest["resources"]["passed"] == true && manifest["gate_passed"] != false,
            "unverified candidate"
        );
        let mut published = None;
        match data {
            Output::Packet(data) => {
                let digest = hash(data.as_bytes());
                ensure!(
                    manifest["studio_key"] == format!("model/1-{digest}")
                        && manifest["gate_passed"] == true,
                    "unverified packet choice"
                );
                studio::game_module(
                    dir,
                    &format!("local runtimeOnly=true\n{PLAYER}"),
                    &digest,
                    data.as_bytes(),
                )?;
                row["module"] = json!(dir.join("Scene.rbxmx"));
                row["module_sha256"] = json!(digest_file(&dir.join("Scene.rbxmx"))?);
                manifest["game_module"] = row["module"].clone();
            }
            Output::Glb(scene) => {
                use std::io::Write;
                let start = Instant::now();
                let bytes = glb::encode(
                    &scene.parts,
                    scene.center,
                    scene.scale,
                    &scene.atlas,
                    scene.size,
                    scene.basis,
                    scene.layout.as_deref(),
                )?;
                let dest = dir.join("Scene.glb");
                if scene.layout.is_some() {
                    let verified = crate::automation::check_glb_bytes(&bytes, None)?;
                    ensure!(
                        verified["triangles"] == row["actual"]["triangles"]
                            && verified["mesh_parts"] == row["actual"]["mesh_parts"],
                        "structured GLB differs from fitted resource counts"
                    );
                    row["structure"] = verified["structure"].clone();
                    manifest["structure"] = verified["structure"].clone();
                }
                let digest = hash(&bytes);
                let mut file = fs::File::create_new(&dest)?;
                if let Err(e) = file.write_all(&bytes).and_then(|_| file.flush()) {
                    drop(file);
                    let _ = fs::remove_file(&dest);
                    return Err(e.into());
                }
                published = Some(dest.clone());
                for (field, value) in [
                    ("glb", json!(dest)),
                    ("glb_sha256", json!(digest)),
                    ("glb_bytes", json!(bytes.len())),
                ] {
                    row[field] = value.clone();
                    manifest[field] = value;
                }
                manifest["elapsed_ms"] = json!(
                    manifest["elapsed_ms"].as_u64().unwrap_or_default()
                        + start.elapsed().as_millis() as u64
                );
            }
        }
        let save = || -> Result<()> { Ok(fs::write(path, serde_json::to_vec_pretty(&manifest)?)?) };
        if let Err(e) = save() {
            if let Some(dest) = published {
                let _ = fs::remove_file(dest);
            }
            return Err(e);
        }
        if !compared {
            return Ok(row);
        }
        row["decisions"]["packet_choice"] = if row["decisions"]["packet_refit"] == true {
            "texture"
        } else {
            "geometry"
        }
        .into();
        row["decisions"]["review_other_angles"] = true.into();
        Ok(row)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn manifest_failure_removes_only_our_glb() -> Result<()> {
        let dir = crate::reserve_run(Path::new("."), 1)?;
        let manifest = dir.join("manifest.json");
        fs::create_dir(&manifest)?;
        let publish =
            || {
                let mut part = super::super::tests::triangle(0, false, 1);
                part.poses[0] = pack_rows(
                    [
                        [0., 0., 0., 0., 0., 1.],
                        [1., 0., 0., 0., 0., 1.],
                        [0., 1., 0., 0., 0., 1.],
                    ]
                    .iter(),
                );
                Candidate {
                row: json!({}),
                manifest: json!({"evidence":dir,"resources":{"passed":true},"gate_passed":true}),
                data: Output::Glb(Export {
                    layout: None,
                    parts: vec![part], atlas: vec![255,255,255,255,128,128,255,0,255,0],
                    size: 1, center: [0.;3], scale:1.,
                    basis: Some(glam::Mat4::IDENTITY.to_cols_array_2d()),
                }),
            }.publish(false)
            };
        let dest = dir.join("Scene.glb");
        assert!(
            publish()
                .unwrap_err()
                .downcast_ref::<std::io::Error>()
                .is_some()
        );
        assert!(!dest.exists());
        fs::write(&dest, b"existing")?;
        assert!(publish().is_err());
        assert_eq!(fs::read(&dest)?, b"existing");
        fs::remove_file(dest)?;
        fs::remove_dir(manifest)?;
        fs::remove_dir(dir)?;
        Ok(())
    }

    #[test]
    fn strip_retry_keeps_geometry_and_ordinary_retry_trims_it() {
        for strips in [true, false] {
            let mut job = Args {
                budget: Some(6000),
                ..Default::default()
            };
            configure(
                &mut job,
                &json!({"decisions":{"directional_strips":strips}}),
                5300,
            );
            assert_eq!(job.fit_compact_uv, strips);
            assert_eq!(job.budget, Some(if strips { 6000 } else { 5300 }));
        }
    }

    #[test]
    fn only_trim_small_packet_overruns() {
        let row = json!({"atlas_size":256,"violations":["packet_bytes"],
            "actual":{"texture_rgba_bytes":750000,"packet_bytes":1400000,"triangles":6000}});
        assert_eq!(target(&row, 1_360_000), Some(5238));
        for cap in [0, 1_000_000, 1_200_000, 1_400_000, u64::MAX] {
            assert_eq!(target(&row, cap), None);
        }
        for violations in [
            json!([]),
            json!(["triangles"]),
            json!(["mesh_parts", "packet_bytes"]),
        ] {
            let mut other = row.clone();
            other["violations"] = violations;
            assert_eq!(target(&other, 1_360_000), None);
        }
        for (key, value) in [
            ("triangles", json!(63)),
            ("texture_rgba_bytes", json!(65535)),
            ("packet_bytes", Value::Null),
        ] {
            let mut other = row.clone();
            other["actual"][key] = value;
            assert_eq!(target(&other, 1_360_000), None);
        }
        let mut small = row;
        small["atlas_size"] = json!(64);
        assert_eq!(target(&small, 1_360_000), None);
    }

    #[test]
    fn require_absolute_and_relative_color_gain_and_preserve_outline() {
        let candidate = |size: usize, color: f64, iou: f64| Candidate {
            row: json!({"atlas_size":size,"metrics":{"color":color,"iou":iou}}),
            data: Output::Packet(String::new()),
            manifest: Value::Null,
        };
        let wins = |color, iou, baseline| {
            let (winner, _) = candidate(256, color, iou).choose(candidate(128, baseline, 0.99));
            winner.row["atlas_size"] == 256
        };
        assert!(wins(0.02, 0.989, 0.03));
        assert!(!wins(0.02, 0.98, 0.03));
        assert!(!wins(0.008, 0.99, 0.01));
        assert!(!wins(0.046, 0.99, 0.05));
        assert!(!wins(0.03, 0.99, 0.03));
    }
}
