//! Static scene data. Asset, image and template references are one-based
//! for Luau. Face indices remain zero-based, exactly as emitted by fit.
use super::{MAX_GROUPS, MAX_PLACEMENTS};
use crate::{hash, scene};
use anyhow::{Context, Result, ensure};
use base64::prelude::*;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Serialize, Deserialize, Clone, Copy, Debug, Default)]
#[serde(deny_unknown_fields)]
pub(super) struct Costs {
    pub triangles: u64,
    pub parts: u64,
    pub texture_bytes: u64,
    pub packet_bytes: u64,
}
impl Costs {
    pub fn violations(self, cap: Self) -> Vec<&'static str> {
        [
            ("triangles", self.triangles, cap.triangles),
            ("parts", self.parts, cap.parts),
            ("texture_bytes", self.texture_bytes, cap.texture_bytes),
            ("packet_bytes", self.packet_bytes, cap.packet_bytes),
        ]
        .into_iter()
        .filter_map(|(name, n, max)| (n > max).then_some(name))
        .collect()
    }
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Group {
    pub asset: usize,
    pub placements: Vec<[f32; 4]>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Texture {
    rgba: String,
    size: usize,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Mesh {
    pose: String,
    uv: Vec<[f32; 2]>,
    indices: Vec<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    far: Option<Vec<u32>>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Part {
    mesh: usize,
    double_sided: bool,
}
type Bounds = [[f32; 3]; 2];
const EMPTY: Bounds = [[f32::MAX; 3], [f32::MIN; 3]];

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Asset {
    parts: Vec<Part>,
    maps: BTreeMap<String, usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    bounds: Option<Bounds>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Packet {
    version: u8,
    kind: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    lod_distance: Option<f32>,
    assets: Vec<Asset>,
    groups: Vec<Group>,
    meshes: Vec<Mesh>,
    maps: Vec<Texture>,
}

// Only these fields survive from a normalized static GLB. Never accept a
// sampled sequence, fitted lighting or animated tracks here.
#[derive(Deserialize)]
struct Source {
    parts: Vec<SourcePart>,
    maps: BTreeMap<String, Texture>,
    times: Vec<i32>,
    mobile: bool,
    lighting: Option<Value>,
}
#[derive(Deserialize)]
struct SourcePart {
    double_sided: bool,
    uv: Vec<[f32; 2]>,
    levels: [Vec<u32>; 1],
    poses: [String; 1],
}

fn insert<T: Serialize>(
    v: T,
    index: &mut BTreeMap<String, usize>,
    pool: &mut Vec<T>,
) -> Result<usize> {
    let id = hash(&serde_json::to_vec(&v)?);
    Ok(*index.entry(id).or_insert_with(|| {
        pool.push(v);
        pool.len()
    }))
}

impl Mesh {
    fn unpack(&self) -> Result<(Vec<[f32; 6]>, Bounds)> {
        ensure!(
            self.indices.len() <= 18_000
                && self.indices.len().is_multiple_of(3)
                && self.uv.len() <= self.indices.len()
                && !self.uv.is_empty(),
            "invalid mesh size"
        );
        ensure!(
            self.uv
                .iter()
                .flatten()
                .all(|v| (-0.00001..=1.00001).contains(v)),
            "invalid UV"
        );
        let bytes = BASE64_STANDARD.decode(&self.pose)?;
        ensure!(bytes.len() == 12 * self.uv.len(), "invalid pose size");
        let vertices = bytes
            .chunks_exact(12)
            .map(|p| {
                std::array::from_fn(|i| {
                    i16::from_le_bytes([p[i * 2], p[i * 2 + 1]]) as f32
                        / if i < 3 { 16383. } else { 32767. }
                })
            })
            .collect::<Vec<[f32; 6]>>();
        let mut bounds = EMPTY;
        let mut used = vec![false; vertices.len()];
        for &idx in &self.indices {
            let v = vertices.get(idx as usize).context("index out of range")?;
            used[idx as usize] = true;
            for (k, &coord) in v[..3].iter().enumerate() {
                bounds[0][k] = bounds[0][k].min(coord);
                bounds[1][k] = bounds[1][k].max(coord);
            }
        }
        ensure!(used.into_iter().all(|v| v), "unused static vertex");
        if let Some(indices) = &self.far {
            ensure!(
                !indices.is_empty()
                    && indices.len().is_multiple_of(3)
                    && indices.len() < self.indices.len()
                    && indices.iter().all(|&i| (i as usize) < vertices.len()),
                "invalid face list"
            );
        }
        Ok((vertices, bounds))
    }
}

#[test]
fn explicit_far_mesh_must_reduce_triangle_count() {
    let mut mesh = Mesh {
        pose: BASE64_STANDARD.encode([0; 48]),
        uv: vec![[0.; 2]; 4],
        indices: vec![0, 1, 2, 1, 2, 3],
        far: None,
    };
    mesh.unpack().unwrap();
    mesh.far = Some(mesh.indices.clone());
    assert!(mesh.unpack().is_err());
    mesh.far = Some(vec![0, 1, 2]);
    mesh.unpack().unwrap();
}

fn extend(boxes: &mut Bounds, b: Bounds) {
    for k in 0..3 {
        boxes[0][k] = boxes[0][k].min(b[0][k]);
        boxes[1][k] = boxes[1][k].max(b[1][k]);
    }
}

pub(super) struct Assembly {
    pack: Packet,
    images: BTreeMap<String, usize>,
    templates: BTreeMap<String, usize>,
}
impl Assembly {
    pub fn new(groups: Vec<Group>, lod_distance: Option<f32>) -> Self {
        Self {
            pack: Packet {
                version: 1,
                kind: "pack".into(),
                assets: vec![],
                groups,
                lod_distance,
                meshes: vec![],
                maps: vec![],
            },
            images: BTreeMap::new(),
            templates: BTreeMap::new(),
        }
    }
    pub fn append(&mut self, bytes: &str, boxes: bool) -> Result<()> {
        let scene: Source = serde_json::from_str(bytes)?;
        ensure!(
            scene.times.len() == 1 && scene.mobile && scene.lighting.is_none(),
            "expected a static mobile fit"
        );
        let mut maps = BTreeMap::new();
        for (name, image) in scene.maps {
            let id = insert(image, &mut self.images, &mut self.pack.maps)?;
            maps.insert(name, id);
        }
        let mut parts = Vec::new();
        let mut bounds = EMPTY;
        for part in scene.parts {
            let [pose] = part.poses;
            let [indices] = part.levels;
            let mut mesh = Mesh {
                pose,
                indices,
                uv: part.uv,
                far: None,
            };
            if boxes || self.pack.lod_distance.is_some() {
                let (vertices, b) = mesh.unpack()?;
                extend(&mut bounds, b);
                if self.pack.lod_distance.is_some() && mesh.indices.len() > 3 {
                    let far = scene::pack_lod(&mesh.indices, &vertices, &mesh.uv);
                    if !far.is_empty() && far.len() < mesh.indices.len() {
                        mesh.far = Some(far);
                    }
                }
            }
            parts.push(Part {
                mesh: insert(mesh, &mut self.templates, &mut self.pack.meshes)?,
                double_sided: part.double_sided,
            });
        }
        self.pack.assets.push(Asset {
            maps,
            parts,
            bounds: boxes.then_some(bounds),
        });
        Ok(())
    }
    pub fn finish(self) -> Result<(Vec<u8>, Costs, Value)> {
        // measure checks every string against fixed names or standard Base64.
        // Source labels never enter the raw XML CDATA.
        let Self { pack, .. } = self;
        let bytes = serde_json::to_vec(&pack)?;
        let (actual, stats) = pack.measure(bytes.len())?;
        Ok((bytes, actual, stats))
    }
}

#[test]
fn pack_is_ascii_and_safe_for_raw_cdata() {
    let map = json!({"size":1,"rgba":"AAAAAA=="});
    let source = json!({"times":[0],"mobile":true,
        "parts":[{"name":"雪]]>","double_sided":false,"uv":[[0,0],[1,0],[0,1]],
            "poses":[BASE64_STANDARD.encode([0; 36])],"levels":[[0,1,2]]}],
        "maps":{"ColorMap":map,"MetalnessMap":map,"RoughnessMap":map,"NormalMap":map}});
    let group = Group {
        asset: 1,
        placements: vec![[0.; 4]],
    };
    let mut assembly = Assembly::new(vec![group], None);
    assembly.append(&source.to_string(), false).unwrap();
    let (bytes, _, _) = assembly.finish().unwrap();
    assert!(bytes.is_ascii() && !bytes.windows(3).any(|s| s == b"]]>"));
    verify(&bytes).unwrap();
}

impl Packet {
    fn measure(&self, len: usize) -> Result<(Costs, Value)> {
        ensure!(
            self.version == 1
                && self.kind == "pack"
                && !self.assets.is_empty()
                && self.assets.len() <= self.groups.len()
                && self.groups.len() <= MAX_GROUPS,
            "invalid pack header"
        );
        ensure!(
            self.lod_distance.is_none_or(|d| d > 0. && d <= 1_000_000.),
            "invalid LOD distance"
        );
        let mut actual = Costs {
            packet_bytes: len as u64,
            ..Default::default()
        };
        let mut bounds = Vec::new();
        for mesh in &self.meshes {
            bounds.push(mesh.unpack()?.1);
            ensure!(
                self.lod_distance.is_some() || mesh.far.is_none(),
                "far mesh without LOD policy"
            );
        }
        for image in &self.maps {
            ensure!(
                matches!(image.size, 1 | 32 | 64 | 128 | 256),
                "invalid map size"
            );
            let cost = image.size.pow(2) * 4;
            ensure!(
                BASE64_STANDARD.decode(&image.rgba)?.len() == cost,
                "invalid map size"
            );
            actual.texture_bytes += cost as u64;
        }
        let mut copies = vec![0u64; self.assets.len()];
        let mut placements = 0;
        for g in &self.groups {
            ensure!(
                g.asset > 0
                    && g.asset <= copies.len()
                    && !g.placements.is_empty()
                    && g.placements.iter().flatten().all(|x| x.abs() <= 1_000_000.),
                "invalid placement"
            );
            placements += g.placements.len();
            copies[g.asset - 1] += g.placements.len() as u64;
        }
        ensure!(placements <= MAX_PLACEMENTS, "too many placements");
        let mut images = BTreeSet::new();
        let mut meshes = BTreeSet::new();
        let mut unshared = 0u64;
        let mut far = 0;
        let mut proxies = 0;
        for (a, n) in self.assets.iter().zip(copies) {
            ensure!(n > 0 && !a.parts.is_empty(), "empty asset");
            let mut expected = EMPTY;
            let mut near = 0;
            let mut distant = 0;
            for p in &a.parts {
                ensure!(
                    p.mesh > 0 && p.mesh <= self.meshes.len(),
                    "invalid mesh reference"
                );
                meshes.insert(p.mesh);
                extend(&mut expected, bounds[p.mesh - 1]);
                let m = &self.meshes[p.mesh - 1];
                near += m.indices.len() as u64 / 3;
                distant += m.far.as_ref().unwrap_or(&m.indices).len() as u64 / 3;
            }
            ensure!(near <= 6000, "per-asset mobile cap exceeded");
            actual.triangles += near * n;
            actual.parts += a.parts.len() as u64 * n;
            far += distant * n;
            if let Some(b) = a.bounds {
                ensure!(b == expected, "invalid collision bounds");
                actual.parts += n;
                proxies += n;
            }
            const REQUIRED: [&str; 4] = ["ColorMap", "NormalMap", "MetalnessMap", "RoughnessMap"];
            ensure!(
                REQUIRED.iter().all(|k| a.maps.contains_key(*k)),
                "missing map"
            );
            for (name, &index) in &a.maps {
                ensure!(
                    (name == "EmissiveMask" || REQUIRED.contains(&name.as_str()))
                        && index > 0
                        && index <= self.maps.len(),
                    "invalid map reference"
                );
                images.insert(index);
                unshared += self.maps[index - 1].size.pow(2) as u64 * 4 * n;
            }
        }
        ensure!(
            images.len() == self.maps.len() && meshes.len() == self.meshes.len(),
            "unused resources"
        );
        let levels = if self.lod_distance.is_some() {
            vec![actual.triangles, far]
        } else {
            vec![actual.triangles]
        };
        let stats = json!({"kind":"pack","frames":1,"placements":placements,"collision_boxes":proxies,
            "unique_meshes":meshes.len(),"unique_images":images.len(),
            "mesh_templates":meshes.len()+self.meshes.iter().filter(|m|m.far.is_some()).count(),
            "texture_rgba_bytes":actual.texture_bytes,"unshared_texture_rgba_bytes":unshared,
            "mesh_parts_by_lod":vec![actual.parts-proxies;levels.len()],"triangles":levels});
        Ok((actual, stats))
    }
}

pub(crate) fn verify(packet: &[u8]) -> Result<Value> {
    let pack: Packet = serde_json::from_slice(packet)?;
    ensure!(serde_json::to_vec(&pack)? == packet, "noncanonical pack");
    Ok(pack.measure(packet.len())?.1)
}
