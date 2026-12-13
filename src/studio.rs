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
    for (i, (key, record)) in scores.frames.iter().enumerate() {
        let bytes = fs::read_to_string(dir.join(format!("{key}.json")))?;
        write!(
            w,
            r#"<Item class="StringValue" referent="RBX{}"><Properties><string name="Name">{key}-{}</string><string name="Value"><![CDATA[{bytes}]]></string></Properties></Item>"#,
            i + 2,
            record.packet
        )?;
    }
    write!(w, "</Item></Item></roblox>")?;
    w.flush()?;
    Ok(())
}
