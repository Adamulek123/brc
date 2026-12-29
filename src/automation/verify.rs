//! Verify the compiler's local modules and static GLBs without running code
//! or fetching resources. An expected digest pins the complete artifact.
use super::*;
use crate::studio::CHUNK_SIZE;
use base64::prelude::*;
use glam::Vec3;

// Serde structs also accept positional arrays. The player reads named fields.
struct Object<T>(T);

impl<'de, T: Deserialize<'de>> Deserialize<'de> for Object<T> {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        struct Named<T>(std::marker::PhantomData<T>);
        impl<'de, T: Deserialize<'de>> serde::de::Visitor<'de> for Named<T> {
            type Value = Object<T>;
            fn expecting(&self, out: &mut std::fmt::Formatter) -> std::fmt::Result {
                out.write_str("a scene object")
            }
            fn visit_map<M: serde::de::MapAccess<'de>>(
                self,
                map: M,
            ) -> Result<Self::Value, M::Error> {
                T::deserialize(serde::de::value::MapAccessDeserializer::new(map)).map(Object)
            }
        }
        d.deserialize_map(Named(std::marker::PhantomData))
    }
}

#[derive(Deserialize)]
struct Packet<'a> {
    version: u32,
    times: Vec<i32>,
    fps: f64,
    #[serde(borrow)]
    parts: Vec<Object<Part<'a>>>,
    #[serde(borrow)]
    maps: BTreeMap<&'a str, Object<Map<'a>>>,
}
#[derive(Deserialize)]
struct Part<'a> {
    #[serde(rename = "name", borrow)]
    _name: std::borrow::Cow<'a, str>,
    #[serde(rename = "double_sided")]
    _double_sided: bool,
    uv: Vec<[f32; 2]>,
    #[serde(borrow)]
    poses: Vec<&'a str>,
    keys: Vec<usize>,
    levels: Vec<Vec<u32>>,
}
#[derive(Deserialize)]
struct Map<'a> {
    size: usize,
    rgba: &'a str,
}

#[test]
fn module_chunk_size_matches_wire_format() {
    assert_eq!(CHUNK_SIZE, 180_000);
}

