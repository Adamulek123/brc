//! Structural inspection and opt-in static repairs. Only rewrite the primitive
//! bindings that changed. Keep existing views available to other primitives.
use super::*;
use glam::{DVec3, Mat4, Vec3};
use gltf::accessor::{DataType as T, Dimensions as D};
use gltf::binary::Glb;
use gltf::{Document, Semantic};
use std::borrow::Cow;
use std::collections::{BTreeSet, HashMap};
use std::io::Write;

mod hints;
mod repair;
use hints::{Bindings, Hints, ImageInfo};
use repair::Builder;

const FILE_LIMIT: usize = 256 << 20;
const JSON_LIMIT: usize = 8 << 20;
const VERTEX_LIMIT: usize = 4_000_000;
const INDEX_LIMIT: usize = 9_000_000;

pub(crate) fn valid_ior(ior: f32) -> bool {
    ior == 0. || (1.0..=f32::MAX).contains(&ior)
}

// Keep the importer and preflight on the same material extension list.
pub(crate) fn known_layer(ext: &str) -> bool {
    matches!(
        ext,
        "KHR_materials_specular"
            | "KHR_materials_clearcoat"
            | "KHR_materials_sheen"
            | "KHR_materials_ior"
            | "KHR_materials_emissive_strength"
            | "KHR_materials_transmission"
            | "KHR_materials_volume"
            | "KHR_materials_diffuse_transmission"
    )
}

// gltf-json 1.4 narrows references with `as u32`. Check before validation
// can resolve a wrapped index. Preserve arbitrary exporter metadata in extras.
pub(crate) fn document(bytes: &[u8]) -> Result<Document> {
    fn bounded(v: &Value) -> bool {
        match v {
            Value::Array(values) => values.iter().all(bounded),
            Value::Object(fields) => fields.iter().all(|(k, v)| k == "extras" || bounded(v)),
            Value::Number(n) => n.as_u64().is_none_or(|x| u32::try_from(x).is_ok()),
            _ => true,
        }
    }
    ensure!(
        bytes.trim_ascii_start().starts_with(b"{"),
        "expected GLB JSON object"
    );
    // Only uncommon headers containing a possible out-of-range literal
    // need a second parse. Large decimals and strings are harmless.
    if bytes
        .split(|b| !b.is_ascii_digit())
        .any(|digits| digits.len() > 10 || (digits.len() == 10 && digits > b"4294967295"))
    {
        ensure!(
            bounded(&serde_json::from_slice(bytes)?),
            "GLB integer out of range"
        );
    }
    let root: gltf::json::Root = gltf::json::deserialize::from_slice(bytes)?;
    // The crate indexes POSITION while validating it.
    ensure!(
        root.meshes.iter().flat_map(|m| &m.primitives).all(|p| p
            .attributes
            .values()
            .all(|a| a.value() < root.accessors.len())),
        "invalid GLB attribute reference"
    );
    ensure!(
        root.nodes.iter().all(|node| node.matrix.is_none()
            || (node.rotation.is_none() && node.translation.is_none() && node.scale.is_none())),
        "GLB node has conflicting transforms"
    );
    Ok(Document::from_json(root)?)
}

pub(crate) fn validate(doc: &Document, len: usize) -> Result<usize> {
    let mut buffers = doc.buffers();
    let buffer = buffers.next().context("missing buffer")?;
    ensure!(
        matches!(buffer.source(), gltf::buffer::Source::Bin) && buffers.next().is_none(),
        "expected a single embedded GLB buffer"
    );
    let bytes = buffer.length();
    ensure!(bytes <= len && len - bytes <= 3, "invalid buffer length");
    for view in doc.views() {
        ensure!(
            view.offset()
                .checked_add(view.length())
                .is_some_and(|end| end <= bytes),
            "invalid buffer view"
        );
    }
    validate_accessors(doc, "expected a dense accessor")?;
    Ok(bytes)
}

