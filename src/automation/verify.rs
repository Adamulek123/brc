//! Verify only the compiler's canonical local module format. No XML evaluator
//! or Luau interpreter runs. An expected digest can pin the complete artifact.
use super::*;
use base64::prelude::*;

#[derive(Deserialize)]
struct Packet<'a> {
    version: u32,
    times: Vec<i32>,
    #[serde(borrow)]
    parts: Vec<Part<'a>>,
    #[serde(borrow)]
    maps: BTreeMap<&'a str, Map<'a>>,
}
#[derive(Deserialize)]
struct Part<'a> {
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
    const MAX: usize = 180_000;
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
            !chunk.is_empty() && chunk.len() <= MAX && chunk.is_ascii() && !chunk.contains("]]>"),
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
            chunk.len() == MAX,
            "short non-final chunk or unexpected module content"
        );
    }
    let digest = hash(data.as_bytes());
    ensure!(digest == expected, "packet SHA-256 mismatch");
    Ok((data, pack, digest))
}

pub(super) fn check(p: &Path, expected: Option<String>) -> Result<Value> {
    let xml = read(p, 128 << 20)?;
    let digest = hash(&xml);
    let (data, pack, packet_digest) = packet(std::str::from_utf8(&xml)?)?;
    let module_size = xml.len();
    drop(xml);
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
    let packet: Packet = serde_json::from_str(data)?;
    ensure!(
        packet.version == 1
            && !packet.parts.is_empty()
            && (1..=600).contains(&packet.times.len())
            && packet.times.windows(2).all(|t| t[1] > t[0]),
        "invalid scene packet"
    );
    let lods = packet.parts[0].levels.len();
    ensure!((1..=5).contains(&lods), "invalid LOD count");
    let mut triangles = vec![0usize; lods];
    let mut pieces = vec![0usize; lods];
    for part in &packet.parts {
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
        for pose in &part.poses {
            ensure!(
                BASE64_STANDARD.decode(pose)?.len() == n * 12,
                "invalid pose length"
            );
        }
        for (i, indices) in part.levels.iter().enumerate() {
            ensure!(
                !indices.is_empty()
                    && indices.len().is_multiple_of(3)
                    && indices.iter().all(|&x| (x as usize) < n),
                "invalid triangle indices"
            );
            triangles[i] += indices.len() / 3;
            pieces[i] += indices.len().div_ceil(48_000);
        }
    }
    let mut rgba = 0;
    for name in ["ColorMap", "NormalMap", "MetalnessMap", "RoughnessMap"] {
        ensure!(packet.maps.contains_key(name), "missing {name}");
    }
    for (name, map) in &packet.maps {
        let size = map.size;
        ensure!(
            matches!(
                *name,
                "ColorMap" | "NormalMap" | "MetalnessMap" | "RoughnessMap" | "EmissiveMask"
            ) && (1..=1024).contains(&size)
                && BASE64_STANDARD.decode(map.rgba)?.len() == size * size * 4,
            "invalid {name} map"
        );
        rgba += size * size * 4;
    }
    Ok(
        json!({"kind":"scene","texture_rgba_bytes":rgba,"triangles":triangles,
        "mesh_parts_by_lod":pieces,"frames":packet.times.len()}),
    )
}
