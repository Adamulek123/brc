//! Explicit native import of a restricted Blender 4.5 source scene.
//! Do not guess what Blender's dependency graph would compute. Any unsupported
//! feature must return a diagnostic so callers can retry with the full bridge.
mod dna;
mod lamps;
mod material;
mod mesh;

use super::{Group, Lamp, LampKey, Object, Stage, Tile};
use anyhow::{Context, Result, bail, ensure};
use dna::Dna;
use glam::{Mat3, Vec3};
use serde_json::{Value, json};
use std::{
    fs,
    io::Read,
    path::{Path, PathBuf},
};

// Binary32 camera calibration for scene_export.py's fixed
// Rx(-90°) * Rx(18°) * Rz(-28°) inspection transform (column major).
const BASIS: Mat3 = Mat3::from_cols_array(&[
    0.88294756,
    -0.14507465,
    0.44649407,
    0.46947163,
    0.2728457,
    -0.83973306,
    0.,
    0.95105654,
    0.30901685,
]);

// mathutils matrix multiplication sums rounded float products in double.
// One ulp in the transform can change mesh simplification tie breaks.
fn apply_basis(basis: Mat3, v: Vec3) -> Vec3 {
    ((basis.x_axis * v.x).as_dvec3()
        + (basis.y_axis * v.y).as_dvec3()
        + (basis.z_axis * v.z).as_dvec3())
    .as_vec3()
}

fn orient(basis: Mat3, m: Mat3) -> Mat3 {
    Mat3::from_cols(
        apply_basis(basis, m.x_axis),
        apply_basis(basis, m.y_axis),
        apply_basis(basis, m.z_axis),
    )
}

fn local(d: &Dna<'_>, obj: u64) -> Result<(Mat3, Vec3)> {
    ensure!(
        d.i(obj, "rotmode")? == 1
            && d.floats::<3>(obj, "dloc")? == [0.; 3]
            && d.floats::<3>(obj, "drot")? == [0.; 3]
            && d.floats::<3>(obj, "dscale")? == [1.; 3],
        "expected XYZ rotation without delta transforms"
    );
    let [x, y, z] = d.floats(obj, "rot")?;
    let scale = Vec3::from_array(d.floats(obj, "size")?);
    ensure!(
        scale.min_element() > 1e-6 && scale.max_element() < 1e6,
        "unsupported scale"
    );
    // Blender forms XYZ Euler entries in double, rounds each to float,
    // then scales the columns in float.
    let (sx, cx) = f64::from(x).sin_cos();
    let (sy, cy) = f64::from(y).sin_cos();
    let (sz, cz) = f64::from(z).sin_cos();
    let rotation = Mat3::from_cols_array(
        &[
            cy * cz,
            cy * sz,
            -sy,
            sy * (sx * cz) - cx * sz,
            sy * (sx * sz) + cx * cz,
            cy * sx,
            sy * (cx * cz) + sx * sz,
            sy * (cx * sz) - sx * cz,
            cy * cx,
        ]
        .map(|v| v as f32),
    );
    Ok((
        rotation * Mat3::from_diagonal(scale),
        Vec3::from_array(d.floats(obj, "loc")?),
    ))
}

fn validate_object(d: &Dna<'_>, obj: u64) -> Result<()> {
    d.require(obj, "Object")?;
    ensure!(
        d.i(obj, "restrictflag")? & 5 == 0 && d.i(obj, "mode")? == 0 && d.i(obj, "transflag")? == 0,
        "hidden, instanced or edited object"
    );
    for name in [
        "id.lib",
        "id.override_library",
        "parent",
        "track",
        "proxy",
        "ipo",
        "pose",
        "rigidbody_object",
        "rigidbody_constraint",
        "light_linking",
        "dup_group",
        "soft",
    ] {
        ensure!(
            d.ptr(obj, name)? == 0,
            "unsupported object dependency {name}"
        );
    }
    for name in [
        "modifiers",
        "constraints",
        "particlesystem",
        "nlastrips",
        "effect",
        "hooks",
    ] {
        // Some list entries inherit their link fields from an embedded
        // struct. Empty lists require no traversal or type interpretation.
        ensure!(d.bytes(obj, name)? == [0; 16], "unsupported object {name}");
    }
    Ok(())
}