pub(crate) fn validate_accessors(doc: &Document, missing_view: &'static str) -> Result<()> {
    for a in doc.accessors() {
        let v = a.view().context(missing_view)?;
        let stride = v.stride().unwrap_or(a.size());
        ensure!(
            a.sparse().is_none()
                && a.count() > 0
                && stride >= a.size()
                && (a.count() - 1)
                    .checked_mul(stride)
                    .and_then(|n| n.checked_add(a.size()))
                    .and_then(|n| n.checked_add(a.offset()))
                    .is_some_and(|end| end <= v.length()),
            "invalid or sparse accessor"
        );
    }
    Ok(())
}

pub(crate) fn valid_uv(a: &gltf::Accessor<'_>) -> bool {
    a.dimensions() == D::Vec2
        && matches!(
            (a.data_type(), a.normalized()),
            (T::F32, false) | (T::U8 | T::U16, true)
        )
}

pub(crate) fn valid_indices(a: &gltf::Accessor<'_>) -> bool {
    a.dimensions() == D::Scalar
        && matches!(a.data_type(), T::U8 | T::U16 | T::U32)
        && !a.normalized()
}

pub(crate) fn valid_image_uri(uri: &str) -> bool {
    uri.split('/').all(|s| {
        !matches!(s, "" | "." | "..")
            && s.bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"._- ".contains(&c))
    })
}

fn texture_header(data: &[u8], mime: &str) -> Result<ImageInfo> {
    if data.starts_with(b"\x89PNG\r\n\x1a\n") {
        let mut reader = png::Decoder::new(std::io::Cursor::new(data));
        reader.set_ignore_text_chunk(true);
        reader.set_ignore_iccp_chunk(true);
        reader.set_transformations(png::Transformations::EXPAND);
        let (w, h) = reader.read_header_info()?.size();
        let mut header = ImageInfo::new(w as usize, h as usize, mime == "image/png");
        // Preserve the dimension estimate even if metadata after IHDR is
        // invalid. EXPAND includes palette and color-key transparency (tRNS).
        if header.issue.is_none() {
            match reader.read_info().map(|r| r.output_color_type()) {
                Ok((color, png::BitDepth::Eight)) => {
                    header.alpha =
                        matches!(color, png::ColorType::Rgba | png::ColorType::GrayscaleAlpha);
                }
                Ok(_) => header.issue = Some("unsupported_png_depth"),
                Err(_) => header.issue = Some("unsupported_image"),
            }
        }
        Ok(header)
    } else {
        let mut jpeg = zune_jpeg::JpegDecoder::new(zune_core::bytestream::ZCursor::new(data));
        jpeg.decode_headers()?;
        let (w, h) = jpeg.dimensions().context("missing image dimensions")?;
        Ok(ImageInfo::new(w, h, mime == "image/jpeg"))
    }
}

fn image_path_issue(kind: std::io::ErrorKind) -> &'static str {
    if kind == std::io::ErrorKind::NotFound {
        "missing_image"
    } else {
        "inaccessible_image"
    }
}

#[test]
fn only_absent_images_are_missing() {
    use std::io::ErrorKind;
    assert_eq!(image_path_issue(ErrorKind::NotFound), "missing_image");
    assert_eq!(
        image_path_issue(ErrorKind::PermissionDenied),
        "inaccessible_image"
    );
}

