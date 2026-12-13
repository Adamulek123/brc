use anyhow::{Result, ensure};
use std::{
    collections::BTreeMap,
    fs,
    io::{BufWriter, Read, Write},
    path::Path,
    sync::mpsc::Receiver,
};

// Only names and hashes cross the channel. The writer streams closed files
// in the same lexical order as scores.json, regardless of render order.
pub fn pipeline(
    dir: &Path,
    cases: &[crate::Case],
    ready: Receiver<(String, String)>,
) -> Result<()> {
    let mut keys: Vec<_> = cases
        .iter()
        .flat_map(|case| case.frames.iter().map(|f| format!("{}/{f}", case.id)))
        .collect();
    keys.sort_unstable();
    let mut pending = BTreeMap::new();
    let mut written = 0;
    let packets = keys.iter().map_while(|key| {
        while !pending.contains_key(key) {
            let (id, hash) = ready.recv().ok()?;
            pending.insert(id, hash);
        }
        written += 1;
        Some((key.as_str(), pending.remove(key)?))
    });
    write(dir, packets)?;
    ensure!(written == keys.len(), "incomplete Studio place");
    Ok(())
}

// A local, unpublished place. ModuleScripts are inert until explicitly required in Studio.
pub fn write<'a>(
    dir: &Path,
    packets: impl IntoIterator<Item = (&'a str, impl AsRef<str>)>,
) -> Result<()> {
    embed(dir, packets, include_str!("../studio/Benchmark.luau"))
}

pub fn embed<'a>(
    dir: &Path,
    packets: impl IntoIterator<Item = (&'a str, impl AsRef<str>)>,
    module: &str,
) -> Result<()> {
    package(dir, packets, module, false)
}

pub fn game_module(dir: &Path, module: &str, digest: &str) -> Result<()> {
    package(dir, [("model/1", digest)], module, true)
}

fn package<'a>(
    dir: &Path,
    packets: impl IntoIterator<Item = (&'a str, impl AsRef<str>)>,
    module: &str,
    game: bool,
) -> Result<()> {
    ensure!(!module.contains("]]>"), "invalid module CDATA");
    let filename = if game {
        "Scene.rbxmx"
    } else {
        "Benchmark.rbxlx"
    };
    let mut w = BufWriter::with_capacity(512 * 1024, fs::File::create(dir.join(filename))?);
    if game {
        write!(
            w,
            r#"<roblox version="4"><Item class="ModuleScript" referent="RBX1"><Properties><string name="Name">CompiledScene</string><ProtectedString name="Source"><![CDATA[{module}]]></ProtectedString></Properties>"#
        )?;
    } else {
        write!(
            w,
            r#"<roblox version="4"><Item class="ReplicatedStorage" referent="RBX0"><Properties><string name="Name">ReplicatedStorage</string></Properties>
<Item class="ModuleScript" referent="RBX1"><Properties><string name="Name">Benchmark</string><ProtectedString name="Source"><![CDATA[{}]]></ProtectedString></Properties>"#,
            module
        )?;
    }
    let mut id = 2;
    let mut buffer = vec![0u8; 180_000];
    for (key, digest) in packets {
        let digest = digest.as_ref();
        let mut file = fs::File::open(dir.join(format!("{key}.json")))?;
        let len = usize::try_from(file.metadata()?.len())?;
        // Keep individual Studio string properties small even for RGBA textures.
        for i in 0..len.div_ceil(buffer.len()) {
            let size = (len - i * buffer.len()).min(buffer.len());
            let chunk = &mut buffer[..size];
            file.read_exact(chunk)?;
            let name = if i == 0 {
                format!("{key}-{digest}")
            } else {
                i.to_string()
            };
            write!(
                w,
                r#"<Item class="StringValue" referent="RBX{id}"><Properties><string name="Name">{name}</string><string name="Value"><![CDATA["#
            )?;
            w.write_all(chunk)?;
            write!(w, "]]></string></Properties>")?;
            if i > 0 {
                write!(w, "</Item>")?;
            }
            id += 1;
        }
        write!(w, "</Item>")?;
    }
    if !game {
        write!(w, "</Item>")?;
    }
    write!(w, "</Item></roblox>")?;
    w.flush()?;
    Ok(())
}