fn material_of(d: &Dna<'_>, obj: u64, data: u64) -> Result<u64> {
    for (p, name) in [
        (obj, "adt"),
        (data, "adt"),
        (data, "key"),
        (data, "id.lib"),
        (data, "ipo"),
    ] {
        ensure!(
            d.ptr(p, name)? == 0,
            "mesh animation or linked dependency {name}"
        );
    }
    let slots = d.i(data, "totcol")?;
    ensure!(
        matches!(slots, 0 | 1) && d.i(obj, "totcol")? == slots,
        "one material per mesh required"
    );
    if slots == 0 {
        return Ok(0);
    }
    let bits = d.ptr(obj, "matbits")?;
    ensure!(
        bits == 0 || d.bytes(bits, "")?.first() == Some(&0),
        "unsupported object material override"
    );
    let mat = d.ptr(d.ptr(data, "mat")?, "")?;
    d.require(mat, "Material")?;
    ensure!(d.ptr(mat, "id.lib")? == 0, "linked material");
    Ok(mat)
}

fn scene_objects(d: &Dna<'_>, scene: u64) -> Result<Vec<u64>> {
    ensure!(
        d.ptr(scene, "adt")? == 0
            && d.ptr(scene, "set")? == 0
            && d.ptr(scene, "rigidbody_world")? == 0,
        "scene animation, background scenes or physics require Blender"
    );
    let layers = d.list(scene, "view_layers")?;
    ensure!(layers.len() == 1, "expected one view layer");
    let layer = layers[0];
    d.require(layer, "ViewLayer")?;
    ensure!(d.ptr(layer, "mat_override")? == 0, "material override");
    for p in d.blocks("LayerCollection") {
        ensure!(
            d.i(p, "flag")? == 0,
            "excluded or overridden layer collection"
        );
    }
    for p in d.blocks("Collection") {
        ensure!(
            d.i(p, "flag")? & !32 == 0 && d.ptr(p, "id.lib")? == 0,
            "restricted or linked collection"
        );
    }
    let bases = d.list(layer, "object_bases")?;
    ensure!(
        (1..=1024).contains(&bases.len()),
        "expected 1..1024 scene objects"
    );
    let mut objects = Vec::new();
    for b in bases {
        d.require(b, "Base")?;
        ensure!(
            d.i(b, "flag")? & 0xd6 == 0xd6,
            "unsupported view layer visibility"
        );
        let p = d.ptr(b, "object")?;
        validate_object(d, p).with_context(|| format!("object {}", objects.len()))?;
        objects.push(p);
    }
    Ok(objects)
}

// Both retained exports and one-off verdicts decode the serialized stage.
// This keeps their metadata identical to a replay from disk.
pub(super) struct Snapshot {
    stage: Vec<u8>,
    samples: std::sync::Arc<[Vec<[f32; 6]>]>,
    atlas: Vec<u8>,
}

impl Snapshot {
    pub(super) fn decode(self) -> Result<super::direct::Import> {
        Ok(super::direct::Import {
            stage: serde_json::from_slice(&self.stage)?,
            samples: self.samples,
            atlas: self.atlas,
        })
    }
}

const CAP: usize = 64 * 1024 * 1024;
pub(crate) fn check_blend_size(size: u64) -> Result<()> {
    ensure!(size <= CAP as u64, "direct .blend input exceeds 64 MiB");
    Ok(())
}

fn source_bytes(input: &Path) -> Result<Vec<u8>> {
    let mut bytes = Vec::new();
    let file = fs::File::open(input)?;
    check_blend_size(file.metadata()?.len())?;
    file.take(CAP as u64 + 1).read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= CAP, "direct .blend size limit");
    Ok(bytes)
}

struct Scene<'a> {
    dna: Dna<'a>,
    materials: Vec<u64>,
    stage: Stage,
    samples: std::sync::Arc<[Vec<[f32; 6]>]>,
}

