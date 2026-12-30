//! Scene compilation, independent of benchmark fixtures and evaluation.
pub(crate) mod angles;
mod attachments;
mod blend;
mod charts;
mod components;
mod crossbars;
mod extent;
mod fittings;
mod glazing;
mod hollow;
mod panels;
mod recess;
mod relief;

pub(crate) use blend::check_blend_size;
mod direct;
pub(crate) use direct::compare;
mod glb;
mod gloss;
mod lighting;
mod normal_bake;
mod raster;
pub(crate) use raster::decode_vertex;
mod risk;
mod search;
pub(crate) mod structure;
pub(crate) use search::{FitGroup, fit_profiles};
pub(crate) const FIT_IOU: f64 = raster::IOU;
pub(crate) const FIT_COLOR: f64 = raster::COLOR;
mod views;
pub(crate) use views::Views;
pub(crate) mod resources;
use crate::{Args, fit::Format, hash, hex, output_dir, pixels::Image, studio};
use anyhow::{Context, Result, ensure};
use base64::prelude::*;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{fs, io::BufWriter, path::Path, process::Command, time::Instant};

#[derive(Deserialize, Serialize)]
struct Tile {
    name: String,
    rect: [usize; 3],
    #[serde(skip)]
    fit_height: Option<usize>,
    #[serde(skip)]
    wall: Option<hollow::Wall>,
    #[serde(skip)]
    strips: Option<std::sync::Arc<direct::strips::Plan>>,
    #[serde(skip)]
    constant: bool,
    #[serde(skip)]
    glossy_coat: f32,
    #[serde(skip)]
    clear_sheet: bool,
    #[serde(skip)]
    panel: Option<panels::Plan>,
    #[serde(skip)]
    relief: Option<relief::Plan>,

    double_sided: bool,
}
#[derive(Deserialize, Serialize)]
struct Stage {
    // Set by the Blender bridge after checking GLB export eligibility.
    #[serde(skip_serializing_if = "Option::is_none")]
    meters_per_unit: Option<f32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    basis: Option<[[f32; 4]; 4]>,
    #[serde(default)]
    lamps: Vec<Lamp>,
    #[serde(default)]
    probes: Vec<[f32; 3]>,
    #[serde(default)]
    obstacles: Vec<Obstacle>,
    material_audit: Option<Vec<String>>,
    #[serde(default)]
    colliders: Vec<[f32; 4]>,
    size: usize,
    tiles: Vec<Tile>,
    objects: std::sync::Arc<[Object]>,
    issues: Vec<Value>,
    center: [f32; 3],
    scale: f32,
    times: Vec<i32>,
    fps: f32,
    bones: Value,
    particles: Vec<Vec<Particle>>,
    clips: Vec<String>,
}
#[derive(Clone, Deserialize, Serialize)]
struct Object {
    #[serde(default)]
    mesh_collider: bool,
    self_distance: Option<f32>,
    skin: Option<Skin>,
    cloth: Option<Vec<(u32, f32)>>,
    name: String,
    groups: Vec<Group>,
    uv: Vec<[f32; 2]>,
    samples: Vec<[usize; 2]>,
}

fn sole_material_user(objects: &[Object], id: usize) -> Option<&Object> {
    let mut users = objects.iter().filter(|o| o.groups[0].material == id);
    let first = users.next()?;
    users.next().is_none().then_some(first)
}

#[derive(Clone, Deserialize, Serialize)]
struct Skin {
    names: Vec<String>,
    weights: Vec<Vec<(usize, f32)>>,
    vertices: Vec<[f32; 6]>,
    rest: Vec<[f32; 12]>,
    max_error: f32,
}
#[derive(Clone, Deserialize, Serialize)]
struct Group {
    material: usize,
    indices: Vec<u32>,
}
#[derive(Deserialize, Serialize)]
struct Obstacle {
    name: String,
    shape: String,
    keys: Vec<[f32; 10]>,
}

#[derive(Deserialize, Serialize)]
struct Lamp {
    name: String,
    kind: String,
    shadows: bool,
    keys: Vec<LampKey>,
}

#[derive(Deserialize, Serialize)]
struct LampKey {
    frame: [f32; 12],
    color: [f32; 3],
    brightness: f32,
    range: f32,
    angle: f32,
    size: [f32; 2],
}

impl LampKey {
    fn valid(&self) -> bool {
        // The player constructs a CFrame from the first two columns.
        // Reject non-rigid inputs before normalizing those axes in Luau.
        let m = &self.frame;
        let column = |i: usize| glam::Vec3::new(m[i], m[i + 4], m[i + 8]);
        let [a, b, c] = [column(0), column(1), column(2)];
        m.iter().all(|x| x.is_finite())
            && [a, b, c]
                .into_iter()
                .all(|v| (v.length_squared() - 1.).abs() < 1e-4)
            && [a.dot(b), b.dot(c), c.dot(a)]
                .into_iter()
                .all(|d| d.abs() < 1e-4)
            && (a.dot(b.cross(c)) - 1.).abs() < 1e-4
            && self.color.iter().all(|x| (0.0..=1.0).contains(x))
            && (0.0..=180.).contains(&self.angle)
            && (0.01..=60.).contains(&self.range)
            && (0.0..=1000.).contains(&self.brightness)
            && self.size.iter().all(|x| (0.001..=2048.).contains(x))
    }
}

// Match the two axes used by Dynamics.frameOf and the exporter's
// determinant threshold after normalization. Bone scale is allowed.
fn skin_frame(frame: &[f32; 12]) -> bool {
    let axis = |i: usize| glam::Vec3::new(frame[i], frame[i + 4], frame[i + 8]).try_normalize();
    matches!((axis(0), axis(1)), (Some(x), Some(y)) if x.cross(y).length_squared() >= 0.99999)
}

fn validate_bones(stage: &Stage) -> Result<()> {
    use std::collections::HashSet;
    let bones = stage.bones.as_object().context("invalid bone tracks")?;
    let mut native = HashSet::new();
    for skin in stage.objects.iter().filter_map(|obj| obj.skin.as_ref()) {
        let names = &skin.names;
        ensure!(
            (1..=200).contains(&names.len())
                && names.len() == skin.rest.len()
                && skin.rest.iter().all(skin_frame),
            "invalid skin bind frames"
        );
        let selected: HashSet<_> = names.iter().map(String::as_str).collect();
        ensure!(selected.len() == names.len(), "duplicate skin joint");
        for name in names {
            ensure!(
                !name.is_empty() && bones.contains_key(name),
                "invalid skin joint {name}"
            );
        }
        for &name in &selected {
            // External parents are roots for this skin. A chain of n
            // joints can have at most n-1 parent links.
            let mut joint = name;
            for depth in 1..=names.len() {
                let Some(parent) = bones[joint]["parent"]
                    .as_str()
                    .filter(|p| selected.contains(p))
                else {
                    break;
                };
                ensure!(depth < names.len(), "cyclic skin hierarchy at {name}");
                joint = parent;
            }
        }
        native.extend(selected);
    }
    // Sampled rigs also expose every pose through the joint API.
    for (name, bone) in bones {
        let poses = bone["poses"].as_array().context("invalid bone poses")?;
        ensure!(
            poses.len() == stage.times.len(),
            "invalid pose count for {name}"
        );
        let skinned = native.contains(name.as_str());
        for pose in poses {
            let frame = <[f32; 12]>::deserialize(pose).context("invalid bone frame")?;
            ensure!(
                frame.iter().all(|x| x.is_finite()) && (!skinned || skin_frame(&frame)),
                "invalid bone frame for {name}"
            );
        }
    }
    Ok(())
}

#[derive(Clone, Serialize)]
struct Part {
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    mesh_collider: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    self_distance: Option<f32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    skin: Option<PackedSkin>,
    #[serde(skip_serializing_if = "Option::is_none")]
    cloth: Option<Vec<(u32, f32)>>,
    name: String,
    double_sided: bool,
    material: usize,
    // Exclusive end triangle, source material and source part. Static LOD 0 only.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    ranges: Vec<(usize, usize, String)>,
    uv: Vec<[f32; 2]>,
    levels: Vec<Vec<u32>>,
    poses: Vec<String>,
    keys: Vec<usize>,
}

type Particle = (String, f32, f32, f32, f32);

#[derive(Serialize)]
struct Bundle<'a> {
    #[serde(skip_serializing_if = "Option::is_none")]
    rig: Option<&'a [Lamp]>,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    mobile: bool,
    obstacles: &'a [Obstacle],
    colliders: &'a [[f32; 4]],
    version: u8,
    times: &'a [i32],
    fps: f32,
    parts: &'a [Part],
    tiles: &'a [Tile],
    bones: &'a Value,
    center: [f32; 3],
    scale: f32,
    particles: &'a [Vec<Particle>],
}

struct MapData {
    rgba: String,
    size: usize,
}
type Maps = std::collections::BTreeMap<&'static str, MapData>;