fn images(doc: &Document, bin: &[u8], dir: &Path, report: &mut Report) -> Result<Value> {
    let mut rgba = 0u64;
    let mut pixels = 0;
    let mut unique = BTreeSet::new();
    let mut duplicate = 0;
    let mut unreadable = 0;
    let mut failures = Vec::new();
    let mut external = 0;
    let mut scanned = 0;
    ensure!(doc.images().len() <= 2048, "too many images");
    for image in doc.images() {
        let bytes;
        let (raw, mime) = match image.source() {
            gltf::image::Source::View { view, mime_type } => (
                &bin[view.offset()..view.offset() + view.length()],
                mime_type,
            ),
            gltf::image::Source::Uri { uri, .. } => {
                ensure!(valid_image_uri(uri), "expected a relative local image path");
                let path = dir.join(uri);
                let target = match path.canonicalize() {
                    Ok(p) => p,
                    Err(error) => {
                        unreadable += 1;
                        let code = image_path_issue(error.kind());
                        report.add(code, 1);
                        report.hints.images.push(ImageInfo::failed(code));
                        failures.push(json!({"index":image.index(),"uri":uri,"code":code}));
                        continue;
                    }
                };
                ensure!(
                    target.starts_with(dir) && target.is_file(),
                    "image outside asset directory or not a file"
                );
                bytes = read(&target, 64 << 20)?;
                external += 1;
                let mime = match target
                    .extension()
                    .and_then(|s| s.to_str())
                    .unwrap_or_default()
                    .to_ascii_lowercase()
                    .as_str()
                {
                    "png" => "image/png",
                    "jpg" | "jpeg" => "image/jpeg",
                    _ => "",
                };
                (bytes.as_slice(), mime)
            }
        };
        scanned += raw.len();
        ensure!(scanned <= FILE_LIMIT * 2, "image scan exceeds 512 MiB");
        if !unique.insert(hash(raw)) {
            duplicate += 1;
        }
        if let Ok(header) = texture_header(raw, mime)
            && (1..=65535).contains(&header.width)
            && (1..=65535).contains(&header.height)
        {
            let (w, h) = (header.width, header.height);
            rgba += header.rgba_bytes();
            report.hints.images.push(header);
            pixels = pixels.max(w.max(h));
            if w > 4096 || h > 4096 {
                report.add("oversized_texture", 1);
            }
        } else {
            unreadable += 1;
            report.add("unsupported_image", 1);
            report
                .hints
                .images
                .push(ImageInfo::failed("unsupported_image"));
            if let gltf::image::Source::Uri { uri, .. } = image.source() {
                failures.push(json!({"index":image.index(),"uri":uri,"code":"unsupported_image"}));
            }
        }
    }
    report.add("duplicate_image", duplicate);
    Ok(
        json!({"images":doc.images().len(),"external_failures":failures,"external_read":external,"max_dimension":pixels,
           "rgba_bytes":(unreadable==0).then_some(rgba),"known_rgba_bytes":rgba,"unreadable":unreadable}),
    )
}

#[derive(Default)]
struct Report {
    hints: Hints,
    issues: BTreeMap<&'static str, usize>,
    triangles: usize,
    vertices: usize,
    instances: usize,
    primitives: usize,
    scene_triangles: usize,
    changed: usize,
    boundary: usize,
    repair_blocked: bool,
    repair_possible: bool,
    has_surface: bool,
}
impl Report {
    fn add(&mut self, code: &'static str, n: usize) {
        if n > 0 {
            *self.issues.entry(code).or_default() += n;
        }
    }
    fn issues(&self) -> Vec<Value> {
        self.issues
            .iter()
            .map(|(&code, count)| {
                let action = match code {
                    "missing_normals" | "invalid_normals" => {
                        "Generate flat face normals on a copy, then check hard edges."
                    }
                    "zero_area_triangles" | "unreferenced_vertices" | "duplicate_vertices" => {
                        "Repair a copy and compare the result."
                    }
                    "missing_uv" => "Unwrap the required UV layer in Blender before fitting.",
                    "singular_transform" => "Correct zero-scale or invalid transforms in Blender.",
                    "vertex_colors" => {
                        "Check the baked COLOR_0 tint. Varying BLEND or MASK opacity requires Blender."
                    }
                    "animated" | "morph_targets" | "unsupported_topology" => {
                        "Use the evaluated Blender route."
                    }
                    "oversized_texture" => "Downsample maps above 4096 pixels per side.",
                    "inaccessible_image" => "Check the image path and directory permissions.",
                    "missing_image" | "unsupported_image" => {
                        "Supply a readable local PNG or JPEG under the asset directory."
                    }
                    "non_manifold_edges" => {
                        "Inspect edges shared by more than two indexed faces in Blender."
                    }
                    "empty_primitive" => "Remove or rebuild the primitive in Blender.",
                    "duplicate_image" => "Reuse identical texture sources.",
                    _ => "Inspect this finding before fitting.",
                };
                json!({"code":code,"count":count,"action":action})
            })
            .collect()
    }
}