fn parse(bytes: &[u8], mut times: Vec<i32>) -> Result<Scene<'_>> {
    let d = Dna::parse(bytes)?;
    let scenes = d.blocks("Scene");
    ensure!(
        scenes.len() == 1 && d.blocks("Library").is_empty(),
        "expected one local scene"
    );
    let scene = scenes[0];
    let fps = d.i(scene, "r.frs_sec")? as f32 / d.f(scene, "r.frs_sec_base")?;
    ensure!(
        fps.is_finite() && fps > 0. && d.i(scene, "r.framapto")? == d.i(scene, "r.images")?,
        "unsupported frame remapping"
    );
    if times.is_empty() {
        times.push(d.i(scene, "r.cfra")?)
    }
    let mut materials = Vec::new();
    let mut objects = Vec::new();
    let mut buffers = Vec::new();
    let mut lights = Vec::new();
    let mut lo = Vec3::splat(f32::INFINITY);
    let mut hi = Vec3::splat(f32::NEG_INFINITY);
    let mut corners = 0;
    let mut elements = 0u64;
    for obj in scene_objects(&d, scene)? {
        match d.i(obj, "type")? {
            1 => {
                let mesh = d.ptr(obj, "data")?;
                d.require(mesh, "Mesh")?;
                let mat = material_of(&d, obj, mesh)?;
                let slot = materials.iter().position(|&p| p == mat).unwrap_or_else(|| {
                    materials.push(mat);
                    materials.len() - 1
                });
                let (linear, location) = local(&d, obj)?;
                let count = usize::try_from(d.i(mesh, "totloop")?)?;
                for field in ["totvert", "totedge"] {
                    elements += u64::try_from(d.i(mesh, field)?)?;
                }
                corners += count;
                ensure!(
                    elements <= 2_000_000
                        && corners <= 1_000_000
                        && corners * times.len() <= 12_000_000,
                    "direct .blend geometry limit"
                );
                let (mut object, vertices) = mesh::read(
                    &d,
                    obj,
                    mesh,
                    orient(BASIS, linear),
                    apply_basis(BASIS, location),
                    slot,
                )?;
                for &[x, y, z, ..] in &vertices {
                    let v = Vec3::new(x, y, z);
                    lo = lo.min(v);
                    hi = hi.max(v);
                }
                // Static vertices can be addressed by the same stage key at every time.
                object.samples = vec![[objects.len(), 0]; times.len()];
                buffers.push(vertices);
                objects.push(object);
            }
            10 => {
                ensure!(lights.len() < 256, "light limit");
                lights.push(obj);
            }
            _ => bail!("unsupported object type, use Blender"),
        }
    }
    let extent = (hi.as_dvec3() - lo.as_dvec3()).max_element();
    ensure!(
        extent > 1e-9 && extent.is_finite(),
        "empty or collapsed scene"
    );
    let scale = 3.65 / extent;
    let mut lamp_issues = Vec::new();
    let mut curves = lamps::Curves::new(&times);
    let lamps = lights
        .into_iter()
        .map(|p| lamps::read(&d, p, BASIS, &mut curves, scale, &mut lamp_issues))
        .collect::<Result<_>>()?;
    let clips = d
        .actions_in_file_order()
        .map(|p| {
            Ok(d.text(p, "id.name")?
                .get(2..)
                .context("invalid action name")?
                .to_owned())
        })
        .collect::<Result<_>>()?;
    let particles = vec![Vec::new(); times.len()];
    let stage = Stage {
        meters_per_unit: None,
        basis: Some(glam::Mat4::from_mat3(BASIS).transpose().to_cols_array_2d()),
        lamps,
        probes: vec![],
        obstacles: vec![],
        material_audit: Some(vec![]),
        colliders: vec![],
        size: 0,
        tiles: vec![],
        objects: objects.into(),
        issues: lamp_issues,
        center: ((hi.as_dvec3() + lo.as_dvec3()) * 0.5).as_vec3().to_array(),
        scale: scale as f32,
        times,
        fps,
        bones: json!({}),
        particles,
        clips,
    };
    Ok(Scene {
        dna: d,
        materials,
        stage,
        samples: buffers.into(),
    })
}

impl Scene<'_> {
    fn snapshot(&mut self, size: usize, dir: Option<&Path>) -> Result<Snapshot> {
        self.stage.size = size;
        let (tiles, atlas) = material::atlas(&self.dna, &self.materials, size)?;
        ensure!(
            tiles.iter().any(|tile| tile.double_sided),
            "single-sided camera selection requires Blender"
        );
        self.stage.tiles = tiles;
        if let Some(dir) = dir {
            fs::write(dir.join("atlas.bin"), &atlas)?;
            super::direct::write_samples(dir, &self.samples)?;
        }
        let stage = serde_json::to_vec(&self.stage)?;
        if let Some(dir) = dir {
            fs::write(dir.join("scene.brcstage"), &stage)?;
        }
        Ok(Snapshot {
            stage,
            samples: self.samples.clone(),
            atlas,
        })
    }
}

pub(super) fn in_memory(
    input: &Path,
    times: Vec<i32>,
    size: usize,
) -> Result<(super::direct::Import, String)> {
    let bytes = source_bytes(input)?;
    let snapshot = parse(&bytes, times)?.snapshot(size, None)?;
    let digest = crate::hash(&bytes);
    drop(bytes);
    Ok((snapshot.decode()?, digest))
}