// Standard Base64 contains no JSON escapes or CDATA terminator. Keep the
// large payloads out of both scans. Names and user metadata still use Serde.
fn finish_packet(mut prefix: String, maps: Maps, lighting: Option<Value>) -> Result<String> {
    use std::fmt::Write as _;
    ensure!(prefix.pop() == Some('}'), "invalid scene envelope");
    let mut out = ascii_json(prefix);
    out.reserve(maps.values().map(|m| m.rgba.len() + 64).sum::<usize>() + 16);
    out.push_str(r#","maps":{"#);
    for (i, (name, map)) in maps.into_iter().enumerate() {
        if i != 0 {
            out.push(',');
        }
        out.push_str(&ascii_json(serde_json::to_string(name)?));
        out.push_str(r#":{"rgba":""#);
        out.push_str(&map.rgba);
        write!(&mut out, r#"","size":{}}}"#, map.size).unwrap();
    }
    out.push('}');
    if let Some(value) = lighting {
        out.push_str(r#","lighting":"#);
        out.push_str(&ascii_json(serde_json::to_string(&value)?));
    }
    out.push('}');
    Ok(out)
}

#[test]
fn packet_tail_matches_serde() {
    #[derive(Serialize)]
    struct Expected<'a> {
        name: &'a str,
        maps: Value,
        #[serde(skip_serializing_if = "Option::is_none")]
        lighting: Option<Value>,
    }
    let name = "Łódź 🦊 ]]> \"\\";
    for lighting in [None, Some(json!({"custom":name}))] {
        for n in [0, 1, 2, 3, 135_000] {
            let maps: Maps = CHANNELS
                .iter()
                .map(|&(key, c)| {
                    (
                        key,
                        MapData {
                            size: if c == 0 { 512 } else { 1 },
                            rgba: base64_simd::STANDARD.encode_to_string(vec![0xfb; n + c]),
                        },
                    )
                })
                .collect();
            let expected = ascii_json(
                serde_json::to_string(&Expected {
                    name,
                    maps: Value::Object(
                        CHANNELS
                            .iter()
                            .map(|&(key, _)| {
                                let map = &maps[key];
                                (key.to_owned(), json!({"size":map.size,"rgba":map.rgba}))
                            })
                            .collect(),
                    ),
                    lighting: lighting.clone(),
                })
                .unwrap(),
            );
            assert_eq!(
                finish_packet(json!({"name":name}).to_string(), maps, lighting.clone()).unwrap(),
                expected
            );
        }
    }
}

// XML CDATA chunks split at byte boundaries. Keep multi-byte names intact in JSON.
fn ascii_json(data: String) -> String {
    if data.is_ascii() && !data.contains('>') {
        return data;
    }
    use std::fmt::Write;
    let mut out = String::with_capacity(data.len());
    for c in data.encode_utf16() {
        if c < 128 && c != 62 {
            out.push(c as u8 as char)
        } else {
            write!(out, "\\u{c:04x}").unwrap();
        }
    }
    out
}

pub fn check_legacy(a: &Args) -> Result<()> {
    ensure!(
        a.frames.is_none()
            && a.fps.is_none()
            && a.scene_views.is_none()
            && !a.direct_glb
            && !a.blender_atlas
            && !a.direct_blend
            && !a.module_only
            && a.resource_limits.is_none()
            && !a.bake_lighting
            && !a.relightable
            && !a.mobile
            && !a.fit_studio_lighting
            && !a.native_materials_only
            && a.clip.is_none()
            && a.lods.is_none()
            && !a.conservative_lods
            && a.budget.is_none()
            && (a.reference.is_none() || a.preview_only || a.verdict_only)
            && a.atlas_size.is_none(),
        "scene options require .blend, .glb or .gltf input"
    );
    Ok(())
}

fn frames(text: Option<&str>) -> Result<Vec<i32>> {
    let Some(text) = text else { return Ok(vec![]) };
    let f = text
        .split(':')
        .map(str::parse::<i32>)
        .collect::<Result<Vec<_>, _>>()?;
    let step = *f.get(2).unwrap_or(&1);
    ensure!(
        (2..=3).contains(&f.len())
            && step > 0
            && f[0] >= -1048574
            && f[1] <= 1048574
            && f[1] >= f[0]
            && (f[1] - f[0]) / step < 600,
        "expected START:END[:STEP] with 1..600 samples"
    );
    Ok((f[0]..=f[1]).step_by(step as usize).collect())
}

pub(crate) const PLAYER: &str = concat!(
    include_str!("../../studio/SurfaceContacts.luau"),
    "\n",
    include_str!("../../studio/Contacts.luau"),
    "\n",
    include_str!("../../studio/Dynamics.luau"),
    "\n",
    include_str!("../../studio/Lamps.luau"),
    "\n",
    include_str!("../../studio/Scene.luau")
);

const BLENDER_LAUNCH: &str = "Could not start Blender. Set BLENDER to the Blender 4.5 executable and check with brc doctor --json. Static .glb files can be optimized without Blender";

pub(crate) fn blender_script() -> Result<std::path::PathBuf> {
    let exe = std::env::current_exe()?;
    let base = exe.parent().context("missing executable directory")?;
    // Never execute a same-named script from the input working directory.
    // A DLL host can point to its trusted kit explicitly.
    let root = std::env::var_os("BRC_ROOT")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| {
            if base.join("blender/scene_export.py").is_file() {
                return base.to_owned();
            }
            if let Some(target) = base.parent().filter(|p| p.ends_with("target"))
                && let Some(repo) = target.parent().filter(|p| p.join("Cargo.toml").is_file())
            {
                return repo.to_owned();
            }
            base.to_owned()
        });
    Ok(std::path::absolute(root.join("blender/scene_export.py"))?)
}

pub(crate) fn blender_program() -> std::path::PathBuf {
    std::env::var_os("BLENDER")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| {
            #[cfg(windows)]
            for root in ["LOCALAPPDATA", "ProgramFiles"] {
                if let Some(dir) = std::env::var_os(root) {
                    let mut dir = std::path::PathBuf::from(dir);
                    if root == "LOCALAPPDATA" {
                        dir.push("Programs");
                    }
                    dir.push("Blender Foundation");
                    let installed = dir.join("Blender 4.5/blender.exe");
                    if installed.is_file() {
                        return installed;
                    }
                    // Portable ZIP installs use a versioned directory. Restrict
                    // discovery to official 4.5 patch names in the install root.
                    if let Ok(entries) = fs::read_dir(dir)
                        && let Some((_, exe)) = entries
                            .flatten()
                            .filter_map(|entry| {
                                let name = entry.file_name();
                                let patch = name
                                    .to_str()?
                                    .strip_prefix("blender-4.5.")?
                                    .strip_suffix("-windows-x64")?
                                    .parse::<u32>()
                                    .ok()?;
                                let exe = entry.path().join("blender.exe");
                                exe.is_file().then_some((patch, exe))
                            })
                            .max_by_key(|(patch, _)| *patch)
                    {
                        return exe;
                    }
                }
            }
            #[cfg(target_os = "macos")]
            if Path::new("/Applications/Blender.app/Contents/MacOS/Blender").is_file() {
                return "/Applications/Blender.app/Contents/MacOS/Blender".into();
            }
            "blender".into()
        })
}

pub(crate) fn blender_command() -> Result<Command> {
    let script = blender_script()?;
    ensure!(
        script.is_file(),
        "missing Blender bridge. Install the blender directory next to brc or set BRC_ROOT to a trusted kit containing blender/scene_export.py. Check with brc doctor --json"
    );
    let mut command = Command::new(blender_program());
    command
        .args([
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            "-t",
            "4",
            "--python-exit-code",
            "1",
            "--python",
        ])
        .arg(script)
        .arg("--");
    Ok(command)
}

fn extract(
    args: &Args,
    input: &Path,
    dir: &Path,
    size: usize,
    frames: Vec<i32>,
) -> Result<Option<String>> {
    fs::create_dir(dir)?;
    if args.direct_blend {
        return blend::export(input, frames, &[(dir.to_owned(), size)])
            .map(|(_, digest)| Some(digest))
            .context(
                "direct .blend import failed, retry without --direct-blend for Blender evaluation",
            );
    }
    let log = fs::File::create(dir.join("blender.log"))?;
    let status = blender_command()?
        .arg(std::path::absolute(input)?)
        .arg(std::path::absolute(dir)?)
        .arg(serde_json::to_string(&frames)?)
        .arg(size.to_string())
        .arg(args.clip.as_deref().unwrap_or(""))
        .arg(if args.fit_studio_lighting {
            "fit"
        } else if args.bake_lighting {
            "combined"
        } else if args.native_materials_only {
            "strict"
        } else {
            "pbr"
        })
        .stdout(log.try_clone()?)
        .stderr(log)
        .status()
        .context(BLENDER_LAUNCH)?;
    let errors = dir.join("material-blockers.json");
    if !status.success() && errors.exists() {
        let blockers: Vec<String> = serde_json::from_slice(&fs::read(errors)?)?;
        anyhow::bail!(
            "native materials required, unsupported: {}",
            blockers.join(", ")
        );
    }
    ensure!(
        status.success(),
        "Blender extraction failed, see {}/blender.log",
        dir.display()
    );
    Ok(None)
}

const CHANNELS: [(&str, usize); 5] = [
    ("ColorMap", 0),
    ("NormalMap", 4),
    ("MetalnessMap", 7),
    ("RoughnessMap", 8),
    ("EmissiveMask", 9),
];
// A zero side omits the unused emissive mask. Constant maps occupy one pixel.
fn map_size(atlas: &[u8], side: usize, fitted: bool, c: usize) -> usize {
    let uniform = !(fitted && c == 0)
        && atlas.chunks_exact(10).all(|p| match c {
            0 => p[..4] == atlas[..4],
            4 => p[4..7] == atlas[4..7],
            _ => p[c] == atlas[c],
        });
    if !uniform {
        side
    } else if c == 9 && atlas[c] == 0 {
        0
    } else {
        1
    }
}

fn maps(
    dir: Option<&Path>,
    atlas: &[u8],
    side: usize,
    fitted: bool,
    planned: Option<[usize; 5]>,
) -> Result<Maps> {
    use rayon::prelude::*;
    let entries = CHANNELS
        .par_iter()
        .enumerate()
        .map(
            |(i, &(name, c))| -> Result<Option<(&'static str, MapData)>> {
                let size =
                    planned.map_or_else(|| map_size(atlas, side, fitted, c), |sizes| sizes[i]);
                if size == 0 {
                    return Ok(None);
                }
                let uniform = size == 1;
                let atlas = if uniform && dir.is_none() {
                    &atlas[..10]
                } else {
                    atlas
                };
                let mut data = Vec::with_capacity(atlas.len() / 10 * 4);
                for texel in atlas.chunks_exact(10) {
                    let rgba = match c {
                        0 => [texel[0], texel[1], texel[2], texel[3]],
                        4 => [texel[4], texel[5], texel[6], 255],
                        _ => [texel[c], texel[c], texel[c], 255],
                    };
                    data.extend(rgba);
                }
                if let Some(dir) = dir {
                    let file = fs::File::create(dir.join(format!("{name}.png")))?;
                    let mut enc = png::Encoder::new(BufWriter::new(file), side as u32, side as u32);
                    enc.set_color(png::ColorType::Rgba);
                    enc.set_depth(png::BitDepth::Eight);
                    enc.set_compression(png::Compression::Fastest);
                    let mut writer = enc.write_header()?;
                    writer.write_image_data(&data)?;
                    writer.finish()?;
                }
                if uniform {
                    data.truncate(4);
                }
                Ok(Some((
                    name,
                    MapData {
                        size,
                        rgba: base64_simd::STANDARD.encode_to_string(&data),
                    },
                )))
            },
        )
        .collect::<Result<Vec<_>>>()?;
    Ok(entries.into_iter().flatten().collect())
}

fn normalize_vertex(v: &mut [f32; 6], center: [f32; 3], scale: f32) -> Result<()> {
    for (x, c) in v[..3].iter_mut().zip(center) {
        *x = (*x - c) * scale;
    }
    ensure!(v.iter().all(|x| x.abs() <= 2.), "invalid normalized vertex");
    Ok(())
}

fn sample(
    root: &Path,
    key: [usize; 2],
    count: usize,
    center: [f32; 3],
    scale: f32,
) -> Result<Vec<[f32; 6]>> {
    decode_sample(&sample_bytes(root, key, count)?, center, scale)
}

fn sample_bytes(root: &Path, key: [usize; 2], count: usize) -> Result<Vec<u8>> {
    let data = fs::read(root.join(format!("{}-{}.bin", key[0], key[1])))?;
    ensure!(data.len() == 24 * count, "invalid vertex buffer");
    Ok(data)
}

fn decode_sample(data: &[u8], center: [f32; 3], scale: f32) -> Result<Vec<[f32; 6]>> {
    data.chunks_exact(24)
        .map(|p| {
            let mut v = std::array::from_fn(|i| {
                f32::from_le_bytes(p[i * 4..i * 4 + 4].try_into().unwrap())
            });
            normalize_vertex(&mut v, center, scale)?;
            Ok(v)
        })
        .collect()
}

fn seam_flags(pos: &[[f32; 3]], uv: &[[f32; 2]]) -> Vec<meshopt::SimplifyVertex> {
    let mut seen = std::collections::HashMap::with_capacity(pos.len());
    let mut flags = vec![meshopt::SimplifyVertex::None; pos.len()];
    for (i, p) in pos.iter().enumerate() {
        let first = *seen.entry(position_key(*p)).or_insert(i);
        if uv[i] != uv[first] {
            flags[i] = meshopt::SimplifyVertex::Protect;
            flags[first] = meshopt::SimplifyVertex::Protect;
        }
    }
    flags
}

// A collapse across disconnected faces can erase a protrusion even when
// meshopt reports low error. Check both measures before accepting a pass.
fn loses_extent(pos: &[[f32; 3]], previous: &[u32], next: &[u32]) -> bool {
    let bounds = |indices: &[u32]| {
        let mut lo = glam::Vec3::splat(f32::INFINITY);
        let mut hi = glam::Vec3::splat(f32::NEG_INFINITY);
        for &i in indices {
            let p = glam::Vec3::from_array(pos[i as usize]);
            lo = lo.min(p);
            hi = hi.max(p);
        }
        hi - lo
    };
    let extent = bounds(previous);
    (extent - bounds(next)).max_element() > 0.05 * extent.max_element()
}

#[test]
fn collapsed_protrusion() {
    let pos = [[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [1.25, 1., 0.]];
    let full = [0, 1, 2, 1, 3, 2];
    assert!(loses_extent(&pos, &full, &[0, 1, 2]));
    assert!(!loses_extent(&pos, &full, &[0, 1, 3]));
}

#[derive(Clone, Copy, PartialEq)]
enum Reduction {
    Ordinary,
    Fit,
    Redistribute,
    Adaptive,
    AdaptiveRedistribute,
}

pub(crate) fn pack_lod(idx: &[u32], verts: &[[f32; 6]], uv: &[[f32; 2]]) -> Vec<u32> {
    optimize(idx, verts, uv, idx.len() / 3, 2, true, Reduction::Ordinary)
        .pop()
        .unwrap()
}

fn attributes(verts: &[[f32; 6]], uv: &[[f32; 2]]) -> Vec<f32> {
    verts
        .iter()
        .zip(uv)
        .flat_map(|(v, t)| [v[3], v[4], v[5], t[0], t[1]])
        .collect()
}

fn relax_seams(flags: &mut [meshopt::SimplifyVertex]) {
    for flag in flags {
        if *flag == meshopt::SimplifyVertex::Protect {
            *flag = meshopt::SimplifyVertex::Priority;
        }
    }
}

fn reduce_preserving_folds(
    idx: &[u32],
    pos: &[[f32; 3]],
    attr: &[f32],
    flags: &[meshopt::SimplifyVertex],
    target: usize,
    normal_weight: f32,
) -> Vec<u32> {
    meshopt::simplify_with_attributes_and_locks_decoder(
        idx,
        pos,
        attr,
        &[normal_weight, normal_weight, normal_weight, 0.15, 0.15],
        20,
        flags,
        target,
        0.075,
        meshopt::SimplifyOptions::Permissive
            | meshopt::SimplifyOptions::ErrorClamped
            | meshopt::SimplifyOptions::PreserveFolds,
        None,
    )
}

// A highly reduced backlit assembly can lose the thin support rings
// behind its panels. Preserve angular coverage within the same part budget.
fn rail_trim(idx: &[u32], verts: &[[f32; 6]], uv: &[[f32; 2]], budget: usize) -> Option<Vec<u32>> {
    if idx.len() > 300_000 || verts.len() > 150_000 || budget < 256 || idx.len() < budget * 6 {
        return None;
    }
    let pos: Vec<[f32; 3]> = verts.iter().map(|v| [v[0], v[1], v[2]]).collect();
    let flags = attachments::rails(idx, &pos, budget)?;
    let attr = attributes(verts, uv);
    let reduced = reduce_preserving_folds(idx, &pos, &attr, &flags, budget * 3, 0.015);
    if !reduced.is_empty() && reduced.len() <= budget * 3 && !loses_extent(&pos, idx, &reduced) {
        return Some(meshopt::optimize_vertex_cache(&reduced, verts.len()));
    }
    None
}

// Importers can differ by a few ulps after transforming the same mesh.
// Evaluate lower-level collapses at the positions the client decodes. Keep
// the original geometry if rounding would weld distinct source positions.
fn packet_positions(pos: &[[f32; 3]]) -> Option<Vec<[f32; 3]>> {
    let mut sources = std::collections::HashMap::with_capacity(pos.len());
    pos.iter()
        .map(|&p| {
            let key = p.map(|x| (x * 16383.).round() as i16);
            if *sources.entry(key).or_insert(p) != p {
                return None;
            }
            Some(key.map(|x| f32::from(x) / 16383.))
        })
        .collect()
}

fn optimize(
    idx: &[u32],
    verts: &[[f32; 6]],
    uv: &[[f32; 2]],
    budget: usize,
    lods: usize,
    conservative: bool,
    mode: Reduction,
) -> Vec<Vec<u32>> {
    let fit = mode != Reduction::Ordinary;
    if lods == 1 && budget * 3 >= idx.len() {
        return vec![meshopt::optimize_vertex_cache(idx, verts.len())];
    }
    let mut result: Vec<Vec<u32>> = vec![];
    let pos: Vec<[f32; 3]> = verts.iter().map(|v| [v[0], v[1], v[2]]).collect();
    let attr = attributes(verts, uv);
    // At very high reduction ratios a sequence of full-size regular,
    // permissive and retry passes spends most of its time on vertices that
    // cannot survive. Start with one attribute-aware pass. Anchor extrema so
    // that broad planar sections and long narrow projections retain scale.
    if fit && lods == 1 && idx.len() / 3 >= 32 * budget {
        let mut flags = seam_flags(&pos, uv);
        relax_seams(&mut flags);
        let mut bounds = [idx[0] as usize; 6];
        for &v in idx {
            let i = v as usize;
            for axis in 0..3 {
                if pos[i][axis] < pos[bounds[2 * axis]][axis] {
                    bounds[2 * axis] = i;
                }
                if pos[i][axis] > pos[bounds[2 * axis + 1]][axis] {
                    bounds[2 * axis + 1] = i;
                }
            }
        }
        for index in bounds {
            flags[index] = meshopt::SimplifyVertex::Lock;
        }
        let reduced = reduce_preserving_folds(idx, &pos, &attr, &flags, budget * 3, 0.01);
        if !reduced.is_empty() && !loses_extent(&pos, idx, &reduced) {
            return vec![meshopt::optimize_vertex_cache(&reduced, verts.len())];
        }
    }
    let mut locks = vec![false; verts.len()];
    let mut seams = None;
    if matches!(mode, Reduction::Adaptive | Reduction::AdaptiveRedistribute)
        && lods == 1
        && budget >= 256
        && idx.len() <= 3 * 128_000
    {
        let pocket = recess::anchors(idx, &pos);
        if !pocket.is_empty() {
            let mut flags = seam_flags(&pos, uv);
            for &id in &pocket {
                locks[id] = true;
                flags[id] = meshopt::SimplifyVertex::Lock;
            }
            seams = Some(flags);
        }
    }
    let mut last = idx.to_vec();
    let mut lower_pos = None;
    for level in 0..lods {
        if conservative && level == 1 {
            lower_pos = packet_positions(&pos);
        }
        let target = (budget >> level).max(1) * 3;
        if target < last.len() {
            let guard = conservative && level > 0;
            let collapse_pos = lower_pos.as_deref().unwrap_or(&pos);
            let safe = |next: &[u32], error: f32| {
                !guard || (error <= 0.02 && !loses_extent(&pos, &result[level - 1], next))
            };
            let mut error = 0.;
            let reduced = meshopt::simplify_with_attributes_and_locks_decoder(
                &last,
                collapse_pos,
                &attr,
                &[0.04, 0.04, 0.04, 0.25, 0.25],
                20,
                &locks,
                target,
                0.02 * (1 << level) as f32,
                meshopt::SimplifyOptions::RegularizeLight,
                guard.then_some(&mut error),
            );
            if !reduced.is_empty() && !safe(&reduced, error) {
                result.push(result[level - 1].clone());
                continue;
            }
            if !reduced.is_empty() {
                last = reduced;
            }
            // Flat-shaded exporters often split every corner. Permit collapses
            // across normal discontinuities only if the regular pass stalls.
            if last.len() > target + if fit { 0 } else { target / 5 } {
                let protected = seams.get_or_insert_with(|| seam_flags(&pos, uv));
                let reduced = meshopt::simplify_with_attributes_and_locks_decoder(
                    &last,
                    collapse_pos,
                    &attr,
                    &[0.04, 0.04, 0.04, 0.25, 0.25],
                    20,
                    protected,
                    target,
                    0.02 * (1 << level) as f32,
                    meshopt::SimplifyOptions::RegularizeLight
                        | meshopt::SimplifyOptions::Permissive,
                    guard.then_some(&mut error),
                );
                if !reduced.is_empty() && safe(&reduced, error) {
                    last = reduced;
                }
            }
            // Static fit only. Retry a stalled reduction from the original mesh
            // with a smaller normal penalty and a larger geometric tolerance.
            // Retain UV seams and reject collapses that lose an extremity.
            if fit && last.len() > target {
                let protected = seams.get_or_insert_with(|| seam_flags(&pos, uv));
                let retry = meshopt::simplify_with_attributes_and_locks_decoder(
                    idx,
                    &pos,
                    &attr,
                    &[0.01, 0.01, 0.01, 0.25, 0.25],
                    20,
                    protected,
                    target,
                    0.06,
                    meshopt::SimplifyOptions::Permissive
                        | meshopt::SimplifyOptions::RegularizeLight,
                    None,
                );
                if !retry.is_empty() && retry.len() < last.len() && !loses_extent(&pos, idx, &retry)
                {
                    last = retry;
                }
            }
            if matches!(
                mode,
                Reduction::Redistribute | Reduction::AdaptiveRedistribute
            ) && last.len() > target
            {
                // A hard lock at every chart junction can strand a large
                // number of triangles on otherwise planar surfaces. Prefer
                // those junctions, while allowing a bounded collapse.
                let mut priority = seams.get_or_insert_with(|| seam_flags(&pos, uv)).clone();
                relax_seams(&mut priority);
                let reduce = |flags: &[meshopt::SimplifyVertex]| {
                    reduce_preserving_folds(idx, &pos, &attr, flags, target, 0.015)
                };
                let mut retry = reduce(&priority);
                if mode == Reduction::AdaptiveRedistribute
                    && !retry.is_empty()
                    && retry.len() < last.len()
                    && loses_extent(&pos, idx, &retry)
                {
                    extent::lock_faces(idx, &pos, &mut priority);
                    retry = reduce(&priority);
                }
                if !retry.is_empty() && retry.len() < last.len() && !loses_extent(&pos, idx, &retry)
                {
                    last = retry;
                }
            }
        }
        result.push(meshopt::optimize_vertex_cache(&last, verts.len()));
    }
    result
}

#[test]
fn conservative_lods_ignore_subpacket_position_noise() {
    let mut verts = Vec::new();
    let mut uv = Vec::new();
    let mut idx = Vec::new();
    for y in 0..=12 {
        for x in 0..=12 {
            let u = x as f32 / 12.;
            let v = y as f32 / 12.;
            let h = (u - 0.5).powi(2) + (v - 0.5).powi(2);
            let [a, b, c] = [u, v, h].map(|p| (p * 16383.).round() / 16383.);
            verts.push([a, b, c, 0., 0., 1.]);
            uv.push([u, v]);
            if x > 0 && y > 0 {
                let i = verts.len() as u32 - 1;
                idx.extend([i - 14, i - 13, i, i - 14, i, i - 1]);
            }
        }
    }
    let mut perturbed = verts.clone();
    for (i, p) in perturbed.iter_mut().enumerate() {
        p[2] += if i % 2 == 0 { 1e-5 } else { -1e-5 };
    }
    assert_eq!(pack_rows(verts.iter()), pack_rows(perturbed.iter()));
    let levels = |rows: &[[f32; 6]]| optimize(&idx, rows, &uv, 288, 3, true, Reduction::Ordinary);
    let expected = levels(&verts);
    assert_eq!(
        expected[0],
        meshopt::optimize_vertex_cache(&idx, verts.len())
    );
    assert_eq!(expected[1].len(), 144 * 3);
    assert_eq!(expected[2].len(), 72 * 3);
    assert_eq!(levels(&perturbed), expected);
}

#[test]
fn packet_positions_preserve_split_vertices_without_new_welds() {
    let a = [0.1, 0., 0.];
    let b = [0.1, 1e-6, 0.];
    assert!(packet_positions(&[a, a]).is_some());
    assert!(packet_positions(&[a, b]).is_none());
}

// Collapsing a bevel can leave its normals on a much broader panel.
// Recompute only when retained corners disagree substantially with the
// reduced geometry. Keep split vertices distinct, including UV seams.
fn reduced_normals(rows: &mut [[f32; 6]], indices: &[u32]) {
    use glam::Vec3;
    let mut sums = vec![(Vec3::ZERO, 0.); rows.len()];
    let mut area = 0f64;
    let mut alignment = 0f64;
    for triangle in indices.chunks_exact(3) {
        let ids = [triangle[0], triangle[1], triangle[2]].map(|i| i as usize);
        // Use the surface the client actually receives.
        let [a, b, c] = ids.map(|i| (Vec3::from_slice(&rows[i]) * 16383.).round() / 16383.);
        let cross = (b - a).cross(c - a);
        let weight = cross.length();
        area += f64::from(weight);
        for i in ids {
            alignment += f64::from(cross.dot(Vec3::from_slice(&rows[i][3..])));
            // Squared face area suppresses the influence of narrow slivers.
            sums[i].0 += cross * weight;
            sums[i].1 += weight * weight;
        }
    }
    if alignment >= 0.9 * 3. * area {
        return;
    }
    for (row, (sum, total)) in rows.iter_mut().zip(sums) {
        if sum.length() > total * 1e-5
            && let Some(normal) = sum.try_normalize()
        {
            row[3..].copy_from_slice(&normal.to_array());
        }
    }
}

#[test]
fn reduced_normals_respect_splits_and_preserve_aligned_sources() {
    let a = [0., 0., 0., 1., 0., 0.];
    let b = [1., 0., 0., 1., 0., 0.];
    let c = [0., 1., 0., 1., 0., 0.];
    let mut rows = [a, b, c, a, b, c, a];
    reduced_normals(&mut rows, &[0, 1, 2, 3, 5, 4, 6, 6, 6]);
    assert_eq!(&rows[0][3..], &[0., 0., 1.]);
    assert_eq!(&rows[3][3..], &[0., 0., -1.]);
    assert_eq!(rows[6], a);
    rows[0][3..].copy_from_slice(&[0.28, 0., 0.96]);
    let before = rows;
    reduced_normals(&mut rows, &[0, 1, 2]);
    assert_eq!(rows, before);
    reduced_normals(&mut rows, &[0, 1, 2, 2, 1, 0]);
    assert_eq!(rows, before);
}

fn pack(verts: &[[f32; 6]], ids: &[usize]) -> String {
    pack_rows(ids.iter().map(|&id| &verts[id]))
}

fn pack_rows<'a>(rows: impl ExactSizeIterator<Item = &'a [f32; 6]>) -> String {
    let mut bytes = Vec::with_capacity(rows.len() * 12);
    for row in rows {
        for (i, x) in row.iter().enumerate() {
            let q = (x * if i < 3 { 16383. } else { 32767. }).round() as i16;
            bytes.extend(q.to_le_bytes());
        }
    }
    BASE64_STANDARD.encode(bytes)
}

// Inspect the final grid after all topology and position edits, before
// pooling builds material ranges. i64 keeps the i16 cross product exact.
fn prune_collapsed(parts: &mut Vec<Part>, issues: &mut Vec<Value>) -> Result<()> {
    for part in parts.iter_mut() {
        if part.keys.len() != 1 || part.skin.is_some() || part.cloth.is_some() {
            continue;
        }
        let packed = BASE64_STANDARD.decode(&part.poses[0])?;
        let point = |id: u32| {
            let row = &packed[id as usize * 12..];
            let at = |i: usize| i64::from(i16::from_le_bytes([row[i], row[i + 1]]));
            glam::I64Vec3::new(at(0), at(2), at(4))
        };
        for (lod, indices) in part.levels.iter_mut().enumerate() {
            let mut end = 0;
            for start in (0..indices.len()).step_by(3) {
                let a = point(indices[start]);
                let b = point(indices[start + 1]);
                let c = point(indices[start + 2]);
                if (b - a).cross(c - a) != glam::I64Vec3::ZERO {
                    if start != end {
                        indices.copy_within(start..start + 3, end);
                    }
                    end += 3;
                }
            }
            if end < indices.len() {
                if issues.len() < 1024 {
                    issues.push(json!({"code":"collapsed_after_packing","object":part.name,
                        "material":part.material,"lod":lod,"triangles":(indices.len()-end)/3}));
                }
                indices.truncate(end);
            }
        }
        // A part must have a drawable index buffer at every LOD.
        if let Some(mut fallback) = part.levels.iter().position(|l| !l.is_empty()) {
            for i in 0..part.levels.len() {
                if part.levels[i].is_empty() {
                    part.levels[i] = part.levels[fallback].clone();
                } else {
                    fallback = i;
                }
            }
            compact_static(part, packed);
        }
    }
    parts.retain(|p| !p.levels[0].is_empty());
    ensure!(
        !parts.is_empty(),
        "no usable triangles after position packing"
    );
    Ok(())
}

// Atlas edits and collapsed faces can orphan vertices. Keep the union of
// drawable LODs in original order and move UVs with their exact packed rows.
fn compact_static(part: &mut Part, mut packed: Vec<u8>) {
    let mut remap = vec![u32::MAX; part.uv.len()];
    for &index in part.levels.iter().flatten() {
        remap[index as usize] = 0;
    }
    let mut kept = 0;
    for (old, index) in remap.iter_mut().enumerate() {
        if *index != u32::MAX {
            *index = kept as u32;
            if old != kept {
                part.uv[kept] = part.uv[old];
                packed.copy_within(old * 12..old * 12 + 12, kept * 12);
            }
            kept += 1;
        }
    }
    if kept < part.uv.len() {
        part.uv.truncate(kept);
        part.poses[0] = BASE64_STANDARD.encode(&packed[..kept * 12]);
        for id in part.levels.iter_mut().flatten() {
            *id = remap[*id as usize];
        }
    }
}

// Rest positions can be far outside the animated bounds. Preserve their range.
#[derive(Clone, Serialize)]
struct PackedSkin {
    bind: String,
    #[serde(flatten)]
    joints: std::sync::Arc<PackedJoints>,
}

#[derive(Serialize)]
struct PackedJoints {
    max_error: f64,
    names: Box<serde_json::value::RawValue>,
    rest: Box<serde_json::value::RawValue>,
}

// Material and side splits change the vertex bindings, but every part of
// the object carries the same joint table. Encode it once in packet order.
fn skin_packer(s: &Skin) -> Result<impl Fn(&[usize]) -> PackedSkin + '_> {
    use serde_json::value::to_raw_value;
    // Match the f32-to-f64 promotion of the original json! packet exactly.
    let rest: Vec<_> = s.rest.iter().map(|row| row.map(f64::from)).collect();
    let joints = std::sync::Arc::new(PackedJoints {
        max_error: f64::from(s.max_error),
        names: to_raw_value(&s.names)?,
        rest: to_raw_value(&rest)?,
    });
    Ok(move |ids: &[usize]| PackedSkin {
        bind: pack_bind(s, ids),
        joints: joints.clone(),
    })
}

