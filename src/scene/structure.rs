//! A bounded static scene. The direct reader visits one object per primitive
//! in depth-first order. Mesh indices, never names, identify shared geometry.
use super::{Part, Reduction, Stage, normalize_vertex, optimize, pack_rows};
use anyhow::{Context, Result, ensure};
use glam::{Mat3, Mat4, Vec3, Vec4};
use serde_json::{Value, json};
use std::sync::Arc;

pub(crate) const GENERATOR: &str = "BRC static hierarchy 1";

pub(crate) struct Graph {
    pub placements: Vec<Vec<Mat4>>,
    draws: Vec<Draw>,
}

struct Draw {
    first: usize,
    node: usize,
    mesh: usize,
    primitive: usize,
    mirrored: bool,
}

impl Graph {
    pub fn read(doc: &gltf::Document) -> Result<Self> {
        let root = doc.as_json();
        ensure!(
            root.scenes.len() == 1 && root.nodes.len() <= 4096 && root.meshes.len() <= 256,
            "preserve_structure requires one scene, at most 4096 nodes and 256 meshes"
        );
        // Names can be copied into every primitive and its packet diagnostics.
        ensure!(
            doc.nodes()
                .filter_map(|n| n.name())
                .chain(doc.meshes().filter_map(|m| m.name()))
                .chain(doc.materials().filter_map(|m| m.name()))
                .all(|name| name.len() <= 1024),
            "preserve_structure limits node, mesh and material names to 1024 UTF-8 bytes"
        );
        ensure!(
            root.scenes[0].nodes.len() <= root.nodes.len(),
            "invalid scene roots"
        );
        let mut placements = vec![vec![]; root.meshes.len()];
        let mut first = vec![None; root.meshes.len()];
        let mut draws = vec![];
        let mut seen = vec![false; root.nodes.len()];
        let mut stack: Vec<_> = doc
            .scenes()
            .next()
            .unwrap()
            .nodes()
            .map(|n| (n, Mat4::IDENTITY, 1))
            .collect();
        stack.reverse();
        let (mut vertices, mut indices) = (0usize, 0usize);
        while let Some((node, parent, depth)) = stack.pop() {
            ensure!(
                depth <= 64 && !std::mem::replace(&mut seen[node.index()], true),
                "preserve_structure requires a tree of depth at most 64"
            );
            let raw = &root.nodes[node.index()];
            ensure!(
                raw.skin.is_none()
                    && raw.weights.is_none()
                    && raw.camera.is_none()
                    && raw.extensions.is_none()
                    && raw
                        .rotation
                        .is_none_or(|q| Vec4::from_array(q.0).is_normalized()),
                "unsupported node data or rotation at node {}",
                node.index()
            );
            let local = Mat4::from_cols_array_2d(&node.transform().matrix());
            let world = parent * local;
            let directions = |m| {
                let axes = Mat3::from_mat4(m);
                Mat3::from_cols(
                    axes.x_axis.normalize(),
                    axes.y_axis.normalize(),
                    axes.z_axis.normalize(),
                )
            };
            let unit = directions(local);
            // Non-uniform ancestors can make two child axes nearly parallel.
            // At that point even an inspection rotation can flip the f32 sign.
            let orientation = directions(world).determinant();
            ensure!(
                local.row(3) == Vec4::W
                    && (unit.transpose() * unit).abs_diff_eq(Mat3::IDENTITY, 1e-4)
                    && world.is_finite()
                    && orientation.abs() > 1e-5
                    && world.determinant().is_finite()
                    && world.determinant().abs() > 1e-20,
                "invalid, sheared or singular transform at node {}",
                node.index()
            );
            let start = stack.len();
            ensure!(
                start + node.children().len() <= seen.len(),
                "invalid GLB hierarchy"
            );
            stack.extend(node.children().map(|n| (n, world, depth + 1)));
            stack[start..].reverse();
            let Some(mesh) = node.mesh() else { continue };
            let id = mesh.index();
            ensure!(
                mesh.weights().is_none() && mesh.primitives().len() > 0,
                "unsupported or empty mesh {id}"
            );
            placements[id].push(world);
            let base = *first[id].get_or_insert(draws.len());
            for p in mesh.primitives() {
                let rows = p
                    .get(&gltf::Semantic::Positions)
                    .context("missing positions")?
                    .count();
                vertices = vertices.saturating_add(rows);
                indices = indices.saturating_add(p.indices().map_or(rows, |a| a.count()));
                ensure!(
                    draws.len() < 256 && vertices <= 1_000_000 && indices <= 3_000_000,
                    "preserve_structure exceeds 256 primitive instances, one million vertices or one million triangles"
                );
                draws.push(Draw {
                    first: base + p.index(),
                    node: node.index(),
                    mesh: id,
                    primitive: p.index(),
                    mirrored: orientation < 0.,
                });
            }
        }
        ensure!(
            seen.into_iter().all(|v| v) && placements.iter().all(|v| !v.is_empty()),
            "preserve_structure requires all nodes and meshes to be reachable"
        );
        Ok(Self { placements, draws })
    }
}

type Row = [f32; 6];
pub(super) struct Source {
    graph: Graph,
    pub nodes: Value,
    pub scenes: Value,
    pub meshes: Vec<Value>,
    local: Vec<Vec<Row>>,
}