pub(super) fn export(
    input: &Path,
    times: Vec<i32>,
    targets: &[(PathBuf, usize)],
) -> Result<(Vec<Snapshot>, String)> {
    let bytes = source_bytes(input)?;
    let mut scene = parse(&bytes, times)?;
    // Keep at most one small group of profiles alive while the GLB
    // batch runs. Larger scenes take the original staged path.
    let mut retained = Vec::new();
    // Charge actual backing capacities, including the serialized metadata.
    // Keep an ordered prefix so a large earlier target forces disk replay
    // for the rest. Never retain more than the next two conversions.
    let mut remaining = 4usize * 1024 * 1024;
    remaining = remaining.saturating_sub(
        std::mem::size_of_val(&*scene.samples)
            + scene
                .samples
                .iter()
                .map(|s| s.capacity() * std::mem::size_of::<[f32; 6]>())
                .sum::<usize>(),
    );
    for (dir, size) in targets {
        let snapshot = scene.snapshot(*size, Some(dir))?;
        remaining = remaining.saturating_sub(snapshot.atlas.capacity() + snapshot.stage.capacity());
        if targets.len() > 1 && retained.len() < 2 && remaining > 0 {
            retained.push(snapshot);
        }
    }
    Ok((retained, crate::hash(&bytes)))
}

#[test]
#[ignore = "set BRC_TEST_BLEND to the flat.blend generated by scripts/test_blend.py"]
fn retention_limit() -> Result<()> {
    let input = PathBuf::from(std::env::var("BRC_TEST_BLEND")?);
    let root = Path::new(".local").join(format!("retention-{}", std::process::id()));
    fs::create_dir_all(".local")?;
    fs::create_dir(&root)?;
    let targets = |pass: &str, sizes: &[usize]| {
        sizes
            .iter()
            .enumerate()
            .map(|(i, &size)| {
                let dir = root.join(format!("{pass}-{i}"));
                fs::create_dir(&dir)?;
                Ok((dir, size))
            })
            .collect::<Result<Vec<_>>>()
    };
    // A single export never retains. Three small profiles fit the byte
    // budget but only the first two may survive. Two 512px atlases alone
    // exceed 4 MiB, so the small third profile must stay on disk as well.
    assert!(
        export(&input, vec![1], &targets("single", &[256])?)?
            .0
            .is_empty()
    );
    let (small, digest) = export(&input, vec![1], &targets("small", &[256; 3])?)?;
    assert_eq!(digest, crate::hash(&fs::read(&input)?));
    assert_eq!(small.len(), 2);
    assert!(std::sync::Arc::ptr_eq(&small[0].samples, &small[1].samples));
    drop(small);
    let targets = targets("mixed", &[512, 512, 256])?;
    let (first, captured) = export(&input, vec![1], &targets)?;
    assert_eq!(first.len(), 1);
    assert_eq!(first[0].atlas.len(), 512 * 512 * 10);
    // Both the in-memory and disk stages must still work when the source
    // no longer exists at publication time.
    let missing = root.join("removed.blend");
    let jobs = targets
        .into_iter()
        .map(|(dir, size)| {
            let stage: Stage = serde_json::from_slice(&fs::read(dir.join("scene.brcstage"))?)?;
            assert_eq!(stage.size, size);
            assert_eq!(
                fs::metadata(dir.join("atlas.bin"))?.len(),
                (size * size * 10) as u64
            );
            let run = dir.with_extension("run");
            fs::create_dir(&run)?;
            fs::rename(dir, run.join("stage"))?;
            let args = crate::Args {
                direct_blend: true,
                module_only: true,
                atlas_size: Some(size),
                ..Default::default()
            };
            Ok((args, missing.clone(), run))
        })
        .collect::<Result<Vec<_>>>()?;
    let rows = super::compile_batch(super::Extracted {
        retained: first,
        digests: vec![captured; jobs.len()],
        jobs,
        ms: 0,
    })?;
    assert_eq!(rows.len(), 3);
    assert_eq!(rows[0]["studio_key"], rows[1]["studio_key"]);
    assert_ne!(rows[1]["studio_key"], rows[2]["studio_key"]);
    for row in rows {
        assert_eq!(row["source_sha256"], digest);
    }
    fs::remove_dir_all(root)?;
    Ok(())
}