fn pack_bind(s: &Skin, ids: &[usize]) -> String {
    let mut bytes = Vec::with_capacity(ids.len() * 30);
    for &i in ids {
        let row = s.vertices[i];
        for x in &row[..3] {
            bytes.extend(x.to_le_bytes());
        }
        for x in &row[3..] {
            bytes.extend(((x * 32767.).round() as i16).to_le_bytes());
        }
        for link in 0..4 {
            let (idx, w) = s.weights[i].get(link).copied().unwrap_or_default();
            bytes.push(idx as u8);
            bytes.extend(((w * 65535.).round() as u16).to_le_bytes());
        }
    }
    BASE64_STANDARD.encode(bytes)
}

fn root(parent: &mut [usize], mut i: usize) -> usize {
    while parent[i] != i {
        parent[i] = parent[parent[i]];
        i = parent[i];
    }
    i
}

fn packed_vector(bytes: &[u8]) -> glam::Vec3 {
    let coord = |i: usize| i16::from_le_bytes([bytes[i], bytes[i + 1]]) as f32;
    glam::Vec3::new(coord(0), coord(2), coord(4))
}

fn position_key(p: [f32; 3]) -> [u32; 3] {
    p.map(|v| if v == 0. { 0 } else { v.to_bits() })
}

// Only shared vertex IDs guarantee coincidence throughout deformation.
// For static surfaces, weld opposite faces across UV and normal splits.
fn winding(tri: &[u32], vertices: &[[f32; 6]], deforming: bool) -> [[u32; 3]; 3] {
    let mut keys = [tri[0], tri[1], tri[2]].map(|i| {
        if deforming {
            return [i, 0, 0];
        }
        let p = vertices[i as usize];
        position_key([p[0], p[1], p[2]])
    });
    let start = if keys[1] < keys[0] && keys[1] < keys[2] {
        1
    } else if keys[2] < keys[0] {
        2
    } else {
        0
    };
    keys.rotate_left(start);
    keys
}

impl Tile {
    fn height(&self) -> usize {
        self.fit_height.unwrap_or(self.rect[2])
    }

    fn fits(&self, size: usize) -> bool {
        let [x, y, w] = self.rect;
        let h = self.height();
        w > 0 && w <= size && h > 0 && h <= size && x <= size - w && y <= size - h
    }

    fn small_outline(&self) -> bool {
        self.rect[2].max(self.height()) <= 32
    }
}

fn rect_uv(uv: [f32; 2], [x, y, w]: [usize; 3], h: usize, size: usize) -> [f32; 2] {
    std::array::from_fn(|axis| {
        let p = [x, y][axis] as f32 + uv[axis] * [w, h][axis] as f32;
        (p / size as f32 * 1e7).round() * 1e-7
    })
}

