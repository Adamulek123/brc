//! A disposable, verified local Studio preview. Never execute the input.
use super::*;
use std::io::Write;

pub(crate) fn preview(input: &Path, output: Option<PathBuf>, freeze_static: bool) -> Result<Value> {
    let output = output.unwrap_or_else(|| input.with_extension("rbxlx"));
    let output_name = output
        .to_str()
        .context("preview output path must be UTF-8")?;
    let destination = path(None, &output, "rbxlx", true)?;
    let source = path(None, input, "rbxmx", false)?;
    // Verify the exact bytes that will be embedded, even if the source is replaced.
    let bytes = read(&source, 128 << 20)?;
    let check = verify::check_bytes(&bytes, None).context("brc verify failed")?;
    ensure!(
        !freeze_static || check["kind"] == "scene",
        "--freeze-static only applies to scenes"
    );
    let frames = check["frames"]
        .as_u64()
        .filter(|n| *n > 0)
        .context("missing frame count")?;
    let item = std::str::from_utf8(&bytes)?
        .strip_prefix(r#"<roblox version="4">"#)
        .and_then(|xml| xml.strip_suffix("</roblox>"))
        .context("invalid module envelope")?;
    let client = include_str!("../../studio/Preview.client.luau");
    let mut file = fs::File::create_new(&destination)
        .with_context(|| format!("Cannot create {output_name}. Choose a new --output"))?;
    let result = write!(
        file,
        r#"<roblox version="4"><Item class="Players" referent="Players"><Properties><bool name="CharacterAutoLoads">false</bool></Properties></Item>
<Item class="Lighting" referent="Lighting"><Properties><float name="EnvironmentSpecularScale">0.65</float><float name="EnvironmentDiffuseScale">0.5</float></Properties></Item>
<Item class="ReplicatedStorage" referent="Storage"><Properties><string name="Name">ReplicatedStorage</string></Properties>{item}</Item>
<Item class="ReplicatedFirst" referent="First"><Item class="LocalScript" referent="Preview"><Properties>
<string name="Name">BRCPreview</string><ProtectedString name="Source"><![CDATA[local frames = {frames}
local freezeStatic = {freeze_static}
{client}]]></ProtectedString></Properties></Item></Item></roblox>"#
    );
    drop(file);
    if let Err(error) = result {
        let _ = fs::remove_file(&destination);
        return Err(error.into());
    }
    Ok(
        json!({"op":"preview","gate_passed":true,"output":output_name,"module_sha256":check["module_sha256"],
        "frames":frames,"kind":check["kind"],"freeze_static":freeze_static,"studio_opened":false}),
    )
}
