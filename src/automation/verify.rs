//! Verify only the compiler's canonical local module format. No XML evaluator
//! or Luau interpreter runs. An expected digest can pin the complete artifact.
use super::*;
use crate::studio::CHUNK_SIZE;
use base64::prelude::*;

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