fn geometry(
    stage: &mut Stage,
    root: &Path,
    samples: Option<&[Vec<[f32; 6]>]>,
    budget: usize,
    lods: usize,
    policy: &Args,
    mode: Reduction,
) -> Result<(usize, Vec<Part>)> {
    let conservative = policy.conservative_lods;
    let fit = mode != Reduction::Ordinary;
    let adaptive = matches!(mode, Reduction::Adaptive | Reduction::AdaptiveRedistribute);
    let is_static = |obj: &Object| {
        stage.times.len() == 1 && !obj.mesh_collider && obj.skin.is_none() && obj.cloth.is_none()
    };
    // An extra outline must leave room for every other material batch,
    // including both sides when needed. Pooling is not guaranteed.
    let reserve_parts = adaptive && policy.resource_limits.is_some();
    let mut reserved = 0;
    let mut total = 0;
    for group in stage.objects.iter().flat_map(|o| &o.groups) {
        total += group.indices.len() / 3;
        if reserve_parts {
            reserved += if stage
                .tiles
                .get(group.material)
                .is_some_and(|t| t.double_sided)
            {
                2
            } else {
                1
            };
        }
    }
    ensure!(total > 0, "empty scene");
    // Dense small details can consume most of a proportional budget. For
    // static requests reserve a quarter by world-space surface area so large
    // low-density panels can retain their hard edges and material boundaries.
    // At extreme reductions neither a dense tiny prop nor a broad flat
    // surface should consume the budget for the whole assembly.
    let assembly = total / budget >= 64 && stage.objects.len() >= 8;
    let mut areas = samples
        .filter(|_| fit && budget < total && stage.objects.len() > 1)
        .map(|samples| {
            stage
                .objects
                .iter()
                .map(|obj| {
                    let verts = &samples[obj.samples[0][0]];
                    let pos = |i: u32| glam::Vec3::from_slice(&verts[i as usize]).as_dvec3();
                    obj.groups
                        .iter()
                        .flat_map(|g| g.indices.chunks_exact(3))
                        .map(|triangle| {
                            let a = pos(triangle[0]);
                            (pos(triangle[1]) - a).cross(pos(triangle[2]) - a).length()
                        })
                        .sum::<f64>()
                })
                .collect::<Vec<_>>()
        });
    if assembly && let Some(sizes) = &mut areas {
        let mut sorted: Vec<_> = sizes.iter().copied().filter(|v| *v > 0.).collect();
        sorted.sort_unstable_by(f64::total_cmp);
        if let Some(&median) = sorted.get(sorted.len() / 2) {
            for area in sizes {
                *area = area.min(4.5 * median);
            }
        }
    }
    let surface = areas.as_ref().map_or(0., |a| a.iter().sum::<f64>());
    // Transmissive and emissive patterns are especially sensitive to UV
    // drift. Reserve some surface-area budget for those, while preserving
    // the density share of assemblies made up of many untextured solids.
    let detail = |obj: &Object| stage.tiles[obj.groups[0].material].panel.is_some();
    let plain = |obj: &Object| stage.tiles[obj.groups[0].material].constant;
    let redistribute =
        !assembly && stage.tiles.iter().any(|tile| tile.panel.is_some()) && surface > 0.;
    let mut gloss_budget = gloss::SEARCH_LIMIT;
    let mut glass_budget = glazing::SEARCH_LIMIT;
    let coated = !assembly && surface > 0. && stage.tiles.iter().any(|tile| tile.glossy_coat > 0.);
    let weights = if (redistribute || coated)
        && let (Some(samples), Some(areas)) = (samples, &areas)
    {
        let weights: Vec<_> = stage
            .objects
            .iter()
            .zip(areas)
            .map(|(obj, a)| {
                let share = obj.groups[0].indices.len() as f64 / (3. * total as f64);
                let weight = 0.75 * share + 0.25 * a / surface;
                if !redistribute {
                    // Glossy reflections swing by twice the normal error.
                    // Mix squared sensitivities of 1 and 4, then distribute
                    // the fixed budget proportional to their RMS.
                    let gloss = f64::from(stage.tiles[obj.groups[0].material].glossy_coat);
                    return weight * (1. + 3. * gloss).sqrt();
                }
                let large = || {
                    let mut min = glam::Vec3::splat(f32::INFINITY);
                    let mut max = -min;
                    for v in &samples[obj.samples[0][0]] {
                        let p = glam::Vec3::from_slice(v);
                        min = min.min(p);
                        max = max.max(p);
                    }
                    (max - min).max_element() * stage.scale >= 3.
                };
                if detail(obj) {
                    weight * 1.5
                } else if plain(obj) || large() {
                    weight * 0.9
                } else {
                    0.2 * share + 0.6 * a / surface
                }
            })
            .collect();
        let sum: f64 = weights.iter().sum();
        Some((weights, sum))
    } else {
        None
    };
    // A one-sided matched shell can use a double-sided film at source
    // resolution. Spend only the saved faces on repeated relief.
    let shell = if redistribute && lods == 1 && stage.tiles.iter().any(|tile| tile.relief.is_some())
    {
        stage.objects.iter().enumerate().find_map(|(id, obj)| {
            let [group] = obj.groups.as_slice() else {
                return None;
            };
            let tile = &stage.tiles[group.material];
            let p = tile.panel.as_ref()?;
            if tile.double_sided || p.shelves.is_empty() || !is_static(obj) {
                return None;
            }
            let (weights, sum) = weights.as_ref()?;
            let allowed = (budget as f64 * weights[id] / sum) as usize;
            let faces = p.outer_faces(&samples?[obj.samples[0][0]], allowed)?;
            let spare = allowed - faces.len() / 3;
            Some((id, faces, spare))
        })
    } else {
        None
    };
    let mut parts = vec![];
    for (object_index, obj) in stage.objects.iter().enumerate() {
        let object_count: usize = obj.groups.iter().map(|g| g.indices.len() / 3).sum();
        let density = match &areas {
            Some(values) if surface > 0. && object_count > 0 => {
                let area = values[object_index] / surface * total as f64 / object_count as f64;
                if let Some((weights, sum)) = &weights {
                    weights[object_index] * total as f64 / (sum * object_count as f64)
                } else if assembly {
                    area
                } else {
                    0.75 + 0.25 * area
                }
            }
            _ => 1.,
        };
        ensure!(
            obj.samples.len() == stage.times.len()
                && !obj.uv.is_empty()
                && obj.uv.iter().flatten().all(|v| (0.0..=1.0).contains(v)),
            "invalid object stream"
        );
        let read = |i: usize| {
            if let Some(samples) = samples {
                let mut vertices = samples[obj.samples[i][0]].clone();
                for v in &mut vertices {
                    normalize_vertex(v, stage.center, stage.scale)?;
                }
                return Ok(vertices);
            }
            sample(
                root,
                obj.samples[i],
                obj.uv.len(),
                stage.center,
                stage.scale,
            )
        };
        let bind = read(0)?;
        if let Some(s) = &obj.skin {
            ensure!(
                s.vertices.len() == bind.len()
                    && s.weights.len() == bind.len()
                    && s.weights.iter().all(|row| (1..=4).contains(&row.len())
                        && row.iter().all(
                            |(i, w)| (1..=s.names.len()).contains(i) && (0.0..=1.0).contains(w)
                        )
                        && (row.iter().map(|p| p.1).sum::<f32>() - 1.).abs() < 1e-4)
                    && (0.0..=0.001).contains(&s.max_error),
                "invalid skin on {}",
                obj.name
            );
        }
        ensure!(
            !obj.mesh_collider || (obj.cloth.is_none() && obj.skin.is_none()),
            "invalid mesh collider"
        );
        ensure!(
            obj.self_distance
                .is_none_or(|d| obj.cloth.is_some() && d > 0. && d.is_finite()),
            "invalid cloth self distance on {}",
            obj.name
        );
        if let Some(c) = &obj.cloth {
            ensure!(
                obj.skin.is_none()
                    && c.len() == bind.len()
                    && c.iter().all(|p| (0.0..=1.0).contains(&p.1)),
                "invalid cloth"
            );
        }
        let animated = obj.samples.iter().any(|key| *key != obj.samples[0]);
        let deforming = animated || obj.skin.is_some() || obj.cloth.is_some();
        let mut collapsed = std::collections::HashSet::new();
        let mut sides = std::collections::HashSet::new();
        let two_sided = obj
            .groups
            .iter()
            .any(|g| stage.tiles.get(g.material).is_some_and(|t| t.double_sided));
        for g in &obj.groups {
            ensure!(
                g.indices.len().is_multiple_of(3)
                    && g.indices.iter().all(|&x| (x as usize) < bind.len()),
                "invalid face on {}",
                obj.name
            );
            if two_sided {
                sides.extend(
                    g.indices
                        .chunks_exact(3)
                        .map(|t| winding(t, &bind, deforming)),
                );
            }
            if animated {
                for tri in g.indices.chunks_exact(3) {
                    if raster::degenerate(&bind, tri) {
                        collapsed.insert([tri[0], tri[1], tri[2]]);
                    }
                }
            }
        }
        // Only re-read poses for objects with a collapsed first sample.
        // Stop as soon as every such triangle has opened.
        for i in 1..obj.samples.len() {
            if collapsed.is_empty() {
                break;
            }
            if obj.samples[i] != obj.samples[i - 1] {
                let pose = read(i)?;
                collapsed.retain(|tri| raster::degenerate(&pose, tri));
            }
        }
        let pack_skin = obj.skin.as_ref().map(skin_packer).transpose()?;
        let mut tracks = vec![];
        for group in &obj.groups {
            let idx = &group.indices;
            let tile = stage
                .tiles
                .get(group.material)
                .context("invalid material")?;
            ensure!(tile.fits(stage.size), "invalid atlas rectangle");
            let mut batches = [Vec::new(), Vec::new()];
            let mut opening = [Vec::new(), Vec::new()];
            for (i, tri) in idx.chunks_exact(3).enumerate() {
                let closed = raster::degenerate(&bind, tri);
                if closed && (!animated || collapsed.contains(tri)) {
                    if stage.issues.len() < 1024 {
                        stage.issues.push(json!({"code":"degenerate","object":obj.name,"material":tile.name,"source_triangle":i}));
                    }
                } else {
                    let mut double = tile.double_sided;
                    if double {
                        let [a, b, c] = winding(tri, &bind, deforming);
                        double = !sides.contains(&[a, c, b]);
                    }
                    let target = if closed { &mut opening } else { &mut batches };
                    target[usize::from(double)].extend_from_slice(tri)
                }
            }
            let paired = (batches[0].len() + opening[0].len()) / 3;
            if tile.double_sided && paired > 0 {
                stage.issues.push(json!({"code":"paired_faces","object":obj.name,"material":tile.name,"faces":paired}));
            }
            for (batch, good) in batches.into_iter().enumerate() {
                let opens = &opening[batch];
                let faces = (good.len() + opens.len()) / 3;
                if faces == 0 {
                    continue;
                }
                // Allocate proportional budgets. Small components keep a minimum silhouette.
                let goal = ((density * budget as f64 * faces as f64 / total as f64) as usize)
                    .max(16)
                    .min(faces)
                    .saturating_sub(opens.len() / 3)
                    .max(1);
                let simplified = (fit && lods == 1 && tile.constant)
                    .then(|| components::reduce(&good, &bind, goal))
                    .flatten();
                let proxy = simplified.is_some();
                let (mut levels, adjusted) = match simplified {
                    Some((indices, vertices)) => {
                        stage.issues.push(json!({"code":"component_proxies","object":obj.name,"source_triangles":good.len()/3,"triangles":indices.len()/3}));
                        (vec![indices], Some(vertices))
                    }
                    None if let Some((id, faces, _)) = &shell
                        && *id == object_index =>
                    {
                        stage
                            .issues
                            .push(json!({"code":"paired_sheet","object":obj.name}));
                        (vec![faces.clone()], None)
                    }
                    None if let Some(indices) = tile
                        .panel
                        .as_ref()
                        .filter(|_| good.len() == idx.len() && lods == 1)
                        .and_then(|p| p.reduce(goal)) =>
                    {
                        (vec![indices], None)
                    }
                    None if redistribute
                        && !tile.constant
                        && tile.panel.is_none()
                        && lods == 1
                        && adaptive
                        && let Some(indices) = rail_trim(&good, &bind, &obj.uv, goal) =>
                    {
                        (vec![indices], None)
                    }
                    None if good.is_empty() => (vec![vec![]; lods], None),
                    None => (
                        optimize(&good, &bind, &obj.uv, goal, lods, conservative, mode),
                        None,
                    ),
                };
                // A bind-pose simplifier can weld vertices that separate later.
                for level in &mut levels {
                    level.extend_from_slice(opens);
                }
                let sheet = shell.as_ref().is_some_and(|(i, _, _)| *i == object_index);
                if let Some((_, _, spare)) = &shell
                    && let Some(plan) = &tile.relief
                    && let Some(refined) = plan.refine(&good, &bind, &obj.uv, &levels[0], *spare)
                {
                    levels[0] = refined;
                    stage
                        .issues
                        .push(json!({"code":"retained_relief","object":obj.name}));
                }
                let mut anchored = false;
                if adaptive
                    && !redistribute
                    && lods == 1
                    && batch == 1
                    && !tile.constant
                    && tile.panel.is_none()
                    && tile.strips.is_none()
                    && tile.relief.is_none()
                    && is_static(obj)
                    && levels[0].len() <= goal * 3
                    && let Some(improved) = crossbars::refine(&good, &bind, &obj.uv, &levels[0])
                {
                    levels[0] = improved;
                    anchored = true;
                    stage.issues.push(json!({"code":"crossbar_geometry","object":obj.name,"material":group.material}));
                }
                if adaptive
                    && !anchored
                    && !redistribute
                    && lods == 1
                    && !tile.constant
                    && tile.panel.is_none()
                    && is_static(obj)
                    && let Some(improved) = attachments::refine(
                        &good,
                        &bind,
                        &obj.uv,
                        &levels[0],
                        goal,
                        mode == Reduction::AdaptiveRedistribute,
                        tile.strips
                            .as_ref()
                            .map(|plan| plan.retained(object_index, bind.len()))
                            .as_deref(),
                    )
                {
                    levels[0] = improved;
                    anchored = true;
                    stage
                        .issues
                        .push(json!({"code":"attachment_anchors","object":obj.name}));
                }
                if adaptive
                    && lods == 1
                    && !anchored
                    && !tile.constant
                    && tile.panel.is_none()
                    && tile.strips.is_none()
                    && tile.relief.is_none()
                    && tile.small_outline()
                    && policy
                        .resource_limits
                        .as_ref()
                        .is_none_or(|l| !l.exceeds_parts(reserved + 1))
                    && is_static(obj)
                    && let Some(part) = fittings::split(
                        &good,
                        &bind,
                        &obj.uv,
                        &mut levels[0],
                        group.material,
                        &obj.name,
                    )
                {
                    stage.issues.push(json!({"code":"fitting_outlines","object":obj.name,"components":part.uv.len()/5}));
                    reserved += 1;
                    tracks.push((part, vec![]));
                }
                let mut remap = vec![u32::MAX; bind.len()];
                let mut ids = vec![];
                for id in levels.iter_mut().flatten() {
                    let old = *id as usize;
                    if remap[old] == u32::MAX {
                        remap[old] = ids.len() as u32;
                        ids.push(old);
                    }
                    *id = remap[old];
                }
                // Keep source UVs for a direct fit until its atlas has been chosen.
                let mut uv = ids
                    .iter()
                    .map(|&i| {
                        let point = if let Some(plan) = &tile.relief {
                            plan.packed(i)
                        } else {
                            tile.panel.as_ref().map_or(obj.uv[i], |p| p.packed(i))
                        };
                        if fit {
                            point
                        } else {
                            rect_uv(point, tile.rect, tile.height(), stage.size)
                        }
                    })
                    .collect();
                let pose = if fit
                    && !sheet
                    && !proxy
                    && lods == 1
                    && levels[0].len() <= 3 * 6000
                    && levels[0].len() < good.len()
                {
                    let mut rows: Vec<_> = ids.iter().map(|&i| bind[i]).collect();
                    reduced_normals(&mut rows, &levels[0]);
                    // Shared atlas rectangles cannot receive per-material
                    // normal maps. Preserve the authored field on the mesh
                    // instead, with the same bounded search as clearcoat.
                    let shared_chart = adaptive
                        && tile.double_sided
                        && !tile.constant
                        && stage
                            .tiles
                            .iter()
                            .filter(|t| t.rect == tile.rect)
                            .nth(1)
                            .is_some();
                    if (shared_chart || (coated && (tile.glossy_coat > 0. || tile.clear_sheet)))
                        && !redistribute
                        && !anchored
                        && is_static(obj)
                        && let Some(n) = gloss::fit_bounded(
                            &bind,
                            &good,
                            &mut rows,
                            &levels[0],
                            &mut gloss_budget,
                        )
                    {
                        stage.issues.push(
                            json!({"code":"glossy_normal_transfer","object":obj.name,"vertices":n}),
                        );
                    }
                    if adaptive
                        && tile.clear_sheet
                        && tile.constant
                        && is_static(obj)
                        && let Some(n) = glazing::fit(
                            &bind,
                            &good,
                            &mut rows,
                            &mut levels[0],
                            &mut uv,
                            &mut glass_budget,
                        )
                    {
                        stage
                            .issues
                            .push(json!({"code":"glazing_normals","object":obj.name,"vertices":n}));
                    }
                    if let Some(plan) = &tile.relief {
                        for (row, &i) in rows.iter_mut().zip(&ids) {
                            if plan.protected(i) {
                                row[3..].copy_from_slice(&bind[i][3..]);
                            }
                        }
                    }
                    // Coarse spokes can inherit the normal of a flat cap.
                    // Retain some authored curvature on anchored meshes while
                    // keeping the actual reduced surface dominant.
                    if anchored {
                        for (row, &id) in rows.iter_mut().zip(&ids) {
                            let normal = glam::Vec3::from_slice(&row[3..]);
                            let original = glam::Vec3::from_slice(&bind[id][3..]);
                            if normal != original
                                && let Some(n) = normal.lerp(original, 0.375).try_normalize()
                            {
                                row[3..].copy_from_slice(&n.to_array());
                            }
                        }
                    }
                    if !tile.constant
                        && tile.panel.is_none()
                        && tile.relief.is_none()
                        && is_static(obj)
                    {
                        let count = charts::repair(
                            &mut rows,
                            &mut levels[0],
                            &mut uv,
                            &ids,
                            &bind,
                            &good,
                            &obj.uv,
                        );
                        if count > 0 {
                            stage.issues.push(json!({"code":"reprojected_uv","object":obj.name,"triangles":count}));
                        }
                    }
                    pack_rows(rows.iter())
                } else {
                    pack(adjusted.as_deref().unwrap_or(&bind), &ids)
                };
                if let Some(plan) = &tile.strips {
                    plan.remap(object_index, &mut uv, &ids, &levels[0]);
                }
                let part = Part {
                    ranges: vec![],
                    mesh_collider: obj.mesh_collider,
                    self_distance: obj.self_distance,
                    skin: pack_skin.as_ref().map(|pack| pack(&ids)),
                    cloth: obj
                        .cloth
                        .as_ref()
                        .map(|c| ids.iter().map(|&i| c[i]).collect()),
                    double_sided: sheet || proxy || batch == 1,
                    name: obj.name.clone(),
                    material: group.material,
                    uv,
                    levels,
                    poses: vec![pose],
                    keys: vec![1],
                };
                tracks.push((part, ids));
            }
        }
        // Blender writes separate files even for held poses. Only reuse a
        // validated sample from this packing pass, never the processed bind.
        let mut previous = None;
        for i in 1..stage.times.len() {
            let pose = if obj.samples[i] == obj.samples[i - 1] {
                None
            } else if samples.is_some() {
                Some(read(i)?)
            } else {
                let data = sample_bytes(root, obj.samples[i], obj.uv.len())?;
                if previous.as_ref() == Some(&data) {
                    None
                } else {
                    let pose = decode_sample(&data, stage.center, stage.scale)?;
                    previous = (data.capacity() <= 2 * 1024 * 1024).then_some(data);
                    Some(pose)
                }
            };
            for (part, ids) in &mut tracks {
                if let Some(pose) = &pose {
                    let data = pack(pose, ids);
                    if part.poses.last() != Some(&data) {
                        part.poses.push(data);
                    }
                }
                part.keys.push(part.poses.len());
            }
        }
        parts.extend(tracks.into_iter().map(|p| p.0));
    }
    ensure!(!parts.is_empty(), "no usable triangles");
    Ok((total, parts))
}