impl Source {
    pub fn new(doc: &gltf::Document) -> Result<Self> {
        let graph = Graph::read(doc)?;
        let meshes = doc
            .meshes()
            .map(|mesh| {
                let mut out = json!({"primitives":[]});
                if let Some(name) = mesh.name() {
                    out["name"] = name.into();
                }
                out
            })
            .collect();
        Ok(Self {
            graph,
            meshes,
            local: vec![],
            nodes: serde_json::to_value(&doc.as_json().nodes)?,
            scenes: serde_json::to_value(&doc.as_json().scenes)?,
        })
    }

    // Capture only referenced rows, in the same compact order as the direct
    // importer, before inspection transforms and packet quantization.
    pub fn record(
        &mut self,
        node: usize,
        mesh: usize,
        primitive: usize,
        compact: &[u32],
        reversed: bool,
        rows: impl Iterator<Item = ([f32; 3], [f32; 3])>,
    ) -> Result<()> {
        let i = self.local.len();
        let draw = self.graph.draws.get(i).context("missing structured draw")?;
        ensure!(
            draw.node == node && draw.mesh == mesh && draw.primitive == primitive,
            "structured primitive order changed"
        );
        // Only undo a reversal that the direct importer actually performs.
        ensure!(
            draw.mirrored == reversed,
            "unstable transform handedness at node {node}"
        );
        let mut local = vec![];
        if draw.first == i {
            for (([x, y, z], n), &id) in rows.zip(compact) {
                if id == u32::MAX {
                    continue;
                }
                let [a, b, c] = Vec3::from_array(n)
                    .try_normalize()
                    .context("invalid local normal")?
                    .to_array();
                local.push([x, y, z, a, b, c]);
            }
        }
        self.local.push(local);
        Ok(())
    }

    pub fn reduce(
        self: &Arc<Self>,
        stage: &Stage,
        samples: &[Vec<Row>],
        budget: usize,
        mode: Reduction,
    ) -> Result<(usize, Vec<Part>, Arc<Layout>)> {
        let draws = &self.graph.draws;
        ensure!(
            stage.objects.len() == draws.len() && self.local.len() == draws.len(),
            "structured draw count changed"
        );
        let total: usize = stage
            .objects
            .iter()
            .map(|o| o.groups[0].indices.len() / 3)
            .sum();
        ensure!(total > 0, "empty structured scene");
        let mut parts = Vec::new();
        let mut unique = Vec::<Primitive>::new();
        let mut ids = vec![0; draws.len()];
        for (i, (draw, obj)) in draws.iter().zip(stage.objects.iter()).enumerate() {
            let group = &obj.groups[0];
            if draw.first == i {
                let rows = &self.local[i];
                ensure!(
                    !group.indices.is_empty() && rows.len() == obj.uv.len(),
                    "empty or remapped structured primitive"
                );
                let mut original = group.indices.clone();
                if draw.mirrored {
                    reverse(&mut original);
                }
                // A proportional target charges each copy, including copies
                // with distinct placement scales. Keep at least one face.
                let goal =
                    ((budget as u64 * (original.len() / 3) as u64 / total as u64) as usize).max(1);
                let mut indices =
                    optimize(&original, rows, &obj.uv, goal, 1, false, mode).remove(0);
                ensure!(
                    !indices.is_empty(),
                    "empty reduced primitive on {:?}",
                    obj.name
                );
                let mut remap = vec![u32::MAX; rows.len()];
                let mut kept = vec![];
                for id in &mut indices {
                    let old = *id as usize;
                    if remap[old] == u32::MAX {
                        remap[old] = kept.len() as u32;
                        kept.push(old);
                    }
                    *id = remap[old];
                }
                ids[i] = unique.len();
                unique.push(Primitive {
                    part: i,
                    indices,
                    kept,
                });
            }
            let prim = &unique[ids[draw.first]];
            let mut indices = prim.indices.clone();
            if draw.mirrored {
                reverse(&mut indices);
            }
            let mut rows = vec![];
            for &id in &prim.kept {
                let mut row = samples[i][id];
                normalize_vertex(&mut row, stage.center, stage.scale)?;
                rows.push(row);
            }
            parts.push(Part {
                name: obj.name.clone(),
                material: group.material,
                double_sided: stage.tiles[group.material].double_sided,
                uv: prim.kept.iter().map(|&id| obj.uv[id]).collect(),
                poses: vec![pack_rows(rows.iter())],
                levels: vec![indices],
                keys: vec![1],
                ranges: vec![],
                mesh_collider: false,
                self_distance: None,
                skin: None,
                cloth: None,
            });
        }
        // Buffer views follow mesh order, independently of scene traversal.
        unique.sort_by_key(|prim| draws[prim.part].mesh);
        Ok((
            total,
            parts,
            Arc::new(Layout {
                source: self.clone(),
                unique,
            }),
        ))
    }
}

fn reverse(indices: &mut [u32]) {
    for tri in indices.chunks_exact_mut(3) {
        tri.swap(0, 2)
    }
}

pub(super) struct Layout {
    pub source: Arc<Source>,
    pub unique: Vec<Primitive>,
}

pub(super) struct Primitive {
    pub part: usize,
    pub indices: Vec<u32>,
    kept: Vec<usize>,
}

impl Layout {
    pub fn mesh(&self, prim: &Primitive) -> usize {
        self.source.graph.draws[prim.part].mesh
    }

    pub fn vertex(&self, prim: &Primitive, i: usize) -> (Vec3, Vec3) {
        let row = self.source.local[prim.part][prim.kept[i]];
        (Vec3::from_slice(&row), Vec3::from_slice(&row[3..]))
    }
}
