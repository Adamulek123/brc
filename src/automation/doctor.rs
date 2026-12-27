//! Read-only environment checks, plus an explicit CLI-only conversion probe.
use super::*;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

// Keep in sync with the runtime kit in scripts/kit.py.
const BRIDGE: [&str; 7] = [
    "scene_export.py",
    "scene_dynamics.py",
    "scene_lamps.py",
    "scene_materials.py",
    "material_audit.py",
    "light_fit.py",
    "cycles_device.py",
];

fn executable(path: &Path) -> bool {
    let Ok(meta) = path.metadata() else {
        return false;
    };
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        if meta.permissions().mode() & 0o111 == 0 {
            return false;
        }
    }
    meta.is_file()
}

fn blender_found() -> bool {
    let binary = scene::blender_program();
    let found = |p: &Path| {
        executable(p)
            || cfg!(windows) && p.extension().is_none() && executable(&p.with_extension("exe"))
    };
    if binary.components().count() > 1 {
        return found(&binary);
    }
    !binary.as_os_str().is_empty()
        && std::env::var_os("PATH")
            .is_some_and(|path| std::env::split_paths(&path).any(|p| found(&p.join(&binary))))
}

fn local_directory(meta: &fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        // Directory junctions are reparse points but are not necessarily symlinks.
        if meta.file_attributes() & 0x400 != 0 {
            return false;
        }
    }
    meta.is_dir()
}

pub(crate) fn run(probe: bool) -> Value {
    let start = Instant::now();
    let runs = match fs::symlink_metadata("runs") {
        Ok(meta) if local_directory(&meta) => "directory",
        Ok(_) => "blocked_or_redirected",
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => "absent",
        Err(_) => "inaccessible",
    };
    let runs_ok = matches!(runs, "directory" | "absent");
    let script = scene::blender_script();
    let missing: Vec<_> = BRIDGE
        .into_iter()
        .filter(|name| {
            !script.as_ref().is_ok_and(|s| {
                s.with_file_name(name)
                    .symlink_metadata()
                    .is_ok_and(|m| m.is_file() && m.len() > 0)
            })
        })
        .collect();
    let found = blender_found();
    let mut advice = Vec::new();
    if !missing.is_empty() {
        advice.push(
            "Restore the complete blender directory beside brc or set BRC_ROOT to a trusted kit.",
        );
    }
    if !found {
        advice.push("Set BLENDER to a Blender 4.5 executable for .blend files.");
    }
    let checks_ms = start.elapsed().as_millis();
    let result = probe.then(probe_installation);
    json!({"op":"doctor","version":env!("CARGO_PKG_VERSION"),"os":std::env::consts::OS,
        "arch":std::env::consts::ARCH,"native_glb":true,"runs":runs,
        "runs_advice":(!runs_ok).then_some("Use a writable project directory where runs is absent or a real directory, not a file or link."),
        "runs_write_tested":false,"blender_required":false,"blender_bridge":missing.is_empty(),
        "blender_bridge_missing":missing,"blender_executable_found":found,"blender_executed":false,
        "blender_advice":(!advice.is_empty()).then(|| advice.join(" ")),
        "gate_passed":runs_ok && result.as_ref().is_none_or(|r| r["passed"] == true),
        "checks_ms":checks_ms,"probe_cli":PROBE_CLI,"probe":result})
}

pub(crate) const PROBE_CLI: &str = "brc doctor --probe --json";

fn fixture() -> Result<Vec<u8>> {
    // One triangle and three +Z normals, as in the offline kit smoke test.
    let bin: Vec<u8> = [
        0f32, 0., 0., 1., 0., 0., 0., 1., 0., 0., 0., 1., 0., 0., 1., 0., 0., 1.,
    ]
    .into_iter()
    .flat_map(f32::to_le_bytes)
    .collect();
    let doc = json!({
        "asset":{"version":"2.0"}, "scenes":[{"nodes":[0]}], "nodes":[{"mesh":0}],
        "meshes":[{"primitives":[{"attributes":{"POSITION":0,"NORMAL":1}}]}],
        "buffers":[{"byteLength":72}],
        "bufferViews":[{"buffer":0,"byteLength":36},{"buffer":0,"byteOffset":36,"byteLength":36}],
        "accessors":[
            {"bufferView":0,"componentType":5126,"count":3,"type":"VEC3","min":[0,0,0],"max":[1,1,0]},
            {"bufferView":1,"componentType":5126,"count":3,"type":"VEC3"}
        ]
    });
    Ok(gltf::binary::Glb {
        header: gltf::binary::Header {
            magic: *b"glTF",
            version: 2,
            length: 0,
        },
        json: serde_json::to_vec(&doc)?.into(),
        bin: Some(bin.into()),
    }
    .to_vec()?)
}