pub(crate) fn digest_file(path: &Path) -> Result<String> {
    digest_stream(Sha256::new(), fs::File::open(path)?)
}

fn digest_stream(mut sha: Sha256, mut file: impl std::io::Read) -> Result<String> {
    let mut buf = vec![0; 128 * 1024];
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        sha.update(&buf[..n]);
    }
    Ok(hex(&sha.finalize()))
}

// One serial request stream per JSONL worker. Retain the process only after
// Blender confirms the entire batch. Never retry a partially written batch.
#[derive(Default)]
pub struct Blender(Option<std::process::Child>);

impl Blender {
    fn export(&mut self, request: &Path, mut log: fs::File) -> Result<()> {
        use std::{
            io::{BufRead, BufReader, Write},
            process::Stdio,
        };
        if self.0.is_none() {
            self.0 = Some(
                blender_command()?
                    .arg("--stream")
                    .stdin(Stdio::piped())
                    .stdout(Stdio::piped())
                    .spawn()
                    .context(BLENDER_LAUNCH)?,
            );
        }
        let mut session = std::mem::take(self);
        let child = session.0.as_mut().unwrap();
        let input = child.stdin.as_mut().unwrap();
        writeln!(
            input,
            "{}",
            serde_json::to_string(&std::path::absolute(request)?)?
        )?;
        input.flush()?;
        let mut out = BufReader::new(child.stdout.as_mut().unwrap());
        let mut line = Vec::new();
        loop {
            line.clear();
            ensure!(
                out.read_until(b'\n', &mut line)? != 0,
                "Blender exited during extraction"
            );
            if line.trim_ascii() == b"BRC_BATCH_COMPLETE" {
                break;
            }
            log.write_all(&line)?;
        }
        *self = session;
        Ok(())
    }
}

impl Drop for Blender {
    fn drop(&mut self) {
        if let Some(mut child) = self.0.take() {
            drop(child.stdin.take());
            if let Some(mut out) = child.stdout.take() {
                let _ = std::io::copy(&mut out, &mut std::io::sink());
            }
            let _ = child.wait();
        }
    }
}

pub struct Extracted {
    retained: Vec<blend::Snapshot>,
    digests: Vec<String>,
    jobs: Vec<(Args, std::path::PathBuf, std::path::PathBuf)>,
    ms: u128,
}

// External batches use one new or retained Blender process. Only explicit
// profiles share evaluation. Each job writes a stage in an exclusive directory.
pub fn extract_batch(
    jobs: Vec<Args>,
    start: Instant,
    blender: Option<&mut Blender>,
    shared: bool,
) -> Result<Extracted> {
    ensure!(
        (1..=crate::agent::MAX_BLENDER).contains(&jobs.len()),
        "expected one to eight Blender jobs"
    );
    let mut requests = vec![];
    let mut prepared = vec![];
    let mut targets = vec![];
    let mut ranges = vec![];
    for mut job in jobs {
        let input = job.input.take().context("missing input")?;
        let Options { size, times, .. } = batch_options(&job, &input)?;
        let dir = output_dir(job.name.clone())?;
        let stage = dir.join("stage");
        fs::create_dir(&stage)?;
        requests.push(json!([
            std::path::absolute(&input)?,
            std::path::absolute(&stage)?,
            times,
            size,
            job.clip
        ]));
        if job.direct_blend {
            targets.push((stage, size));
            ranges.push(times);
        }
        prepared.push((job, input, dir));
    }
    let root = prepared[0].2.join("stage");
    let request = root.join("batch.json");
    let payload = if prepared[0].0.fit_search {
        let format = prepared[0].0.fit_format;
        json!({"profiles":requests,"fit_search":true,"fit_glb":format != Format::Module,
            "prefer_glb":format == Format::Auto})
    } else if shared {
        json!({"profiles":requests})
    } else {
        Value::Array(requests)
    };
    fs::write(&request, serde_json::to_vec(&payload)?)?;
    if prepared[0].0.direct_blend {
        let width = if shared { prepared.len() } else { 1 };
        let mut retained = vec![];
        let mut digests = Vec::with_capacity(prepared.len());
        for (index, outputs) in targets.chunks(width).enumerate() {
            let first = index * width;
            let input = &prepared[first].1;
            let (snapshots, digest) = blend::export(
                input,
                std::mem::take(&mut ranges[first]),
                outputs,
            )
            .context(
                "direct .blend import failed, retry without direct_blend for Blender evaluation",
            )?;
            retained.extend(snapshots);
            digests.extend(std::iter::repeat_n(digest, outputs.len()));
        }
        return Ok(Extracted {
            retained,
            digests,
            jobs: prepared,
            ms: start.elapsed().as_millis(),
        });
    }
    let log = fs::File::create(root.join("blender.log"))?;
    let failure = || {
        use std::io::{Read, Seek, SeekFrom};
        let path = root.join("blender.log");
        let generic = format!("Blender batch failed, see {}", path.display());
        if prepared[0].0.fit_format != Format::Module
            && let Ok(mut log) = fs::File::open(&path)
        {
            let mut end = Vec::new();
            let offset = log.metadata().map_or(0, |m| m.len().saturating_sub(8192));
            if log.seek(SeekFrom::Start(offset)).is_ok()
                && log.take(8192).read_to_end(&mut end).is_ok()
                && let Some(reason) = String::from_utf8_lossy(&end)
                    .lines()
                    .rev()
                    .find_map(|line| line.strip_prefix("ValueError: Static GLB "))
            {
                return format!("Static GLB {reason}. {generic}");
            }
        }
        generic
    };
    if let Some(worker) = blender {
        worker.export(&request, log).with_context(failure)?;
    } else {
        let status = blender_command()?
            .arg("--batch")
            .arg(std::path::absolute(request)?)
            .stdout(log.try_clone()?)
            .stderr(log)
            .status()
            .context(BLENDER_LAUNCH)?;
        ensure!(status.success(), "{}", failure());
    }
    Ok(Extracted {
        retained: vec![],
        digests: vec![],
        jobs: prepared,
        ms: start.elapsed().as_millis(),
    })
}

pub fn compile_batch(batch: Extracted) -> Result<Vec<Value>> {
    let Extracted {
        retained,
        digests,
        jobs: prepared,
        ms: batch_extract_ms,
    } = batch;
    // At most two live stages, including on long batches. Preserve request
    // order and join the sibling even when one conversion fails.
    let compile = |(job, input, dir): (Args, std::path::PathBuf, std::path::PathBuf),
                   (snapshot, digest)| {
        compile_scene(
            job,
            &input,
            Prepared::Blender(dir, batch_extract_ms, snapshot, digest),
        )
    };
    let mut results = Vec::with_capacity(prepared.len());
    let mut retained = retained.into_iter();
    let mut digests = digests.into_iter();
    let mut next = || (retained.next(), digests.next());
    let mut iter = prepared.into_iter();
    while let Some(a) = iter.next() {
        if let Some(b) = iter.next() {
            let (first, second) = (next(), next());
            let (left, right) = rayon::join(|| compile(a, first), || compile(b, second));
            results.push(left?);
            results.push(right?);
        } else {
            results.push(compile(a, next())?);
        }
    }
    Ok(results)
}

pub fn convert(args: Args, input: &Path) -> Result<Value> {
    compile_scene(args, input, Prepared::File)
}

enum Prepared {
    File,
    Verdict(Box<direct::Source>),
    Blender(
        std::path::PathBuf,
        u128,
        Option<blend::Snapshot>,
        Option<String>,
    ),
    Direct(std::path::PathBuf, Box<direct::Source>, Instant),
}

// Map each explicit direct_glbs job to its source decode. Preserve pair
// boundaries, including two independent jobs for a mismatched pair.
pub fn decode_sources(jobs: &[Args]) -> Vec<usize> {
    let path = |i: usize| jobs[i].input.as_deref().map(Path::as_os_str);
    let mut sources: Vec<_> = (0..jobs.len()).collect();
    for i in (0..jobs.len()).step_by(2) {
        let pair = i + 1 < jobs.len();
        if pair && path(i) != path(i + 1) {
            continue;
        }
        if i >= 2 && sources[i - 1] == sources[i - 2] && path(i) == path(i - 1) {
            sources[i] = sources[i - 1];
        }
        if pair {
            sources[i + 1] = sources[i];
        }
    }
    sources
}

pub struct Decoded {
    source: Box<direct::Source>,
    start: Instant,
}
fn decode_pair(pair: &[Args], shared: Option<Box<direct::Source>>) -> Result<Decoded> {
    let start = Instant::now();
    let input = pair[0].input.as_deref().context("missing GLB input")?;
    let smallest = options(&pair[0], input)?
        .size
        .min(options(&pair[1], input)?.size);
    let source = if let Some(source) = shared {
        source.scene.check_size(smallest)?;
        source
    } else {
        Box::new(direct::decode(input, smallest)?)
    };
    Ok(Decoded { source, start })
}

fn prepare_next(pair: &[Args], shared: Option<Box<direct::Source>>) -> Result<Decoded> {
    for job in pair {
        let name = job.name.as_ref().context("missing run name")?;
        ensure!(
            !Path::new("runs").join(name).try_exists()?,
            "use a fresh run name"
        );
    }
    decode_pair(pair, shared)
}

// Only a finished job can start the next decode. The second finisher must
// never wait for the first, since image decoding can itself use Rayon.
// No files for the next pair are created until both jobs have succeeded.
pub fn direct_pair(
    group: &mut [Args],
    ready: Option<Decoded>,
    next: Option<&[Args]>,
    reuse: bool,
) -> Result<([Value; 2], Option<Decoded>)> {
    let left = output_dir(group[0].name.take())?;
    let right = output_dir(group[1].name.take())?;
    let Decoded { source, start } = match ready {
        Some(d) => d,
        None => decode_pair(group, None)?,
    };
    // Keep one immutable source across matching pairs. Texture and geometry
    // buffers are shared, while each job builds its own atlas and outputs.
    let retained = reuse.then(|| source.clone());
    let other = source.clone();
    let first = std::mem::take(&mut group[0]);
    let second = std::mem::take(&mut group[1]);
    use std::sync::atomic::{AtomicBool, Ordering};
    let claimed = AtomicBool::new(false);
    let compile = |mut job: Args, dir, source| -> Result<_> {
        let input = job.input.take().context("missing GLB input")?;
        let report = compile_scene(job, &input, Prepared::Direct(dir, source, start))?;
        let next_source = if retained.is_none()
            && let Some(pair) = next
            && !claimed.swap(true, Ordering::Relaxed)
        {
            Some(prepare_next(pair, None))
        } else {
            None
        };
        Ok((report, next_source))
    };
    // While keeping decoded textures alive for more profiles, avoid
    // overlapping two full-size raster buffers. Each render still uses
    // parallel bands. Always finish both jobs, even if the first fails.
    let (a, b) = if reuse && !first.module_only && !second.module_only {
        (compile(first, left, source), compile(second, right, other))
    } else {
        rayon::join(
            || compile(first, left, source),
            || compile(second, right, other),
        )
    };
    let (a, left_next) = a?;
    let (b, right_next) = b?;
    // Both current errors take priority over a speculative decode error.
    let ready = match (retained, next) {
        (Some(source), Some(pair)) => Some(prepare_next(pair, Some(source))?),
        (Some(source), None) => Some(Decoded {
            source,
            start: Instant::now(),
        }),
        (None, _) => left_next.or(right_next).transpose()?,
    };
    Ok(([a, b], ready))
}

// An odd trailing job still claims its name before checking atlas size,
// just as an independent conversion would.
pub fn direct_last(mut job: Args, ready: Decoded) -> Result<Value> {
    let input = job.input.take().context("missing GLB input")?;
    let dir = output_dir(job.name.take())?;
    compile_scene(
        job,
        &input,
        Prepared::Direct(dir, ready.source, ready.start),
    )
}

struct Options {
    times: Vec<i32>,
    dynamic: bool,
    ext: String,
    size: usize,
    budget: usize,
    lods: usize,
}

