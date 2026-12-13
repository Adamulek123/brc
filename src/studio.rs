use crate::Scores;
use anyhow::Result;
use std::{
    fs,
    io::{BufWriter, Write},
    path::Path,
};

// A local, unpublished place. ModuleScripts are inert until explicitly required in Studio.
pub fn write(dir: &Path, scores: &Scores) -> Result<()> {
    let mut w = BufWriter::new(fs::File::create(dir.join("Benchmark.rbxlx"))?);
    write!(
        w,
        r#"<roblox version="4"><Item class="ReplicatedStorage" referent="RBX0"><Properties><string name="Name">ReplicatedStorage</string></Properties>
<Item class="ModuleScript" referent="RBX1"><Properties><string name="Name">Benchmark</string><ProtectedString name="Source"><![CDATA[{}]]></ProtectedString></Properties>"#,
        include_str!("../studio/Benchmark.luau")
    )?;
    let mut id = 2;
    for (key, record) in &scores.frames {
        let bytes = fs::read(dir.join(format!("{key}.json")))?;
        // Keep individual Studio string properties small even for RGBA textures.
        for (i, chunk) in bytes.chunks(180_000).enumerate() {
            let name = if i == 0 {
                format!("{key}-{}", record.packet)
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
    write!(w, "</Item></Item></roblox>")?;
    w.flush()?;
    Ok(())
}