fn instances(doc: &Document, report: &mut Report) -> Result<Vec<usize>> {
    let scene = doc
        .default_scene()
        .or_else(|| doc.scenes().next())
        .context("no scene")?;
    let mut seen = vec![false; doc.nodes().len()];
    let mut counts = vec![0; doc.meshes().len()];
    let mut todo: Vec<_> = scene.nodes().map(|n| (n, Mat4::IDENTITY)).collect();
    while let Some((node, parent)) = todo.pop() {
        ensure!(
            !std::mem::replace(&mut seen[node.index()], true),
            "cyclic or repeated node"
        );
        let transform = parent * Mat4::from_cols_array_2d(&node.transform().matrix());
        if node.extension_value("EXT_mesh_gpu_instancing").is_some() {
            report
                .hints
                .block("gpu_instancing", json!({"node":node.index()}));
        }
        if let Some(mesh) = node.mesh() {
            if !transform.is_finite() || transform.determinant().abs() <= 1e-20 {
                report.add("singular_transform", 1);
                report
                    .hints
                    .block("singular_transform", json!({"node":node.index()}));
            }
            counts[mesh.index()] += 1;
            report.instances += 1;
        }
        todo.extend(node.children().map(|n| (n, transform)));
    }
    Ok(counts)
}

fn texcoords(value: &Value, bindings: &mut Bindings) {
    if let Some(table) = value.as_object() {
        for (k, v) in table {
            if k.ends_with("Texture")
                && let Some(index) = v["index"].as_u64()
            {
                let set = v["extensions"]["KHR_texture_transform"]["texCoord"]
                    .as_u64()
                    .or_else(|| v["texCoord"].as_u64())
                    .unwrap_or(0) as u32;
                bindings.sets.insert(set);
                if k != "occlusionTexture" {
                    bindings.primary.insert(set);
                }
                bindings.textures.insert(index as usize);
            } else if k != "extras" {
                texcoords(v, bindings);
            }
        }
    }
}

struct Geometry {
    positions: Vec<[f32; 3]>,
    normals: Option<Vec<[f32; 3]>>,
    tangents: Option<Vec<[f32; 4]>>,
    uv: Option<Vec<[f32; 2]>>,
    indices: Vec<u32>,
}