fn options(args: &Args, input: &Path) -> Result<Options> {
    ensure!(
        args.verdict_only == args.scene_views.is_some(),
        "scene verdict_only requires scene_views and vice versa"
    );
    if let Some(limits) = &args.resource_limits {
        ensure!(
            args.module_only && !limits.empty(),
            "resource_limits requires module_only and at least one limit"
        );
    }
    let dynamic = args.mobile || args.relightable;
    ensure!(
        !dynamic || !(args.fit_studio_lighting || args.bake_lighting),
        "dynamic lighting requires unlit PBR material inputs"
    );
    ensure!(
        !(args.fit_studio_lighting && (args.bake_lighting || args.native_materials_only)),
        "choose one material mode"
    );
    ensure!(
        !(args.native_materials_only && args.bake_lighting),
        "native materials cannot use baked lighting"
    );
    let ext = input
        .extension()
        .unwrap_or_default()
        .to_string_lossy()
        .to_lowercase();
    ensure!(
        matches!(ext.as_str(), "glb" | "gltf" | "blend" | "brcstage") && args.albedo.is_none(),
        "expected Blender, glTF or GLB input without --albedo"
    );
    let size = args
        .atlas_size
        .unwrap_or(if args.mobile { 256 } else { 512 });
    ensure!(
        !args.fit_studio_lighting || size <= 512,
        "lighting fit supports up to 512px"
    );
    let budget = args
        .budget
        .unwrap_or(if args.mobile { 6000 } else { 18000 });
    let lods = args.lods.unwrap_or(if args.mobile { 1 } else { 3 });
    let mobile_max = if args.fit_search { 16000 } else { 6000 };
    ensure!(
        !args.mobile || (size <= 256 && budget <= mobile_max && lods == 1),
        "mobile requires at most 256px, {mobile_max} target triangles and one level"
    );
    ensure!(
        size.is_power_of_two()
            && (32..=1024).contains(&size)
            && (1..=5).contains(&lods)
            && (16..=2_000_000).contains(&budget),
        "invalid atlas, LOD count or budget"
    );
    ensure!(
        !args.module_only || args.reference.is_none(),
        "module-only cannot score references"
    );
    ensure!(
        !args.blender_atlas || args.direct_glb,
        "blender_atlas requires direct_glb"
    );
    ensure!(
        !args.direct_glb
            || (ext == "glb"
                && args.frames.is_none()
                && args.clip.is_none()
                && !args.fit_studio_lighting
                && !args.bake_lighting),
        "direct import requires a static GLB without baking"
    );
    ensure!(
        !args.direct_blend
            || (ext == "blend"
                && args.clip.is_none()
                && !args.bake_lighting
                && !args.fit_studio_lighting),
        "direct .blend import requires a Blender scene without clip selection or baking"
    );
    if ext == "brcstage" {
        ensure!(
            args.frames.is_none()
                && args.clip.is_none()
                && args.atlas_size.is_none()
                && !args.fit_studio_lighting
                && !args.bake_lighting,
            "stage already sampled"
        );
    }
    if let Some(fps) = args.fps {
        ensure!(
            ext == "blend" && fps.is_finite() && fps > 0.,
            "fps requires a positive finite native rate and a .blend input"
        );
    }
    let times = frames(args.frames.as_deref())?;
    ensure!(
        !(args.bake_lighting || args.fit_studio_lighting) || times.len() <= 1,
        "combined lighting requires one sample"
    );
    if let Some(views) = &args.scene_views {
        ensure!(
            (args.direct_blend || args.direct_glb || ext == "brcstage")
                && !args.module_only
                && args.reference.is_none(),
            "scene_views requires direct_glb, direct_blend or a stage, without reference or module_only"
        );
        let count = (ext != "brcstage").then_some(times.len().max(1));
        views.validate(count, lods)?;
    }
    Ok(Options {
        times,
        dynamic,
        ext,
        size,
        budget,
        lods,
    })
}

fn include_import_flags(args: &Args, row: &mut Value) {
    if args.blender_atlas {
        row["blender_atlas"] = true.into();
    }
    if args.conservative_lods {
        row["conservative_lods"] = true.into();
    }
}

pub(super) fn plan(args: &Args, input: &Path) -> Result<Value> {
    let opts = options(args, input)?;
    let stage = opts.ext == "brcstage";
    let route = if stage {
        "stage"
    } else if args.direct_blend {
        "direct_blend"
    } else if args.direct_glb {
        "direct_glb"
    } else {
        "blender"
    };
    let mut plan = json!({
        "route":route,"module_only":args.module_only,"mobile":args.mobile,
        "dynamic":opts.dynamic,"reference":args.reference.is_some(),
        "budget":opts.budget,"lods":opts.lods,"atlas_size":(!stage).then_some(opts.size),
        "requested_frames":args.frames
    });
    if args.fit_format != Format::Module {
        plan["format"] = json!(args.fit_format);
        plan["module_only"] = false.into();
    }
    if let Some(fps) = args.fps {
        plan["expected_native_fps"] = json!(fps);
    }
    include_import_flags(args, &mut plan);
    if let Some(views) = &args.scene_views {
        plan["scene_views"] = views.preflight()?;
    }
    Ok(plan)
}

// Validate the entire mixed request before either side claims output paths.
pub fn check_batch_job(args: &Args) -> Result<()> {
    batch_options(args, args.input.as_deref().context("missing input")?).map(drop)
}

fn batch_options(args: &Args, input: &Path) -> Result<Options> {
    let opts = options(args, input)?;
    if !args.direct_glb && !args.verdict_only {
        ensure!(
            !args.bake_lighting && !args.fit_studio_lighting && !args.native_materials_only,
            "expected PBR Blender batch"
        );
    }
    Ok(opts)
}

pub(super) fn verdicts(jobs: Vec<Args>, recover: bool, fail_fast: bool) -> Result<Vec<Value>> {
    let total = jobs.len();
    let mut completed = Vec::with_capacity(total);
    let mut jobs = jobs.into_iter().enumerate().peekable();
    let mut second = None;
    while let Some((index, mut job)) = jobs.next() {
        let input = job.input.take().context("missing scene")?;
        let name = job.name.clone().context("missing scene name")?;
        let run = || -> Result<_> {
            // Share only the immutable source of an adjacent pair. Never
            // decode the next file or check its atlas before its turn.
            let prepared = if let Some(source) = second.take() {
                Prepared::Verdict(source)
            } else if job.direct_glb
                && jobs.peek().is_some_and(|(_, next)| {
                    next.direct_glb
                        && next.input.as_deref().map(Path::as_os_str) == Some(input.as_os_str())
                })
            {
                let source = Box::new(direct::decode(&input, options(&job, &input)?.size)?);
                second = Some(source.clone());
                Prepared::Verdict(source)
            } else {
                Prepared::File
            };
            compile_scene(job, &input, prepared)
        };
        match run() {
            Ok(report) => {
                let stop = fail_fast && report["gate_passed"] == false;
                completed.push(report);
                if stop {
                    break;
                }
            }
            Err(error) if recover => {
                return Err(error.context(crate::agent::Interrupted {
                    index,
                    input,
                    name,
                    total,
                    completed,
                }));
            }
            Err(error) => return Err(error.context(format!("job {index} ({})", input.display()))),
        }
    }
    Ok(completed)
}

fn compile_scene(args: Args, input: &Path, prepared: Prepared) -> Result<Value> {
    compile_profile(
        &args,
        input,
        prepared,
        &mut search::Scratch::default(),
        None,
    )
}