fn packet(xml: &str) -> Result<(String, bool, String)> {
    let body=xml.strip_prefix(r#"<roblox version="4"><Item class="ModuleScript" referent="RBX1"><Properties><string name="Name">CompiledScene</string><ProtectedString name="Source"><![CDATA["#).context("expected a BRC game module")?;
    let (tail, pack) = if let Some(tail) = body.strip_prefix(crate::pack::PLAYER) {
        (tail, true)
    } else {
        (
            body.strip_prefix("local runtimeOnly=true\n")
                .and_then(|s| s.strip_prefix(scene::PLAYER))
                .context("expected the current BRC runtime")?,
            false,
        )
    };
    let mut rest = tail
        .strip_prefix("]]></ProtectedString></Properties>")
        .context("invalid module source")?;
    let mut data = String::new();
    let mut expected = "";
    const END: &str = "</Item></Item></roblox>";
    const SUFFIX: &str = "]]></string></Properties>";
    for i in 0.. {
        let start = format!(
            r#"<Item class="StringValue" referent="RBX{}"><Properties><string name="Name">"#,
            i + 2
        );
        let (name, value) = rest
            .strip_prefix(&start)
            .and_then(|s| s.split_once(r#"</string><string name="Value"><![CDATA["#))
            .context("invalid module chunk")?;
        if i == 0 {
            expected = name
                .strip_prefix("model/1-")
                .context("missing packet digest")?;
            ensure!(
                expected.len() == 64 && expected.bytes().all(|c| c.is_ascii_hexdigit()),
                "malformed packet digest"
            );
        } else {
            ensure!(name == i.to_string(), "incorrect module chunk index");
        }
        let (chunk, end) = value.split_once(SUFFIX).context("unterminated chunk")?;
        ensure!(
            !chunk.is_empty()
                && chunk.len() <= CHUNK_SIZE
                && chunk.is_ascii()
                && !chunk.contains("]]>"),
            "invalid module chunk body"
        );
        data.push_str(chunk);
        rest = if i == 0 {
            end
        } else {
            end.strip_prefix("</Item>").context("invalid child chunk")?
        };
        if rest == END {
            break;
        }
        ensure!(
            chunk.len() == CHUNK_SIZE,
            "short non-final chunk or unexpected module content"
        );
    }
    let digest = hash(data.as_bytes());
    ensure!(digest == expected, "packet SHA-256 mismatch");
    Ok((data, pack, digest))
}

pub(super) fn check(p: &Path, expected: Option<String>) -> Result<Value> {
    let xml = read(p, 128 << 20)?;
    check_bytes(&xml, expected)
}

fn check_png(data: &[u8]) -> Result<(u32, u32)> {
    let mut cursor = std::io::Cursor::new(data);
    let mut options = png::DecodeOptions::default();
    options.set_ignore_checksums(false);
    options.set_skip_ancillary_crc_failures(false);
    let mut decoder = png::Decoder::new_with_options(&mut cursor, options);
    decoder.set_limits(png::Limits { bytes: 8 << 20 });
    let (w, h) = decoder.read_header_info()?.size();
    ensure!(w == h && (1..=1024).contains(&w), "invalid GLB map size");
    let mut reader = decoder.read_info()?;
    let info = reader.info();
    ensure!(
        info.animation_control.is_none()
            && info.frame_control.is_none()
            && info.trns.is_none()
            && info.bit_depth == png::BitDepth::Eight
            && info.color_type == png::ColorType::Rgb,
        "expected a static RGB8 PNG"
    );
    while reader.next_row()?.is_some() {}
    reader.finish()?;
    ensure!(cursor.position() == data.len() as u64, "trailing PNG data");
    Ok((w, h))
}

fn check_primitive(
    p: gltf::Primitive<'_>,
    bin: &[u8],
    textured: bool,
    vertex_view: usize,
    placements: &[glam::Mat4],
) -> Result<(usize, usize, Vec3, Vec3)> {
    use gltf::{
        Semantic,
        accessor::{DataType as T, Dimensions as D},
        buffer::Target,
    };
    let pos = p.get(&Semantic::Positions).context("missing positions")?;
    let index = p.indices().context("missing indices")?;
    let mapped = p.material().normal_texture().is_some();
    let attrs = 2 + usize::from(textured) + usize::from(mapped);
    let n = pos.count();
    ensure!(
        p.mode() == gltf::mesh::Mode::Triangles
            && p.morph_targets().len() == 0
            && p.material().index().is_some()
            && p.attributes().len() == attrs
            && glb::valid_indices(&index)
            && index.data_type() == T::U16
            && index.count().is_multiple_of(3)
            && index.count() <= 48_000
            && (3..=index.count()).contains(&n),
        "invalid static GLB primitive or triangle count"
    );
    let view = pos.view().context("missing GLB vertices")?;
    let elements = index.view().context("missing GLB indices")?;
    // Interleaved position + normal, with UVs for textures and tangents for normal maps.
    let stride = 24 + 8 * usize::from(textured) + 16 * usize::from(mapped);
    ensure!(
        view.index() == vertex_view
            && view.target() == Some(Target::ArrayBuffer)
            && view.stride() == Some(stride)
            && view.length() == n * stride
            && index.offset() == 0
            && elements.index() == view.index() + 1
            && elements.target() == Some(Target::ElementArrayBuffer)
            && elements.stride().is_none()
            && elements.length() == 2 * index.count(),
        "invalid GLB mesh views"
    );
    for (kind, a) in p.attributes() {
        let (offset, shape) = match kind {
            Semantic::Positions => (0, D::Vec3),
            Semantic::Normals => (12, D::Vec3),
            Semantic::TexCoords(0) if textured && glb::valid_uv(&a) => (24, D::Vec2),
            Semantic::Tangents if mapped => (32, D::Vec4),
            _ => bail!("unexpected GLB attribute"),
        };
        ensure!(
            a.count() == n
                && a.data_type() == T::F32
                && !a.normalized()
                && a.dimensions() == shape
                && a.offset() == offset
                && a.view().is_some_and(|v| v.index() == view.index()),
            "invalid GLB vertex attribute"
        );
    }
    let reader = p.reader(|_| Some(bin));
    let mut min = Vec3::splat(f32::INFINITY);
    let mut max = -min;
    let positions: Vec<_> = reader
        .read_positions()
        .context("positions")?
        .map(Vec3::from_array)
        .collect();
    for &v in &positions {
        ensure!(v.is_finite(), "non-finite GLB position");
        min = min.min(v);
        max = max.max(v);
    }
    let bounds = p.bounding_box();
    ensure!(
        min.to_array() == bounds.min && max.to_array() == bounds.max,
        "invalid position bounds"
    );
    // Local accessor bounds are independent of the scene bounds. Rotate
    // actual vertices, never the corners of a loose bounding box.
    if !placements.is_empty() {
        min = Vec3::splat(f32::INFINITY);
        max = -min;
    }
    let mut normals = reader.read_normals().context("normals")?;
    ensure!(
        normals.all(|v| Vec3::from_array(v).is_normalized()),
        "invalid GLB normal"
    );
    if textured {
        let uv = reader.read_tex_coords(0).context("UVs")?;
        ensure!(
            uv.into_f32().flatten().all(f32::is_finite),
            "invalid GLB UV"
        );
    }
    let mut signs = Vec::new();
    if mapped {
        let tangents = reader.read_tangents().context("tangents")?;
        for (t, normal) in tangents.zip(reader.read_normals().context("normals")?) {
            let axis = Vec3::from_slice(&t);
            ensure!(
                axis.is_normalized()
                    && t[3].abs() == 1.
                    && axis.dot(Vec3::from_array(normal)).abs() <= 1e-4,
                "invalid GLB tangent"
            );
            signs.push(t[3]);
        }
    }
    let mut used = vec![false; n];
    let mut ids = reader.read_indices().context("indices")?.into_u32();
    while let Some(a) = ids.next() {
        let b = ids.next().context("incomplete GLB triangle")?;
        let c = ids.next().context("incomplete GLB triangle")?;
        let ids = [a, b, c].map(|i| i as usize);
        for i in ids {
            *used.get_mut(i).context("GLB index out of range")? = true;
        }
        let [a, b, c] = ids.map(|i| positions[i].as_dvec3());
        ensure!(
            (b - a).cross(c - a) != glam::DVec3::ZERO,
            "collapsed GLB triangle"
        );
        for world in placements {
            let points = ids.map(|i| world.transform_point3(positions[i]));
            for p in points {
                ensure!(p.is_finite(), "non-finite world position");
                min = min.min(p);
                max = max.max(p);
            }
            let [a, b, c] = points.map(|p| p.as_dvec3());
            ensure!(
                (b - a).cross(c - a) != glam::DVec3::ZERO,
                "collapsed GLB triangle in world coordinates"
            );
        }
        if mapped {
            let [a, b, c] = ids.map(|i| signs[i]);
            ensure!(a == b && b == c, "inconsistent GLB tangent handedness");
        }
    }
    ensure!(used.into_iter().all(|v| v), "unused GLB vertex");
    Ok((n, index.count() / 3, min, max))
}

pub(super) fn check_glb(p: &Path, expected: Option<String>) -> Result<Value> {
    let bytes = read(p, 256 << 20)?;
    check_glb_bytes(&bytes, expected)
}

pub(crate) fn check_glb_bytes(bytes: &[u8], expected: Option<String>) -> Result<Value> {
    use crate::scene::structure::{GENERATOR, Graph};
    // gltf 1.4 subtracts the header size before checking the declared length.
    ensure!(
        bytes.len() >= 28 && bytes[8..12] == (bytes.len() as u32).to_le_bytes(),
        "invalid GLB length"
    );
    let file = gltf::binary::Glb::from_slice(bytes)?;
    let bin = file.bin.as_deref().context("missing GLB binary chunk")?;
    ensure!(
        file.json.len() <= 8 << 20
            && file.json.len().is_multiple_of(4)
            && bin.len().is_multiple_of(4)
            && file.json.len() + bin.len() + 28 == bytes.len(),
        "invalid GLB chunks"
    );
    let doc = glb::document(&file.json)?;
    let root = doc.as_json();
    let scene = doc.default_scene().context("missing default GLB scene")?;
    let graph = (root.asset.generator.as_deref() == Some(GENERATOR))
        .then(|| Graph::read(&doc))
        .transpose()?;
    ensure!(
        root.asset.version == "2.0"
            && root.animations.is_empty()
            && root.skins.is_empty()
            && root.cameras.is_empty()
            && root.extensions_used.is_empty()
            && root.extensions_required.is_empty()
            && root.scenes.len() == 1
            && root.samplers.is_empty()
            && !root.meshes.is_empty()
            && (graph.is_some()
                || (root
                    .meshes
                    .iter()
                    .all(|m| m.weights.is_none() && m.primitives.len() == 1)
                    && root.nodes.iter().all(|n| n.matrix.is_none()
                        && n.scale.is_none()
                        && n.rotation.is_none()
                        && n.translation.is_none())
                    && root.meshes.len() == root.nodes.len()
                    && scene.nodes().len() == root.nodes.len()
                    && scene.nodes().enumerate().all(|(i, n)| n.index() == i
                        && n.mesh().is_some_and(|m| m.index() == i)
                        && n.children().len() == 0
                        && n.weights().is_none()))),
        "expected a static BRC GLB scene"
    );
    let buffer = doc.buffers().next().context("missing GLB buffer")?;
    let len = buffer.length();
    ensure!(
        root.buffers.len() == 1
            && matches!(buffer.source(), gltf::buffer::Source::Bin)
            && len <= bin.len()
            && bin.len() - len <= 3
            && bin[len..].iter().all(|&b| b == 0),
        "invalid embedded GLB buffer"
    );
    let mut end = 0usize;
    for v in doc.views() {
        ensure!(
            v.offset() == end.next_multiple_of(4)
                && v.offset() <= len
                && v.length() > 0
                && v.length() <= len - v.offset()
                && bin[end..v.offset()].iter().all(|&b| b == 0),
            "invalid GLB buffer view"
        );
        end = v.offset() + v.length();
    }
    ensure!(end == len, "unused GLB buffer data");
    glb::validate_accessors(&doc, "missing GLB accessor view")?;
    let maps = root.images.len();
    ensure!(
        maps <= 3
            && root.textures.len() == maps
            && (1..=2).contains(&root.materials.len())
            && root.textures.iter().map(|t| t.source.value()).eq(0..maps),
        "invalid GLB texture bindings"
    );
    // The encoder omits maps represented by factors and shares the remaining images
    // between sidedness variants. Image zero can belong to any of the slots.
    let mut bindings = Vec::new();
    for m in doc.materials() {
        let pbr = m.pbr_metallic_roughness();
        let slots: Vec<_> = [
            pbr.base_color_texture()
                .map(|t| ("base_color", t.tex_coord(), t.texture().index())),
            pbr.metallic_roughness_texture()
                .map(|t| ("metallic_roughness", t.tex_coord(), t.texture().index())),
            m.normal_texture()
                .map(|t| ("normal", t.tex_coord(), t.texture().index())),
        ]
        .into_iter()
        .flatten()
        .collect();
        let [r, g, b, a] = pbr.base_color_factor();
        let factors = [r, g, b, pbr.metallic_factor(), pbr.roughness_factor()];
        ensure!(
            m.alpha_mode() == gltf::material::AlphaMode::Opaque
                && a == 1.
                && factors.into_iter().all(|x| (0.0..=1.0).contains(&x))
                && m.normal_texture().is_none_or(|t| t.scale() == 1.)
                && m.emissive_texture().is_none()
                && m.emissive_factor() == [0.; 3]
                && m.occlusion_texture().is_none()
                && m.extensions().is_none()
                && slots.len() == maps
                && slots
                    .iter()
                    .enumerate()
                    .all(|(i, &(_, uv, id))| uv == 0 && id == i)
                && (bindings.is_empty() || bindings == slots),
            "expected opaque BRC materials"
        );
        bindings = slots;
    }
    // Count each packed PNG once, excluding view padding. RGBA8 is one
    // decoded copy per image, independent of the module's separate maps.
    let mut channels = BTreeMap::new();
    let (mut png_bytes, mut rgba_bytes) = (0, 0);
    for (i, image) in root.images.iter().enumerate() {
        ensure!(
            image.uri.is_none()
                && image.mime_type.as_ref().is_some_and(|m| m.0 == "image/png")
                && image.buffer_view.is_some_and(|id| id.value() == i),
            "expected embedded PNG"
        );
        let view = doc.views().nth(i).context("invalid PNG view")?;
        ensure!(
            view.length() <= 8 << 20 && view.stride().is_none() && view.target().is_none(),
            "invalid PNG view size, stride or target"
        );
        let (w, h) = check_png(&bin[view.offset()..view.offset() + view.length()])?;
        let rgba = u64::from(w) * u64::from(h) * 4;
        png_bytes += view.length();
        rgba_bytes += rgba;
        channels.insert(
            bindings[i].0,
            json!({"width":w,"height":h,"png_bytes":view.length(),"rgba_bytes":rgba}),
        );
    }
    // The encoder appends one vertex/index pair per primitive after the images.
    // Distinct views and attribute offsets make every accessor single-use.
    ensure!(
        doc.views().len()
            == maps
                + 2 * root
                    .meshes
                    .iter()
                    .map(|m| m.primitives.len())
                    .sum::<usize>(),
        "unexpected GLB buffer view count"
    );
    let (mut vertices, mut triangles, mut accessors) = (0, 0, 0);
    let mut min = Vec3::splat(f32::INFINITY);
    let mut max = -min;
    let (mut mesh_parts, mut stored, mut stored_triangles) = (0, 0, 0);
    for mesh in doc.meshes() {
        let placements = graph
            .as_ref()
            .map_or(&[][..], |g| g.placements[mesh.index()].as_slice());
        let copies = placements.len().max(1);
        for primitive in mesh.primitives() {
            accessors += primitive.attributes().len() + 1;
            let (n, faces, lo, hi) =
                check_primitive(primitive, bin, maps != 0, maps + 2 * stored, placements)?;
            min = min.min(lo);
            max = max.max(hi);
            vertices += n * copies;
            triangles += faces * copies;
            stored += 1;
            stored_triangles += faces;
            mesh_parts += copies;
        }
        ensure!(
            vertices <= 4_000_000 && triangles <= 3_000_000,
            "GLB geometry exceeds inspection limits"
        );
    }
    ensure!(accessors == root.accessors.len(), "unused GLB accessor");
    // Opposite finite f32 endpoints can span more than f32::MAX.
    let dimensions = max.as_dvec3() - min.as_dvec3();
    let digest = hash(bytes);
    let mut result = json!({"op":"verify","glb_sha256":digest,"glb_bytes":bytes.len(),
        "bounds":{"space":"glb","min":min.to_array(),"max":max.to_array(),
            "dimensions":dimensions.to_array()},
        "glb_textures":{"channels":channels,"png_bytes":png_bytes,"rgba_bytes":rgba_bytes},
        "triangles":triangles,"mesh_parts":mesh_parts,"expected_sha256":expected,
        "gate_passed":expected.as_ref().is_none_or(|s| *s == digest),"visual_passed":null});
    if let Some(graph) = graph {
        result["structure"] = json!({"nodes":root.nodes.len(),"meshes":root.meshes.len(),
            "mesh_instances":graph.placements.iter().map(Vec::len).sum::<usize>(),
            "stored_primitives":stored,
            "stored_triangles":stored_triangles});
    }
    Ok(result)
}

pub(super) fn check_bytes(xml: &[u8], expected: Option<String>) -> Result<Value> {
    let digest = hash(xml);
    let (data, pack, packet_digest) = packet(std::str::from_utf8(xml)?)?;
    let module_size = xml.len();
    let mut answer = if pack {
        crate::pack::verify(data.as_bytes())?
    } else {
        scene_packet(&data)?
    };
    answer["op"] = json!("verify");
    answer["gate_passed"] = json!(expected.as_ref().is_none_or(|s| *s == digest));
    answer["expected_sha256"] = json!(expected);
    answer["module_sha256"] = json!(digest);
    answer["module_bytes"] = json!(module_size);
    answer["packet_bytes"] = json!(data.len());
    answer["packet_sha256"] = json!(packet_digest);
    answer["packet_valid"] = json!(true);
    answer["visual_passed"] = Value::Null;
    Ok(answer)
}

fn scene_packet(data: &str) -> Result<Value> {
    let Object(packet): Object<Packet> = serde_json::from_str(data)?;
    ensure!(
        packet.version == 1
            && packet.fps.is_finite()
            && packet.fps > 0.
            && !packet.parts.is_empty()
            && (1..=600).contains(&packet.times.len())
            && packet.times.windows(2).all(|t| t[1] > t[0]),
        "invalid scene packet"
    );
    let lods = packet.parts[0].0.levels.len();
    ensure!((1..=5).contains(&lods), "invalid LOD count");
    let mut triangles = vec![0usize; lods];
    let mut pieces = vec![0usize; lods];
    let mut changes = vec![false; packet.times.len() - 1];
    let mut different_endpoints = 0;
    let mut max_delta_squared = 0i64;
    for Object(part) in &packet.parts {
        let n = part.uv.len();
        ensure!(
            n > 0 && part.uv.iter().flatten().all(|x| x.is_finite()) && part.levels.len() == lods,
            "invalid vertices or LODs"
        );
        ensure!(
            part.keys.len() == packet.times.len()
                && part.keys.iter().all(|k| (1..=part.poses.len()).contains(k)),
            "invalid pose key"
        );
        let mut pose_ids = Vec::with_capacity(part.poses.len());
        for pose in &part.poses {
            ensure!(
                BASE64_STANDARD.decode(pose)?.len() == n * 12,
                "invalid pose length"
            );
            if !changes.is_empty() {
                pose_ids.push(hash(pose.as_bytes()));
            }
        }
        // Scene.luau stores three signed little-endian position components,
        // followed by the normal. Count each changed sample interval once.
        let first = part.keys[0];
        let last = *part.keys.last().unwrap();
        for (changed, keys) in changes.iter_mut().zip(part.keys.windows(2)) {
            *changed |= keys[0] != keys[1] && pose_ids[keys[0] - 1] != pose_ids[keys[1] - 1];
        }
        if first != last {
            let a = BASE64_STANDARD.decode(part.poses[first - 1])?;
            let b = BASE64_STANDARD.decode(part.poses[last - 1])?;
            different_endpoints += usize::from(a != b);
            for (start, end) in a.chunks_exact(12).zip(b.chunks_exact(12)) {
                let component = |bytes: &[u8], i: usize| {
                    i64::from(i16::from_le_bytes([bytes[i], bytes[i + 1]]))
                };
                let squared = (0..3)
                    .map(|k| (component(start, 2 * k) - component(end, 2 * k)).pow(2))
                    .sum();
                max_delta_squared = max_delta_squared.max(squared);
            }
        }
        for (i, indices) in part.levels.iter().enumerate() {
            ensure!(
                !indices.is_empty()
                    && indices.len().is_multiple_of(3)
                    && indices.iter().all(|&x| (x as usize) < n),
                "invalid triangle indices"
            );
            triangles[i] += indices.len() / 3;
            pieces[i] += scene::resources::pieces(indices.len());
        }
        if part.keys.len() == 1 {
            let mut used = vec![false; n];
            for &id in part.levels.iter().flatten() {
                used[id as usize] = true;
            }
            ensure!(used.into_iter().all(|v| v), "unused static vertex");
        }
    }
    let mut rgba = 0;
    const REQUIRED: [&str; 4] = ["ColorMap", "NormalMap", "MetalnessMap", "RoughnessMap"];
    for name in REQUIRED {
        ensure!(packet.maps.contains_key(name), "missing {name}");
    }
    for (name, Object(map)) in &packet.maps {
        let size = map.size;
        ensure!(
            (*name == "EmissiveMask" || REQUIRED.contains(name))
                && (1..=1024).contains(&size)
                && BASE64_STANDARD.decode(map.rgba)?.len() == size * size * 4,
            "invalid {name} map"
        );
        rgba += size * size * 4;
    }
    Ok(
        json!({"kind":"scene","texture_rgba_bytes":rgba,"triangles":triangles,
        "mesh_parts_by_lod":pieces,"frames":packet.times.len(),
        "sample_frames":packet.times,"fps":packet.fps,
        "duration_seconds":(f64::from(*packet.times.last().unwrap())-f64::from(packet.times[0]))/packet.fps,
        "sampled_poses":{"changed_intervals":changes.into_iter().filter(|v|*v).count(),
            "parts_with_different_endpoints":different_endpoints,
            "max_endpoint_delta_model_units":(max_delta_squared as f64).sqrt()/16383.}}),
    )
}

#[test]
fn scene_requires_named_records_and_typed_part_fields() {
    let map = json!({"size":1,"rgba":"AAAAAA=="});
    let part = json!({"name":"A\"B","double_sided":false,"uv":[[0,0],[1,0],[0,1]],
        "poses":[BASE64_STANDARD.encode([0; 36])],"keys":[1],"levels":[[0,1,2]]});
    let scene = json!({"version":1,"times":[0],"parts":[part],"fps":24,
        "maps":{"ColorMap":map,"MetalnessMap":map,"RoughnessMap":map,"NormalMap":map}});
    scene_packet(&scene.to_string()).unwrap();

    let mut sparse = scene.clone();
    sparse["parts"][0]["uv"] = json!([[0, 0], [1, 0], [0, 1], [1, 1]]);
    sparse["parts"][0]["poses"] = json!([BASE64_STANDARD.encode([0; 48])]);
    assert_eq!(
        scene_packet(&sparse.to_string()).unwrap_err().to_string(),
        "unused static vertex"
    );
    sparse["parts"][0]["levels"] = json!([[0, 1, 2], [1, 2, 3]]);
    scene_packet(&sparse.to_string()).unwrap();

    let mut motion = scene.clone();
    motion["fps"] = json!(23.976);
    motion["times"] = json!([4, 7, 10]);
    motion["parts"][0]["keys"] = json!([1, 2, 1]);
    let mut moved = [0; 36];
    moved[0..2].copy_from_slice(&16383i16.to_le_bytes());
    motion["parts"][0]["poses"] = json!([
        BASE64_STANDARD.encode([0; 36]),
        BASE64_STANDARD.encode(moved)
    ]);
    let check = scene_packet(&motion.to_string()).unwrap();
    assert_eq!(check["sampled_poses"]["changed_intervals"], 2);
    assert_eq!(check["sampled_poses"]["parts_with_different_endpoints"], 0);
    assert_eq!(check["duration_seconds"], json!(6. / 23.976));
    motion["parts"][0]["keys"] = json!([1, 1, 2]);
    let check = scene_packet(&motion.to_string()).unwrap();
    assert_eq!(check["sampled_poses"]["max_endpoint_delta_model_units"], 1.);
    motion["fps"] = json!(0);
    assert!(scene_packet(&motion.to_string()).is_err());
    let positional = json!([1, [0], 24, [part], scene["maps"]]);
    assert!(scene_packet(&positional.to_string()).is_err());
    let mut invalid = scene.clone();
    invalid["maps"]["ColorMap"] = json!([1, "AAAAAA=="]);
    assert!(scene_packet(&invalid.to_string()).is_err());
    let mut invalid = scene;
    invalid["parts"][0] = json!([
        part["name"],
        false,
        part["uv"],
        part["poses"],
        part["keys"],
        part["levels"]
    ]);
    assert!(scene_packet(&invalid.to_string()).is_err());
    for (field, wrong) in [("name", json!(1)), ("double_sided", json!("false"))] {
        invalid["parts"][0] = part.clone();
        invalid["parts"][0].as_object_mut().unwrap().remove(field);
        assert!(scene_packet(&invalid.to_string()).is_err());
        invalid["parts"][0][field] = wrong;
        assert!(scene_packet(&invalid.to_string()).is_err());
    }
}