fn read_geometry(p: &gltf::Primitive<'_>, bin: &[u8], report: &mut Report) -> Result<Geometry> {
    let pos = p.get(&Semantic::Positions).context("missing positions")?;
    ensure!(
        pos.count() <= VERTEX_LIMIT - report.vertices,
        "too many vertices"
    );
    report.vertices += pos.count();
    for a in [Some(pos.clone()), p.get(&Semantic::Normals)]
        .into_iter()
        .flatten()
    {
        ensure!(
            a.count() == pos.count()
                && a.dimensions() == D::Vec3
                && a.data_type() == T::F32
                && !a.normalized(),
            "invalid position or normal accessor"
        );
    }
    if let Some(a) = p.get(&Semantic::Tangents) {
        ensure!(
            a.count() == pos.count()
                && a.dimensions() == D::Vec4
                && a.data_type() == T::F32
                && !a.normalized(),
            "invalid tangent accessor"
        );
    }
    if let Some(uv) = p.get(&Semantic::TexCoords(0)) {
        ensure!(
            uv.count() == pos.count() && valid_uv(&uv),
            "invalid UV accessor"
        );
    }
    let count = if let Some(a) = p.indices() {
        ensure!(valid_indices(&a), "invalid index accessor");
        a.count()
    } else {
        pos.count()
    };
    ensure!(
        count.is_multiple_of(3) && count <= INDEX_LIMIT - report.triangles * 3,
        "invalid or excessive triangle count"
    );
    report.triangles += count / 3;
    let reader = p.reader(|_| Some(bin));
    let positions: Vec<_> = reader.read_positions().context("positions")?.collect();
    let normals = reader.read_normals().map(|v| v.collect::<Vec<_>>());
    let tangents = reader.read_tangents().map(|v| v.collect::<Vec<_>>());
    ensure!(tangents.as_ref().is_none_or(|t|t.len()==positions.len() && t.iter().flatten().all(|x|x.is_finite())), "invalid tangent");
    let uv = reader
        .read_tex_coords(0)
        .map(|v| v.into_f32().collect::<Vec<_>>());
    let indices: Vec<_> = match reader.read_indices() {
        Some(iter) => iter.into_u32().collect(),
        None => (0..pos.count() as u32).collect(),
    };
    ensure!(
        positions.len() == pos.count() && positions.iter().flatten().all(|x| x.is_finite()),
        "invalid position"
    );
    ensure!(
        indices.len() == count && indices.iter().all(|&x| (x as usize) < positions.len()),
        "index out of range"
    );
    if let Some(coords) = &uv {
        ensure!(
            coords.len() == positions.len() && coords.iter().flatten().all(|x| x.is_finite()),
            "invalid UV"
        );
    }
    ensure!(
        normals.as_ref().is_none_or(|n| n.len() == positions.len()),
        "invalid normals"
    );
    Ok(Geometry {
        positions,
        normals,
        tangents,
        uv,
        indices,
    })
}

fn normal(g: &Geometry, tri: &[u32]) -> Option<[f32; 3]> {
    let v = |index: u32| DVec3::from_array(g.positions[index as usize].map(f64::from));
    let a = v(tri[0]);
    (v(tri[1]) - a)
        .cross(v(tri[2]) - a)
        .try_normalize()
        .map(|n| n.as_vec3().to_array())
}

fn invalid(n: [f32; 3]) -> bool {
    !Vec3::from_array(n).is_normalized()
}

// Count indexed edges. Seams intentionally stay distinct. Never infer
// watertightness or weld solely by position.
fn classify(
    g: &Geometry,
    report: &mut Report,
    can_edit: bool,
    active: Option<(usize, usize)>,
) -> bool {
    let mut edges = Vec::<u64>::with_capacity(g.indices.len());
    let mut used = vec![false; g.positions.len()];
    let mut dead = 0;
    for tri in g.indices.chunks_exact(3) {
        if normal(g, tri).is_none() {
            dead += 1;
            continue;
        }
        for i in 0..3 {
            let a = tri[i];
            let b = tri[(i + 1) % 3];
            edges.push((a.min(b) as u64) << 32 | a.max(b) as u64);
            used[a as usize] = true;
        }
    }
    edges.sort_unstable();
    for run in edges.chunk_by(|a, b| a == b) {
        if run.len() == 1 {
            report.boundary += 1;
        }
        if run.len() > 2 {
            report.add("non_manifold_edges", 1);
        }
    }
    drop(edges);
    let mut bad = 0;
    let mut unusable = false;
    let mut repeated = 0;
    let mut unique = std::collections::HashSet::new();
    if let Some(normals) = &g.normals {
        for (idx, &n) in normals.iter().enumerate() {
            if invalid(n) {
                bad += 1;
                // Direct import normalizes finite normals. Tiny lengths can underflow to zero.
                let normal = Vec3::from_array(n);
                unusable |= !normal.is_finite() || normal.length_squared() == 0.;
            }
            if used[idx] && can_edit && !unique.insert(repair::vertex(g, idx, n)) {
                repeated += 1;
            }
        }
    } else {
        report.add("missing_normals", 1);
    }
    if let Some((mesh, primitive)) = active {
        report.has_surface |= dead * 3 < g.indices.len();
        if g.normals.is_none() || unusable {
            let code = if unusable {
                "invalid_normals"
            } else {
                "missing_normals"
            };
            report
                .hints
                .block(code, json!({"mesh":mesh,"primitive":primitive}));
        }
    }
    let unused = used.iter().filter(|&&b| !b).count();
    report.add("invalid_normals", bad);
    report.add("zero_area_triangles", dead);
    report.add("unreferenced_vertices", unused);
    report.add("duplicate_vertices", repeated);
    // Rebuilding a missing normal would invalidate the authored tangent basis.
    report.repair_blocked |= g.tangents.is_some() && (g.normals.is_none() || bad > 0);
    if dead * 3 == g.indices.len() {
        report.add("empty_primitive", 1);
        report.repair_blocked = true;
    }
    let change = bad + dead + unused + repeated > 0 || g.normals.is_none();
    report.repair_blocked |= change && !can_edit;
    report.repair_possible |= change;
    change
}