fn compile_profile(
    args: &Args,
    input: &Path,
    prepared: Prepared,
    scratch: &mut search::Scratch,
    fit_scene: Option<&direct::Scene>,
) -> Result<Value> {
    let start = Instant::now();
    let Options {
        times,
        dynamic,
        ext,
        size,
        budget,
        lods,
    } = options(args, input)?;
    let mut native = None;
    let mut pattern = None;
    let mut surface = None;
    let mut source_digest = None;
    let mut external_images = Vec::new();
    let (output, batch_extract_ms, decoded, start) = match prepared {
        Prepared::File if args.verdict_only => (None, None, None, start),
        Prepared::Verdict(source) => (None, None, Some(source), start),
        Prepared::File => (Some(output_dir(args.name.clone())?), None, None, start),
        Prepared::Blender(dir, ms, import, digest) => {
            source_digest = digest;
            native = import.map(blend::Snapshot::decode).transpose()?;
            (Some(dir), Some(ms), None, start)
        }
        Prepared::Direct(dir, source, started) => (Some(dir), None, Some(source), started),
    };
    let extracted = batch_extract_ms.is_some();
    let path = if ext == "brcstage" {
        input.to_owned()
    } else {
        let d = args
            .fit_stage
            .clone()
            .or_else(|| output.as_ref().map(|dir| dir.join("stage")));
        if args.direct_glb {
            let source = match decoded {
                Some(source) => *source,
                None => direct::decode(input, size)?,
            };
            source_digest = Some(source.sha256);
            external_images = source.external_images;
            if args.fit_search && args.fit_adaptive {
                pattern = direct::pattern::Plan::detect(&source.scene);
                if size == 256 && !args.fit_baseline && pattern.is_none() {
                    surface = Some(direct::surface::Filter::new(&source.scene));
                }
            }
            let import = source.scene.paint_with_layout(
                size,
                args.blender_atlas,
                scratch.atlases.remove(&size),
                args.fit_search && !args.fit_baseline,
                args.fit_adaptive,
            )?;
            if !args.module_only
                && let Some(d) = &d
            {
                import.save(d)?
            }
            native = Some(import);
        } else if args.verdict_only {
            let (import, digest) = blend::in_memory(input, times, size)?;
            native = Some(import);
            source_digest = Some(digest);
        } else if !extracted {
            source_digest = extract(
                args,
                input,
                d.as_deref().context("missing stage directory")?,
                size,
                times,
            )?;
        }
        d.map_or_else(|| input.to_owned(), |d| d.join("scene.brcstage"))
    };
    let root = path.parent().unwrap();
    let (mut stage, samples, mut direct_atlas) = if let Some(d) = native {
        (d.stage, Some(d.samples), Some(d.atlas))
    } else {
        let data = fs::read(&path)?;
        if ext == "brcstage" {
            source_digest = Some(hash(&data));
        }
        (serde_json::from_slice(&data)?, None, None)
    };
    if dynamic {
        ensure!(
            stage.probes.is_empty()
                && !stage
                    .issues
                    .iter()
                    .any(|i| i["code"] == "static_combined" || i["code"] == "studio_light_fit"),
            "cannot relight baked stages"
        );
        ensure!(
            !stage
                .issues
                .iter()
                .any(|i| i["code"] == "unsupported_object" && i["kind"] == "LIGHT"),
            "re-extract source to include lights"
        );
        ensure!(stage.lamps.len() <= 256, "too many lamps");
        let mut names = std::collections::HashSet::new();
        for lamp in &stage.lamps {
            ensure!(
                matches!(lamp.kind.as_str(), "SUN" | "POINT" | "SPOT" | "AREA")
                    && lamp.keys.len() == stage.times.len()
                    && !lamp.name.is_empty()
                    && names.insert(&lamp.name)
                    && lamp.keys.iter().all(LampKey::valid),
                "invalid light {}",
                lamp.name
            );
        }
    } else if !stage.lamps.is_empty() {
        stage
            .issues
            .push(json!({"code":"ignored_lights","count":stage.lamps.len()}));
    }
    if args.native_materials_only {
        let audit = stage
            .material_audit
            .as_ref()
            .context("missing material audit, re-extract source")?;
        ensure!(
            audit.is_empty() && stage.probes.is_empty(),
            "native materials required, unsupported: {}",
            audit.join(", ")
        );
    }
    for o in &stage.obstacles {
        ensure!(
            matches!(o.shape.as_str(), "sphere" | "box")
                && (o.keys.len() == 1 || o.keys.len() == stage.times.len())
                && o.keys.iter().all(|k| k[7..].iter().all(|x| *x > 0.)
                    && (k[3..7].iter().map(|q| q * q).sum::<f32>() - 1.).abs() < 1e-3),
            "invalid collider {}",
            o.name
        );
    }
    let size = stage.size;
    ensure!(
        !args.mobile || size <= 256,
        "mobile requires a stage extracted at 256px or smaller"
    );
    ensure!(
        (32..=1024).contains(&size)
            && !stage.times.is_empty()
            && stage.times.len() <= 600
            && stage.times.windows(2).all(|p| p[1] > p[0])
            && stage.fps > 0.
            && stage.colliders.iter().all(|sphere| sphere[3] > 0.)
            && stage.scale > 0.
            && stage.particles.len() == stage.times.len(),
        "invalid stage"
    );
    if let Some(expected) = args.fps {
        ensure!(
            (stage.fps - expected).abs() <= expected * 1e-6,
            "native FPS is {}, expected {expected}. Export preserves Blender timing. Omit --fps to accept the source rate",
            stage.fps
        );
    }
    validate_bones(&stage)?;
    let extraction_ms = start.elapsed().as_millis();
    if !args.module_only
        && let Some(dir) = &output
    {
        fs::create_dir(dir.join("model"))?;
    }
    let reusable = &mut scratch.geometry;
    let static_fit = args.fit_search
        && !args.fit_baseline
        && (args.direct_glb
            || (args.fit_stage.is_some()
                && stage.times.len() == 1
                && stage
                    .objects
                    .iter()
                    .all(|obj| obj.skin.is_none() && obj.cloth.is_none() && !obj.mesh_collider)));
    // Both direct and grouped Blender fit jobs share one geometry evaluation.
    // Blender export() computes tracks before painting any atlas. The map is
    // scoped to that single export. Standalone stage replays never enter it.
    // Outline eligibility depends on the packed resolution.
    let reusable_geometry = static_fit
        && !stage.tiles.iter().any(|t| {
            t.strips.is_some()
                || t.panel.is_some()
                || (args.fit_adaptive && !t.constant && t.small_outline())
        });
    let structure = fit_scene
        .and_then(|s| s.structure.as_ref())
        .filter(|_| static_fit);
    let (source, mut parts, layout) = if reusable_geometry
        && let Some(saved) = reusable.get(&budget)
    {
        stage.issues.extend_from_slice(&saved.issues);
        (saved.source, saved.parts.clone(), saved.layout.clone())
    } else {
        let existing_issues = stage.issues.len();
        let reduce = |stage: &mut Stage, target, mode| {
            if let Some(graph) = structure {
                let (source, parts, layout) = graph.reduce(
                    stage,
                    samples.as_deref().context("missing GLB samples")?,
                    target,
                    mode,
                )?;
                Ok((source, parts, Some(layout)))
            } else {
                geometry(stage, root, samples.as_deref(), target, lods, args, mode)
                    .map(|(s, p)| (s, p, None))
            }
        };
        let mode = if !static_fit {
            Reduction::Ordinary
        } else if args.fit_adaptive {
            Reduction::Adaptive
        } else {
            Reduction::Fit
        };
        let (source, mut parts, mut layout) = reduce(&mut stage, budget, mode)?;
        // Per-group floors and indivisible edge collapses can leave a small
        // overshoot. Redistribute it before the planner halves the target.
        // Always use the original geometry. A stalled part can't force retries
        // indefinitely, even when its topology makes a collapse impossible.
        if static_fit {
            let retry = if args.fit_adaptive {
                Reduction::AdaptiveRedistribute
            } else {
                Reduction::Redistribute
            };
            let count = |parts: &[Part]| parts.iter().map(|p| p.levels[0].len() / 3).sum::<usize>();
            let initial = count(&parts);
            let mut target = budget;
            let mut actual = initial;
            for attempt in 0..4 {
                if actual <= budget {
                    break;
                }
                let release = attempt == 0 && actual > budget + budget / 50 && source < 32 * budget;
                let adjusted = if release {
                    target
                } else {
                    (target * budget / actual)
                        .saturating_sub(parts.len() * 2)
                        .max(16)
                };
                if !release && adjusted >= target {
                    break;
                }
                target = adjusted;
                drop(parts);
                stage.issues.truncate(existing_issues);
                (_, parts, layout) = reduce(&mut stage, target, retry)?;
                let next = count(&parts);
                if next >= actual && !release {
                    break;
                }
                actual = next;
            }
            if initial > budget {
                stage
                    .issues
                    .push(json!({"code":"redistributed_budget","initial":initial,"target":target}));
            }
        }
        // Adjacent policies often repeat the same geometric targets.
        // Avoid retaining unbounded data or duplicating user-provided issue text.
        if reusable_geometry && search::small(&parts, &stage.issues[existing_issues..]) {
            if reusable.len() >= 3 {
                reusable.pop_first();
            }
            reusable.insert(
                budget,
                search::Geometry {
                    layout: layout.clone(),
                    source,
                    parts: parts.clone(),
                    issues: stage.issues[existing_issues..].to_vec(),
                },
            );
        }
        (source, parts, layout)
    };
    // Bake only on the final reduced topology. Never feed an already baked
    // normal map back into a subsequent fit with another triangle budget.
    let mut sheet_alpha = false;
    if static_fit && let Some(atlas) = direct_atlas.as_mut() {
        for part in &parts {
            let tile = &stage.tiles[part.material];
            if tile.panel.is_none() || tile.double_sided || !part.double_sided {
                continue;
            }
            let [x, y, w] = tile.rect;
            let h = tile.height();
            sheet_alpha = true;
            for j in y - 2..y + h + 2 {
                for i in x - 2..x + w + 2 {
                    let a = &mut atlas[10 * (j * stage.size + i) + 3];
                    *a = panels::sheet_alpha(*a);
                }
            }
        }
    }
    let repeated =
        if static_fit && let (Some(filter), Some(atlas)) = (surface, direct_atlas.as_mut()) {
            filter.apply(&mut stage, &mut parts, atlas, budget)
        } else if let (Some(plan), Some(atlas)) = (pattern, direct_atlas.as_mut()) {
            plan.apply(&mut stage, &mut parts, atlas, static_fit)
        } else {
            false
        };
    let mut baked = false;
    if static_fit
        && !repeated
        && args.fit_bake_normals
        && let (Some(samples), Some(atlas)) = (samples.as_deref(), direct_atlas.as_mut())
    {
        baked = normal_bake::apply(&mut stage, &parts, samples, atlas)?;
    }
    if static_fit {
        for part in &mut parts {
            let tile = stage.tiles.get(part.material).context("invalid fit tile")?;
            ensure!(tile.fits(size), "invalid fit rectangle");
            for uv in &mut part.uv {
                *uv = rect_uv(*uv, tile.rect, tile.height(), size);
            }
        }
    }
    let hollow = static_fit
        && !baked
        && !repeated
        && args.fit_adaptive
        && direct_atlas
            .as_mut()
            .is_some_and(|atlas| hollow::apply(&mut stage, &mut parts, atlas));
    drop(samples);
    // A structured export uses the same topology in local coordinates.
    // Reject any loss on the preview grid, even if the issue list was full.
    let index_count = |parts: &[Part]| parts.iter().map(|p| p.levels[0].len()).sum::<usize>();
    let before = structure.map(|_| index_count(&parts));
    prune_collapsed(&mut parts, &mut stage.issues)?;
    if let Some(before) = before {
        ensure!(
            parts.len() == stage.objects.len() && index_count(&parts) == before,
            "preserve_structure cannot keep a primitive that collapses on the packet grid"
        );
    }
    if args.fit_compact_uv {
        // Score the same coordinates we ship. At 256 px the maximum shift
        // per axis is about 0.0013 texels.
        for value in parts.iter_mut().flat_map(|p| p.uv.iter_mut().flatten()) {
            *value = ((f64::from(*value) * 100_000.).round() / 100_000.) as f32;
        }
        stage.issues.push(json!({"code":"compact_uv","decimals":5}));
    }
    let (mut atlas, lighting) = if let Some(atlas) = direct_atlas {
        (atlas, None)
    } else if stage.probes.is_empty() {
        (fs::read(root.join("atlas.bin"))?, None)
    } else {
        lighting::fit(&stage, root)?
    };
    ensure!(atlas.len() == size * size * 10, "invalid atlas");
    if !args.fit_baseline && scratch.delivery.glb() {
        scratch
            .delivery
            .check_stage(&stage, &atlas, args.direct_glb, static_fit)?;
    }
    let export = !args.fit_baseline && scratch.delivery.glb();
    // Even ten independent EditableMeshes can exhaust a client's allocation
    // budget. Combine compatible opaque pieces before measuring the fit.
    if static_fit && structure.is_none() && parts.len() > 1 {
        let before = parts.len();
        let opaque = stage
            .tiles
            .iter()
            .map(|t| {
                let [x, y, w] = t.rect;
                (y..y + t.height()).all(|v| {
                    atlas[(v * size + x) * 10..(v * size + x + w) * 10]
                        .chunks_exact(10)
                        .all(|texel| texel[3] == 255)
                })
            })
            .collect::<Vec<_>>();
        let pool = args
            .resource_limits
            .as_ref()
            .is_some_and(|limits| limits.exceeds_parts(before));
        if pool {
            search::cluster(&mut parts, &opaque)?;
        }
        parts = search::merge_static(parts, &opaque, pool);
        if parts.len() < before {
            stage
                .issues
                .push(json!({"code":"merged_static_parts","before":before,"after":parts.len()}));
        }
    }
    for (id, x, y, z, r) in stage.particles.iter_mut().flatten() {
        for (i, v) in [x, y, z].into_iter().enumerate() {
            *v = (*v - stage.center[i]) * stage.scale;
        }
        *r *= stage.scale;
        ensure!(!id.is_empty() && *r >= 0., "invalid particle");
    }
    let counts: Vec<usize> = (0..lods)
        .map(|l| parts.iter().map(|p| p.levels[l].len() / 3).sum())
        .collect();
    if counts[0] > budget {
        stage
            .issues
            .push(json!({"code":"budget_limited","requested":budget,"actual":counts[0]}));
    }
    let lamps = if dynamic { stage.lamps.len() } else { 0 };
    let profile = if args.mobile {
        "mobile"
    } else if dynamic {
        "relightable"
    } else if lighting.is_some() {
        "studio_fit"
    } else if stage.issues.iter().any(|i| i["code"] == "static_combined") {
        "baked"
    } else {
        "pbr"
    };
    if let Some(views) = &args.scene_views {
        let (results, passed) = raster::score(
            views,
            &stage,
            &parts,
            &atlas,
            scratch.camera.get_or_init(raster::camera),
            None,
            false,
        )?;
        let mut report = json!({"name":args.name,"verdict_only":true,"scored":true,
            "source_sha256":source_digest.context("missing scene identity")?,
            "views":results,"gate_passed":passed,"limits":{"iou":raster::IOU,"color":raster::COLOR},
            "profile":profile,"direct_glb":args.direct_glb,"direct_blend":args.direct_blend,
            "blender_atlas":args.blender_atlas,"conservative_lods":args.conservative_lods,
            "triangles":counts,"frames":stage.times,"issues":stage.issues,
            "material_blockers":stage.material_audit});
        if !external_images.is_empty() {
            report["external_images"] = Value::Array(external_images);
        }
        return Ok(report);
    }
    let dir = output.context("missing scene output")?;
    let model = dir.join("model");
    if args.fit_baseline {
        let (image, mask) = raster::lit(
            &stage,
            &parts,
            &atlas,
            scratch.camera.get_or_init(raster::camera),
            scratch.strip,
        )?;
        let path = dir.join("first-lit.png");
        scratch.control_mask = mask;
        let png = image.encode()?;
        fs::write(&path, &png)?;
        let texture: usize = CHANNELS
            .iter()
            .map(|(_, c)| map_size(&atlas, size, false, *c).pow(2) * 4)
            .sum();
        let report = json!({"reference":path,"source_triangles":source,"triangles":counts[0],
            "atlas_size":size,"texture_rgba_bytes":texture,"rgb_sha256":hash(image.data.as_flattened())});
        if args.direct_glb {
            scratch.control = Some((report.clone(), png));
        }
        return Ok(report);
    }
    let mut fit_score = Value::Null;
    let mut resources = args
        .resource_limits
        .as_ref()
        .map(|limits| resources::Report::geometry(limits, &parts, &counts));
    let write = || -> Result<_> {
        if resources.as_ref().is_some_and(|r| !r.passed) {
            return Ok(None);
        }
        // Inspect only the five map sizes before allocating RGBA or Base64.
        // Reuse the scan when the module fits the caller's policy.
        let planned = resources
            .as_ref()
            .map(|_| CHANNELS.map(|(_, c)| map_size(&atlas, size, lighting.is_some(), c)));
        let mut omitted = 0;
        if let (Some(r), Some(sizes)) = (&mut resources, planned) {
            let bytes = sizes.map(|s| s * s * 4);
            if !r.texture(bytes.iter().sum::<usize>() as u64) {
                return Ok(None);
            }
            // Standard padded Base64 needs no JSON or CDATA escaping.
            // If the payload alone is too large, serialize only the envelope
            // and add the exact payload lengths, including per-map padding.
            let encoded = bytes.iter().map(|n| n.div_ceil(3) * 4).sum();
            // A GLB needs the exact packet cost, never its Base64 maps.
            if export || r.payload_exhausts_limit(encoded) {
                omitted = encoded;
            }
        }
        let maps = if omitted > 0 {
            let sizes = planned.unwrap();
            CHANNELS
                .into_iter()
                .zip(sizes)
                .filter(|(_, s)| *s != 0)
                .map(|((name, _), size)| {
                    (
                        name,
                        MapData {
                            size,
                            rgba: String::new(),
                        },
                    )
                })
                .collect()
        } else {
            maps(
                (!args.module_only).then_some(model.as_path()),
                &atlas,
                size,
                lighting.is_some(),
                planned,
            )?
        };
        let texture_bytes: u64 = maps.values().map(|map| (map.size as u64).pow(2) * 4).sum();
        let data = finish_packet(
            serde_json::to_string(&Bundle {
                rig: dynamic.then_some(stage.lamps.as_slice()),
                mobile: args.mobile,
                obstacles: &stage.obstacles,
                colliders: &stage.colliders,
                version: 1,
                times: &stage.times,
                fps: stage.fps,
                parts: &parts,
                tiles: &stage.tiles,
                bones: &stage.bones,
                center: stage.center,
                scale: stage.scale,
                particles: &stage.particles,
            })?,
            maps,
            lighting,
        )?;
        if resources
            .as_mut()
            .is_some_and(|r| !r.packet(data.len() + omitted))
        {
            return Ok(None);
        }
        ensure!(
            export || omitted == 0,
            "cannot publish a size-only measurement"
        );
        // A fit pack can produce identical packets at different budgets. Only
        // compare against prior passes from this exact GLB and generated control.
        // Supplied references always run their own render and comparison.
        let mut packet_digest = None;
        if let Some(path) = &args.fit_reference {
            let reuse = static_fit
                && !export
                && args.direct_glb
                && scratch.automatic
                && !args.fit_coverage
                && !scratch.multi_angle;
            let prior = if reuse && let Some((previous, score)) = scratch.passes.get(&size) {
                let key = hash(data.as_bytes());
                let matched = previous == &key;
                packet_digest = Some(key);
                matched.then_some(score)
            } else {
                None
            };
            if let Some(saved) = prior {
                fit_score = saved.clone();
                fit_score["reference"] = json!(path);
            } else {
                let views = Views([(views::View::Pose(0), path.clone())].into());
                let (mut results, pass) = raster::score(
                    &views,
                    &stage,
                    &parts,
                    &atlas,
                    scratch.camera.get_or_init(raster::camera),
                    if scratch.automatic {
                        scratch
                            .control_image
                            .as_ref()
                            .map(|img| (img, scratch.control_mask.as_slice(), args.fit_coverage))
                    } else {
                        None
                    },
                    scratch.strip,
                )?;
                fit_score = results["1"].take();
                if !pass {
                    return Ok(None);
                }
                if scratch.multi_angle {
                    let checks = scratch
                        .angles
                        .as_ref()
                        .context("missing GLB angle controls")?
                        .check(&parts, &atlas, size)?;
                    let passed = checks["passed"] == true;
                    fit_score["multi_angle"] = checks;
                    if !passed {
                        fit_score["passed"] = false.into();
                        return Ok(None);
                    }
                }
                if reuse {
                    let key = packet_digest.get_or_insert_with(|| hash(data.as_bytes()));
                    scratch
                        .passes
                        .insert(size, (key.clone(), fit_score.clone()));
                }
            }
        }
        if !args.module_only {
            fs::write(model.join("1.json"), &data)?;
        }
        let packet_bytes = data.len() + omitted;
        let fixture = source_digest
            .clone()
            .map_or_else(|| digest_file(input), Ok)?;
        if export {
            return Ok(Some((texture_bytes, packet_bytes, None, fixture)));
        }
        let digest = packet_digest.unwrap_or_else(|| hash(data.as_bytes()));
        let key = format!("model/1-{digest}");
        if !args.module_only {
            studio::scene_preview(
                &dir,
                &format!("local runtimeOnly=false\n{PLAYER}"),
                &digest,
                data.as_bytes(),
            )?;
            let scores = json!({"backend":"preview","frames":{"model/1":{"packet":digest,"fixture":fixture}}});
            fs::write(dir.join("scores.json"), serde_json::to_vec(&scores)?)?;
        }
        if scratch.packed.is_some() {
            scratch.packed = Some(data);
        } else {
            studio::game_module(
                &dir,
                &format!("local runtimeOnly=true\n{PLAYER}"),
                &digest,
                data.as_bytes(),
            )?;
        }
        Ok(Some((texture_bytes, packet_bytes, Some(key), fixture)))
    };
    let inspect = || -> Result<_> {
        if args.module_only {
            Ok(Value::Null)
        } else {
            raster::inspect(&model, &stage, &parts, &atlas, args.reference.as_deref())
        }
    };
    let (outputs, preview) =
        if (args.direct_glb || args.direct_blend || extracted) && !args.module_only {
            rayon::join(write, inspect)
        } else {
            (write(), inspect())
        };
    let outputs = outputs?;
    let visual_risks = (args.fit_search && outputs.is_some())
        .then(|| risk::assess(&stage, &parts, &atlas, fit_scene));
    if static_fit
        && !(export && outputs.is_some())
        && args.direct_glb
        && !sheet_alpha
        && !repeated
        && !baked
        && !hollow
        && matches!(size, 32 | 64 | 128 | 256)
    {
        scratch.atlases.insert(size, std::mem::take(&mut atlas));
    }
    let comparison = if fit_score.is_null() {
        preview?
    } else {
        fit_score
    };
    let mesh_colliders = stage.objects.iter().filter(|o| o.mesh_collider).count();
    let moving_meshes = parts
        .iter()
        .filter(|p| p.mesh_collider && p.poses.len() > 1)
        .map(|p| &p.name)
        .collect::<std::collections::HashSet<_>>()
        .len();
    let mut report = json!({"evidence":dir,"source_triangles":source,
        "module_only":args.module_only,"direct_glb":args.direct_glb,
        "skinned_parts":parts.iter().filter(|p|p.skin.is_some()).count(),
        "light_probes":stage.probes.len(),
        "profile":profile,"lamps":lamps,
        "material_blockers":stage.material_audit,
        "mesh_colliders":mesh_colliders,
        "cloth_parts":parts.iter().filter(|p|p.cloth.is_some()).count(),"colliders":stage.obstacles.len().max(stage.colliders.len())+mesh_colliders,
        "moving_colliders":stage.obstacles.iter().filter(|o|o.keys.len()>1).count()+moving_meshes,
        "self_collision_parts":parts.iter().filter(|p|p.self_distance.is_some()).count(),
        "triangles":counts,"parts":parts.len(),"materials":stage.tiles.len(),"frames":stage.times,"clips":stage.clips,
        "bones":stage.bones.as_object().map(|b|b.len()),"particles":stage.particles.iter().map(Vec::len).collect::<Vec<_>>(),
        "batch_extract_ms":batch_extract_ms,
        "extract_ms":extraction_ms,
        "issues":stage.issues,"comparison":comparison,"gate_passed":comparison["passed"]});
    if let Some(risks) = visual_risks {
        report["visual_risks"] = Value::Array(risks);
    }
    include_import_flags(args, &mut report);
    if let Some((texture_bytes, packet_bytes, key, fixture)) = outputs {
        if let Some(key) = key {
            if scratch.packed.is_none() {
                report["game_module"] = json!(dir.join("Scene.rbxmx"));
            }
            report["studio_key"] = key.into();
        } else {
            let unit = stage.meters_per_unit.unwrap_or(1.);
            scratch.glb = Some(search::Export {
                layout,
                parts,
                atlas,
                size,
                center: stage.center.map(|c| c * unit),
                scale: stage.scale / unit,
                basis: stage.basis,
            });
        }
        report["source_sha256"] = fixture.into();
        report["packet_bytes"] = packet_bytes.into();
        report["texture_rgba_bytes"] = texture_bytes.into();
    } else {
        report["source_sha256"] = source_digest.map_or_else(|| digest_file(input), Ok)?.into();
    }
    if export {
        report["format"] = json!("glb");
        report["module_only"] = false.into();
    } else if let Some(reason) = &scratch.delivery.reason {
        report["format"] = json!("module");
        report["format_reason"] = json!(reason);
    }
    if !external_images.is_empty() {
        report["external_images"] = Value::Array(external_images);
    }
    if let Some(resources) = resources {
        report["resources"] = json!(resources);
    }
    if args.direct_blend {
        report["direct_blend"] = json!(true);
    }
    report["elapsed_ms"] = json!(start.elapsed().as_millis());
    fs::write(
        dir.join("manifest.json"),
        serde_json::to_vec_pretty(&report)?,
    )?;
    Ok(report)
}