fn convert(dir: &Path, exe: &Path) -> Result<Value> {
    use std::io::Write;
    let bytes = fixture()?;
    fs::File::create_new(dir.join("probe.glb"))?.write_all(&bytes)?;
    // Only the child changes directory. It sees neither the project's policy nor its runs.
    let output = std::process::Command::new(exe)
        .args([
            "optimize",
            "probe.glb",
            "--target",
            "roblox-mobile",
            "--json",
        ])
        .current_dir(dir)
        .output()
        .context("start brc optimize")?;
    let reply: Value = serde_json::from_slice(&output.stdout)
        .with_context(|| format!("invalid optimize response ({})", output.status))?;
    let fit = &reply["result"];
    ensure!(
        output.status.success()
            && reply["exit"] == 0
            && fit["gate_passed"] == true
            && fit["resource_passed"] == true,
        "mobile conversion failed ({}): {}",
        output.status,
        reply["error"]
            .as_str()
            .or_else(|| fit["next"].as_str())
            .unwrap_or("check resource and visual gates")
    );
    let selected = &fit["selected"];
    let module = Path::new(selected["module"].as_str().context("no selected module")?);
    let verified = verify::check(&path(Some(dir), module, "rbxmx", false)?, None)
        .context("verify selected module")?;
    ensure!(
        verified["gate_passed"] == true
            && verified["packet_valid"] == true
            && verified["triangles"][0] == 1,
        "unexpected verification result"
    );
    Ok(
        json!({"passed":true,"target":"roblox-mobile","source_sha256":hash(&bytes),
        "actual":selected["actual"],"limits":fit["limits"],"visual_passed":fit["gate_passed"],
        "resource_passed":fit["resource_passed"],"verify":verified}),
    )
}

fn disposable(parent: &Path, exe: &Path) -> Result<Value> {
    let stamp = SystemTime::now().duration_since(UNIX_EPOCH)?.as_nanos();
    let dir = parent
        .canonicalize()?
        .join(format!("brc-doctor-{}-{stamp}", std::process::id()));
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        fs::DirBuilder::new().mode(0o700).create(&dir)?;
    }
    #[cfg(not(unix))]
    fs::create_dir(&dir)?;
    // Clean only the directory we exclusively created, including partial child output.
    let mut result = convert(&dir, exe).unwrap_or_else(|e| json!({"passed":false,
        "error":format!("{e:#}"),"action":"Check temporary storage and permissions, then retry with a fresh trusted BRC kit."}));
    if let Err(e) = fs::remove_dir_all(&dir) {
        result["passed"] = false.into();
        result["cleanup_error"] = json!(format!(
            "Close files and inspect {} before removing it: {e}",
            dir.display()
        ));
    }
    Ok(result)
}

fn probe_installation() -> Value {
    let start = Instant::now();
    let mut result = std::env::current_exe().map_err(anyhow::Error::from)
        .and_then(|exe| disposable(&std::env::temp_dir(), &exe))
        .unwrap_or_else(|e| json!({"passed":false,"error":format!("{e:#}"),
            "action":"Check the brc executable and choose a writable temporary directory (TMP or TMPDIR)."}));
    result["elapsed_ms"] = json!(start.elapsed().as_millis());
    result
}

#[test]
fn failed_launch_removes_the_generated_input() -> Result<()> {
    let parent = crate::reserve_run(&std::env::temp_dir(), 1)?;
    let result = disposable(&parent, &parent.join("absent-brc"))?;
    assert_eq!(result["passed"], false);
    assert!(
        result["error"]
            .as_str()
            .unwrap()
            .contains("start brc optimize")
    );
    // Non-recursive removal also asserts that there are no leftovers.
    fs::remove_dir(parent)?;
    Ok(())
}