fn analyze_inner(bytes: &[u8], dir: &Path, repair: bool) -> Result<(Value, Option<Vec<u8>>)> {
    let container = Glb::from_slice(bytes)?;
    let bin = container.bin.as_deref().context("missing BIN chunk")?;
    ensure!(
        bytes.len() == container.header.length as usize
            && container.json.len() + bin.len() + 28 == bytes.len(),
        "unexpected suffix or GLB chunk"
    );
    ensure!(
        container.json.len() <= JSON_LIMIT,
        "JSON chunk exceeds 8 MiB"
    );
    let doc = document(&container.json)?;
    let size = validate(&doc, bin.len())?;
    let raw: Value = serde_json::from_slice(&container.json)?;
    let mut report = Report::default();
    let image = images(&doc, bin, dir, &mut report)?;
    let counts = instances(&doc, &mut report)?;
    report.hints.document(&doc);
    if doc.animations().len() > 0 || doc.skins().len() > 0 {
        report.add("animated", 1);
        report.hints.block(
            "animated",
            json!({"animations":doc.animations().len(),"skins":doc.skins().len()}),
        );
        report.repair_blocked = true;
    }
    // Inspection needs only the JSON. Copy the original buffer only for a repair.
    let mut builder = Builder::new(raw, if repair { &bin[..size] } else { &[] });
    let mut materials = BTreeMap::new();
    for mesh in doc.meshes() {
        let mi = mesh.index();
        let start = report.scene_triangles;
        let active = counts[mi] != 0;
        for p in mesh.primitives() {
            let pi = p.index();
            report.primitives += 1;
            // Active image costs apply even when geometry inspection skips the topology.
            let bindings = p.material().index().map(|index| {
                let bindings = materials.entry(index).or_insert_with(|| {
                    let mut bindings = Bindings::default();
                    texcoords(&builder.doc["materials"][index], &mut bindings);
                    bindings
                });
                if active && !bindings.checked {
                    report.hints.material(&doc, p.material(), bindings);
                    bindings.checked = true;
                }
                bindings
            });
            if p.mode() != gltf::mesh::Mode::Triangles {
                report.repair_blocked = true;
                report.add("unsupported_topology", 1);
                if active {
                    report
                        .hints
                        .block("unsupported_topology", json!({"mesh":mi,"primitive":pi}));
                }
                continue;
            }
            if p.morph_targets().len() > 0 {
                report.add("morph_targets", 1);
                report.repair_blocked = true;
            }
            if p.get(&Semantic::Colors(0)).is_some() {
                report.add("vertex_colors", 1);
            }
            let g = read_geometry(&p, bin, &mut report)?;
            let obj = &builder.doc["meshes"][mi]["primitives"][pi];
            let mut textured = false;
            if let Some(bindings) = bindings {
                textured = !bindings.textures.is_empty();
                for &set in &bindings.sets {
                    let Some(uv) = p.get(&Semantic::TexCoords(set)) else {
                        report.add("missing_uv", 1);
                        if active {
                            report.hints.block(
                                "missing_uv",
                                json!({"mesh":mi,"primitive":pi,"texcoord":set}),
                            );
                        }
                        break;
                    };
                    if active && (!valid_uv(&uv) || uv.count() != g.positions.len()) {
                        report.hints.block(
                            "invalid_uv",
                            json!({"mesh":mi,"primitive":pi,"texcoord":set}),
                        );
                    }
                }
            }
            let can_edit = obj["attributes"].as_object().is_some_and(|a| {
                a.keys()
                    .all(|k| matches!(k.as_str(), "POSITION" | "NORMAL" | "TANGENT" | "TEXCOORD_0"))
            }) && obj.get("extensions").is_none();
            report.scene_triangles += (g.indices.len() / 3) * counts[mi];
            if active {
                report
                    .hints
                    .primitive(mi, &p, &g, bin, counts[mi], textured);
            }
            if classify(&g, &mut report, can_edit, active.then_some((mi, pi))) && repair {
                ensure!(
                    !report.repair_blocked,
                    "cannot safely repair mesh {mi} primitive {pi} with this structure"
                );
                builder.rebuild(mi, pi, &g)?;
                report.changed += 1;
            }
        }
        report
            .hints
            .mesh(mi, counts[mi], report.scene_triangles - start);
    }
    ensure!(report.instances != 0, "empty scene");
    report.hints.check_surface(report.has_surface);
    let output = if repair {
        ensure!(
            !report.repair_blocked,
            "repair requires static triangle geometry"
        );
        ensure!(report.changed > 0, "no supported repairs necessary");
        Some(builder.finish()?)
    } else {
        None
    };
    let summary = json!({"op":if repair{"repair"}else{"inspect"},"source_sha256":hash(bytes),"source_bytes":bytes.len(),
       "triangles":report.scene_triangles,"stored_triangles":report.triangles,"vertices":report.vertices,
       "mesh_instances":report.instances,"meshes":doc.meshes().len(),"primitives":report.primitives,
       "materials":doc.materials().len(),"textures":image,"boundary_edges":report.boundary,
       "repairable":report.repair_possible&&!report.repair_blocked,"issues":report.issues(),
       "static_glb":report.hints.summary(),"cost_drivers":report.hints.cost_drivers(),
       "changed_primitives":report.changed});
    Ok((summary, output))
}

pub(super) fn analyze(input: &Path, target: Option<&Path>) -> Result<Value> {
    let bytes = read(input, FILE_LIMIT)?;
    let dir = input.parent().context("missing GLB directory")?;
    let (mut value, output) =
        std::panic::catch_unwind(|| analyze_inner(&bytes, dir, target.is_some()))
            .map_err(|_| anyhow::anyhow!("invalid GLB structure"))??;
    drop(bytes);
    if let (Some(path), Some(data)) = (target, output) {
        let (after, _) = std::panic::catch_unwind(|| analyze_inner(&data, dir, false))
            .map_err(|_| anyhow::anyhow!("invalid repaired GLB"))??;
        ensure!(after["repairable"] == false, "incomplete repair");
        value["after"] = after;
        let mut file =
            fs::File::create_new(path).context("repair requires a fresh output filename")?;
        if let Err(error) = file.write_all(&data).and_then(|()| file.sync_all()) {
            drop(file);
            let _ = fs::remove_file(path);
            return Err(error.into());
        }
    }
    Ok(value)
}