#[cfg(test)]
fn test_glb(scene: &Value, binary: &[u8]) -> Vec<u8> {
    assert!(binary.len().is_multiple_of(4));
    let mut doc = serde_json::to_vec(scene).unwrap();
    doc.resize(doc.len().next_multiple_of(4), b' ');
    let mut out = b"glTF\x02\0\0\0".to_vec();
    out.extend(((28 + binary.len() + doc.len()) as u32).to_le_bytes());
    out.extend((doc.len() as u32).to_le_bytes());
    out.extend(b"JSON");
    out.extend(doc);
    out.extend((binary.len() as u32).to_le_bytes());
    out.extend(b"BIN\0");
    out.extend_from_slice(binary);
    out
}

#[cfg(test)]
struct TestDir(std::path::PathBuf);

#[cfg(test)]
impl Drop for TestDir {
    fn drop(&mut self) {
        if let Err(error) = fs::remove_dir_all(&self.0) {
            eprintln!("Failed to clean up {}: {error}", self.0.display());
        }
    }
}

#[test]
fn prepared_glb_keeps_the_decoded_source_identity() -> Result<()> {
    let dir = TestDir(output_dir(None)?);
    let input = dir.0.join("scene.glb");
    let vertices = [[0f32, 0., 0.], [1., 0., 0.], [0., 1., 0.]];
    let binary: Vec<_> = vertices
        .into_iter()
        .chain([[0., 0., 1.]; 3])
        .flatten()
        .flat_map(f32::to_le_bytes)
        .collect();
    let scene = json!({
        "asset":{"version":"2.0"}, "scenes":[{"nodes":[0]}], "nodes":[{"mesh":0}],
        "meshes":[{"primitives":[{"attributes":{"POSITION":0,"NORMAL":1}}]}],
        "buffers":[{"byteLength":binary.len()}],
        "bufferViews":[{"buffer":0,"byteLength":36},{"buffer":0,"byteOffset":36,"byteLength":36}],
        "accessors":[
            {"bufferView":0,"componentType":5126,"count":3,"type":"VEC3","min":[0,0,0],"max":[1,1,0]},
            {"bufferView":1,"componentType":5126,"count":3,"type":"VEC3"}
        ]
    });
    let bytes = test_glb(&scene, &binary);
    fs::write(&input, &bytes)?;
    let source = Box::new(direct::decode(&input, 32)?);
    fs::write(&input, b"replaced after decode")?;
    let args = Args {
        direct_glb: true,
        module_only: true,
        atlas_size: Some(32),
        ..Args::default()
    };
    let row = compile_scene(
        args,
        &input,
        Prepared::Direct(dir.0.clone(), source, Instant::now()),
    )?;
    assert_eq!(row["source_sha256"], hash(&bytes));
    Ok(())
}

#[test]
fn rejects_bad_ranges() {
    assert_eq!(frames(Some("0:5:2")).unwrap(), [0, 2, 4]);
    for s in ["1:0", "0:600", "1:3:0", "-2147483648:2147483647", "0:1:2:3"] {
        assert!(frames(Some(s)).is_err())
    }
}

#[test]
fn cdata_survives_unicode_and_markup() {
    let text = "]]> 🧵 łódź";
    let data = ascii_json(serde_json::to_string(text).unwrap());
    assert!(data.is_ascii() && !data.contains("]]>"));
    assert_eq!(serde_json::from_str::<String>(&data).unwrap(), text);
}

#[test]
fn rectangular_atlas_uses_each_axis_and_checks_both_edges() {
    let mut stage = triangle_stage(&[0, 1, 2], 3, 1);
    let tile = &mut stage.tiles[0];
    tile.rect = [8, 16, 24];
    tile.fit_height = Some(16);
    assert!(tile.fits(32));
    assert_eq!(rect_uv([1., 0.5], tile.rect, tile.height(), 32), [1., 0.75]);
    tile.fit_height = Some(17);
    assert!(!tile.fits(32));
}

#[test]
fn lamp_rejects_shear_even_with_near_unit_determinant() {
    let mut key = LampKey {
        frame: [1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0.],
        color: [1.; 3],
        brightness: 1.,
        range: 1.,
        angle: 90.,
        size: [1.; 2],
    };
    assert!(key.valid());
    key.frame[1] = 0.01;
    key.frame[5] = 0.99995;
    assert!(!key.valid());
}

#[cfg(test)]
fn triangle_stage(indices: &[u32], count: usize, frames: usize) -> Stage {
    serde_json::from_value(json!({
        "size":32, "tiles":[{"name":"base", "rect":[2,2,28], "double_sided":true}],
        "objects":[{"name":"mesh", "uv":vec![[0.,0.];count],
            "groups":[{"material":0,"indices":indices}],
            "samples":(0..frames).map(|i| [i,0]).collect::<Vec<_>>()}],
        "issues":[],"center":[0,0,0],"scale":1,"times":(0..frames).collect::<Vec<_>>(),
        "fps":24,"bones":{},"particles":vec![Vec::<Particle>::new();frames],"clips":[]
    }))
    .unwrap()
}

#[test]
fn split_skin_shares_joints_and_preserves_packet_bytes() {
    let skin = Skin {
        names: vec!["Łódź/🦊 ]]> \"\\".into(), "root".into()],
        rest: vec![[0.1234567; 12], [-0.; 12]],
        vertices: vec![[0.; 6], [1.; 6]],
        weights: vec![vec![(1, 1.)], vec![(2, 1.)]],
        max_error: 0.000123,
    };
    let pack = skin_packer(&skin).unwrap();
    let parts = [pack(&[0]), pack(&[1])];
    assert!(std::sync::Arc::ptr_eq(&parts[0].joints, &parts[1].joints));
    assert_ne!(parts[0].bind, parts[1].bind);
    for (i, part) in parts.iter().enumerate() {
        let expected = json!({
            "bind": pack_bind(&skin, &[i]), "max_error": skin.max_error,
            "names": skin.names, "rest": skin.rest,
        });
        assert_eq!(serde_json::to_string(part).unwrap(), expected.to_string());
    }
}

#[test]
fn joint_tracks_and_native_skin_hierarchy() {
    let mut stage = triangle_stage(&[0, 1, 2], 3, 2);
    let scaled = [2., 0., 0., 0., 0., 3., 0., 0., 0., 0., 1., 0.];
    stage.bones = json!({"a":{"parent":"b","poses":[scaled]}});
    assert!(validate_bones(&stage).is_err());
    stage.bones["a"]["poses"] = json!([scaled, scaled]);
    validate_bones(&stage).unwrap();
    let skin = Skin {
        names: vec!["a".into()],
        rest: vec![scaled],
        vertices: vec![],
        weights: vec![],
        max_error: 0.,
    };
    std::sync::Arc::make_mut(&mut stage.objects)[0].skin = Some(skin.clone());
    validate_bones(&stage).unwrap(); // b is outside this skin.
    stage.bones["a"]["poses"][1] = json!(vec![0.; 12]);
    assert!(validate_bones(&stage).is_err());
    stage.bones["a"]["poses"][1] = json!(scaled);
    stage.bones["b"] = json!({"parent":"a","poses":[scaled,scaled]});
    for (names, rest) in [
        (vec!["a".into()], vec![[0.; 12]]),
        (vec!["a".into(), "missing".into()], vec![scaled; 2]),
        (vec!["a".into(), "a".into()], vec![scaled; 2]),
        (vec!["a".into(), "b".into()], vec![scaled; 2]),
    ] {
        std::sync::Arc::make_mut(&mut stage.objects)[0].skin = Some(Skin {
            names,
            rest,
            ..skin.clone()
        });
        assert!(validate_bones(&stage).is_err());
    }
}

#[test]
fn held_sample_files_preserve_motion_and_validate_late_changes() -> Result<()> {
    let dir = TestDir(output_dir(None)?);
    let mut stage = triangle_stage(&[0, 1, 2], 3, 5);
    let write = |i, nz| {
        let vertices = [
            [0f32, 0., 0., 0., 0., 1.],
            [1., 0., 0., 0., 0., 1.],
            [0., 1., 0., 0., 0., nz],
        ];
        let bytes: Vec<_> = vertices
            .into_iter()
            .flatten()
            .flat_map(f32::to_le_bytes)
            .collect();
        fs::write(dir.0.join(format!("{i}-0.bin")), bytes)
    };
    for (i, nz) in [1., 0.5, 0.5, 0.5, 1.].into_iter().enumerate() {
        write(i, nz)?;
    }
    let mut compile = || {
        geometry(
            &mut stage,
            &dir.0,
            None,
            16,
            1,
            &Args::default(),
            Reduction::Ordinary,
        )
    };
    let (_, parts) = compile()?;
    assert_eq!(parts[0].keys, [1, 2, 2, 2, 3]);
    assert_eq!(parts[0].poses[0], parts[0].poses[2]);
    write(4, f32::NAN)?;
    assert!(matches!(compile(), Err(e) if e.to_string() == "invalid normalized vertex"));
    Ok(())
}

#[test]
fn opening_faces_survive_and_separating_faces_remain_double_sided() -> Result<()> {
    let a = [0., 0., 0., 0., 0., 1.];
    let b = [1., 0., 0., 0., 0., 1.];
    let c = [0., 1., 0., 0., 0., 1.];
    let d = [0., 1., 1., 0., 0., 1.];
    let mut stage = triangle_stage(&[0, 1, 2, 0, 1, 3], 4, 2);
    let samples = [vec![a, b, a, a], vec![a, b, c, a]];
    let (source, mut parts) = geometry(
        &mut stage,
        Path::new("."),
        Some(&samples),
        16,
        3,
        &Args::default(),
        Reduction::Ordinary,
    )?;
    prune_collapsed(&mut parts, &mut stage.issues)?;
    assert_eq!(source, 2);
    assert_eq!(parts[0].levels, vec![vec![0, 1, 2]; 3]);
    assert_eq!(
        parts[0].poses,
        [pack(&samples[0], &[0, 1, 2]), pack(&samples[1], &[0, 1, 2])]
    );
    assert_eq!(stage.issues[0]["source_triangle"], 1);
    let samples = [vec![a, b, c, c], vec![a, b, c, d]];
    for (other, double) in [(3, true), (2, false)] {
        let mut stage = triangle_stage(&[0, 1, 2, 0, other, 1], 4, 2);
        let (_, parts) = geometry(
            &mut stage,
            Path::new("."),
            Some(&samples),
            16,
            1,
            &Args::default(),
            Reduction::Ordinary,
        )?;
        assert_eq!(parts.len(), 1);
        assert_eq!(parts[0].double_sided, double);
    }
    Ok(())
}

#[test]
fn packed_area_and_orphan_self_collision() -> Result<()> {
    let samples = [vec![
        [0., 0., 0., 0., 0., 1.],
        [1., 0., 0., 0., 0., 1.],
        [0., 0.00001, 0., 0., 0., 1.],
        [0., 1., 0., 0., 0., 1.],
    ]];
    let compile = |stage: &mut Stage| {
        geometry(
            stage,
            Path::new("."),
            Some(&samples),
            16,
            1,
            &Args::default(),
            Reduction::Ordinary,
        )
    };
    let mut stage = triangle_stage(&[0, 1, 2, 0, 1, 3], 4, 1);
    let (source, mut parts) = compile(&mut stage)?;
    parts[0].uv = vec![[0., 0.], [1., 0.], [0., 0.1], [0., 1.]];
    let mut multi = parts.clone();
    // LOD 1 still uses vertex 2 even after LOD 0 loses its first face.
    multi[0].levels.push(vec![2, 1, 3]);
    multi[0].levels.push(vec![0, 1, 2]);
    let pose = multi[0].poses.clone();
    // A previous topology edit may already have removed the thin face.
    let mut edited = parts.clone();
    edited[0].levels[0].drain(..3);
    prune_collapsed(&mut edited, &mut vec![])?;
    prune_collapsed(&mut multi, &mut vec![])?;
    assert_eq!(
        multi[0].levels,
        [vec![0, 1, 3], vec![2, 1, 3], vec![2, 1, 3]]
    );
    assert_eq!(multi[0].poses, pose);
    assert_eq!(multi[0].uv, parts[0].uv);
    prune_collapsed(&mut parts, &mut stage.issues)?;
    assert_eq!(source, 2);
    assert_eq!(parts[0].levels, [vec![0, 1, 2]]);
    assert_eq!(parts[0].uv, [[0., 0.], [1., 0.], [0., 1.]]);
    assert_eq!(edited[0].uv, parts[0].uv);
    assert_eq!(edited[0].levels, parts[0].levels);
    assert_eq!(edited[0].poses, parts[0].poses);
    assert_eq!(parts[0].poses, [pack(&samples[0], &[0, 1, 3])]);
    assert_eq!(stage.issues[0]["code"], "collapsed_after_packing");
    let mut stage = triangle_stage(&[0, 1, 2], 4, 1);
    let (_, mut parts) = compile(&mut stage)?;
    assert!(prune_collapsed(&mut parts, &mut stage.issues).is_err());
    for distance in [-1., 0.1] {
        std::sync::Arc::make_mut(&mut stage.objects)[0].self_distance = Some(distance);
        assert!(compile(&mut stage).is_err_and(|e| e.to_string().contains("self distance")));
    }
    Ok(())
}

#[test]
fn opposite_winding_and_uv_seams() {
    let p = [[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [-0., 0., 0.]];
    let v = p.map(|[x, y, z]| [x, y, z, 0., 0., 1.]);
    assert_eq!(
        winding(&[0, 1, 2], &v, false),
        winding(&[1, 2, 3], &v, false)
    );
    assert_ne!(
        winding(&[0, 1, 2], &v, false),
        winding(&[3, 2, 1], &v, false)
    );
    use meshopt::SimplifyVertex as Flag;
    let flags = seam_flags(&p, &[[0., 0.], [0., 1.], [1., 0.], [1., 1.]]);
    assert_eq!(
        flags,
        [Flag::Protect, Flag::None, Flag::None, Flag::Protect]
    );
}
