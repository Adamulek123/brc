//! A single import set for an optional client-side quality menu.
use super::{Budget, Policy, initial_policy, project, read_policy};
use crate::{automation, fit, hash, output_dir, scene};
use anyhow::{Context, Result, ensure};
use serde::Serialize;
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
};

const TIERS: [&str; 3] = ["Low", "Medium", "High"];

#[derive(clap::Args, Serialize)]
pub(crate) struct Options {
    /// Opaque GLB, trusted saved Blender scene, or folder of GLBs.
    input: PathBuf,
    /// Profile names in brc.json (built-in limits if absent).
    #[arg(long, default_value = "compact")]
    low: String,
    #[arg(long, default_value = "tight")]
    medium: String,
    #[arg(long, default_value = "standard")]
    high: String,
    /// Inspect inputs and resolved caps without producing files.
    #[arg(long)]
    plan: bool,
}

fn asset_id(name: &str) -> String {
    let stem = Path::new(name)
        .file_stem()
        .unwrap_or_default()
        .to_string_lossy();
    let slug: String = stem
        .chars()
        .take(48)
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' {
                c
            } else {
                '_'
            }
        })
        .collect();
    format!("{slug}_{}", &hash(name.as_bytes())[..12])
}

impl Budget {
    fn covers(self, other: Budget) -> bool {
        self.triangles >= other.triangles
            && self.texture_bytes >= other.texture_bytes
            && self.packet_bytes >= other.packet_bytes
            && self.parts >= other.parts
    }
    fn fits(self, actual: &Value) -> bool {
        [
            ("triangles", self.triangles as u64),
            ("texture_rgba_bytes", self.texture_bytes),
            ("packet_bytes", self.packet_bytes),
            ("mesh_parts", self.parts),
        ]
        .iter()
        .all(|(key, cap)| actual[key].as_u64().is_some_and(|cost| cost <= *cap))
    }
}

impl Options {
    fn limits(&self) -> Result<[Budget; 3]> {
        let path = Path::new("brc.json");
        let profiles = match path.symlink_metadata() {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                serde_json::from_value::<Policy>(initial_policy())?.profiles
            }
            _ => Policy::parse(&read_policy(path)?)?.profiles,
        };
        let get = |name: &str| -> Result<Budget> {
            let b = *profiles.get(name).with_context(|| {
                format!("unknown variant profile {name:?}. Check brc.json or use brc init in a new project")
            })?;
            ensure!(
                (16..=16000).contains(&b.triangles)
                    && b.texture_bytes > 0
                    && b.packet_bytes > 0
                    && b.parts > 0,
                "{name}: expected 16..16000 triangles and positive caps"
            );
            Ok(b)
        };
        let budgets = [get(&self.low)?, get(&self.medium)?, get(&self.high)?];
        ensure!(
            budgets.windows(2).all(|p| p[1].covers(p[0])),
            "Low, Medium and High must have nondecreasing limits for triangles, textures, parts and packet bytes"
        );
        Ok(budgets)
    }

    pub(super) fn run(self) -> Result<Value> {
        let limits = self.limits()?;
        crate::mcp::outputs(&std::env::current_dir()?.canonicalize()?)?;
        project::check_path(&self.input)?;
        let folder = self.input.is_dir();
        let models = if folder {
            project::discover(&self.input)?
        } else {
            ensure!(
                self.input.is_file()
                    && self.input.extension().is_some_and(
                        |e| e.eq_ignore_ascii_case("glb") || e.eq_ignore_ascii_case("blend")
                    ),
                "expected a GLB, .blend or folder of static GLBs"
            );
            BTreeMap::from([(
                self.input
                    .file_name()
                    .and_then(|n| n.to_str())
                    .context("expected UTF-8 filename")?
                    .to_owned(),
                self.input,
            )])
        };
        let mut report = json!({
            "op":"variants", "plan":self.plan,
            "profiles":{"Low":self.low,"Medium":self.medium,"High":self.high},
            "limits":{"Low":limits[0],"Medium":limits[1],"High":limits[2]}, "assets":{}
        });
        let mut sources = BTreeMap::<String, Value>::new();
        let mut builds = Builds::default();
        if !self.plan {
            builds.dir = output_dir(None)?;
            fs::create_dir(builds.dir.join("Import"))?;
            report["directory"] = json!(builds.dir);
        }
        let mut ok = true;
        for (name, path) in models {
            let id = asset_id(&name);
            ensure!(
                report["assets"].get(&id).is_none(),
                "asset name collision, rename {name}"
            );
            let mut row = json!({"source":name});
            let result = (|| -> Result<()> {
                let key = if !folder
                    && path
                        .extension()
                        .is_some_and(|e| e.eq_ignore_ascii_case("blend"))
                {
                    row["source_sha256"] = json!(scene::digest_file(&path)?);
                    id.clone()
                } else {
                    let Some(key) = project::checked_identity(&path, &mut row)? else {
                        anyhow::bail!("{}", row["next"].as_str().unwrap_or("unsupported input"))
                    };
                    key
                };
                if !self.plan {
                    if let Some(tiers) = sources.get(&key) {
                        row["tiers"] = tiers.clone();
                    } else {
                        let tiers = builds.fit(&path, &id, limits)?;
                        sources.insert(key, tiers.clone());
                        row["tiers"] = tiers;
                    }
                    ok &= TIERS.iter().all(|t| row["tiers"][t]["model"].is_string());
                }
                Ok(())
            })();
            if let Err(error) = result {
                ok = false;
                row["error"] = json!(format!("{error:#}"));
            }
            report["assets"][id] = row;
        }
        report["gate_passed"] = json!((!self.plan || !ok).then_some(ok));
        if !self.plan {
            report["fits"] = json!(builds.fits);
            report["unique_models"] = json!(builds.names.len());
            builds.write_catalog(&report["assets"])?;
            fs::write(
                builds.dir.join("variants.json"),
                serde_json::to_vec_pretty(&report)?,
            )?;
        }
        Ok(report)
    }
}

#[derive(Default)]
struct Builds {
    dir: PathBuf,
    fits: usize,
    names: BTreeMap<String, String>,
}

impl Builds {
    fn fit(&mut self, path: &Path, id: &str, limits: [Budget; 3]) -> Result<Value> {
        let mut tiers = json!({});
        let mut group = scene::FitGroup::default();
        let mut previous: Option<(Budget, Value)> = None;
        // A verified, higher-detail selection can satisfy a smaller cap too.
        for (tier, budget) in TIERS.into_iter().zip(limits).rev() {
            if let Some((old, row)) = &previous
                && (*old == budget || budget.fits(&row["actual"]))
            {
                tiers[tier] = row.clone();
                continue;
            }
            let mut spec = serde_json::to_value(budget)?;
            spec["input"] = json!(path);
            spec["format"] = json!("glb");
            self.fits += 1;
            let fit = serde_json::from_value::<fit::Fit>(spec)?.optimized(false, false);
            let mut trial = fit.execute(true, None, &mut group)?;
            let selected = &trial["selected"];
            let row = if selected.is_null() {
                let diagnosis = crate::diagnosis::rejected(&trial);
                json!({"rejected":trial["candidates"].take(),"next":diagnosis["action"],"diagnosis":diagnosis})
            } else {
                ensure!(
                    trial["gate_passed"] == true && budget.fits(&selected["actual"]),
                    "unverified selection"
                );
                let digest = selected["glb_sha256"]
                    .as_str()
                    .context("missing GLB digest")?;
                let model = if let Some(name) = self.names.get(digest) {
                    name.clone()
                } else {
                    let name = format!("{id}_{tier}_{}", &digest[..12]);
                    let source = Path::new(selected["glb"].as_str().context("missing GLB")?);
                    let check = automation::run(
                        &json!({"op":"verify","input":source,"sha256":digest}),
                        None,
                    )?;
                    ensure!(
                        check["gate_passed"] == true
                            && check["triangles"] == selected["actual"]["triangles"]
                            && check["mesh_parts"] == selected["actual"]["mesh_parts"],
                        "GLB verification failed"
                    );
                    let bytes = fs::read(source)?;
                    ensure!(hash(&bytes) == digest, "GLB changed during staging");
                    fs::write(self.dir.join("Import").join(format!("{name}.glb")), bytes)?;
                    self.names.insert(digest.to_owned(), name.clone());
                    name
                };
                json!({
                    "model":model, "sha256":digest, "actual":selected["actual"],
                    "metrics":selected["metrics"], "decisions":selected["decisions"],
                    "evidence":selected["evidence"], "issue_counts":selected["issue_counts"],
                    "material_blocker_count":selected["material_blocker_count"]
                })
            };
            previous = Some((budget, row.clone()));
            tiers[tier] = row;
        }
        let mut lower = None;
        for tier in TIERS {
            if tiers[tier]["model"].is_string() {
                lower = Some(tier)
            } else {
                tiers[tier]["fallback"] = json!(lower)
            }
        }
        Ok(tiers)
    }

    fn write_catalog(&self, assets: &Value) -> Result<()> {
        // Keys and filenames are restricted to ASCII letters, digits, hyphens and underscores.
        let mut catalog = String::from("local catalog = {\n");
        for (id, asset) in assets.as_object().unwrap() {
            catalog.push_str(&format!("[\"{id}\"] = {{"));
            for tier in TIERS {
                if let Some(name) = asset["tiers"][tier]["model"].as_str() {
                    catalog.push_str(&format!("{tier}=\"{name}\","));
                }
            }
            catalog.push_str("},\n");
        }
        catalog.push_str("}\n");
        catalog.push_str(include_str!("../../studio/Quality.luau"));
        ensure!(!catalog.contains("]]>"), "invalid module CDATA");
        fs::write(
            self.dir.join("BRCQuality.rbxmx"),
            format!(
                r#"<roblox version="4"><Item class="ModuleScript" referent="RBX1"><Properties><string name="Name">BRCQuality</string><ProtectedString name="Source"><![CDATA[{catalog}]]></ProtectedString></Properties></Item></roblox>"#
            ),
        )?;
        fs::write(
            self.dir.join("QualityMenu.client.luau"),
            include_str!("../../studio/QualityMenu.client.luau"),
        )?;
        Ok(())
    }
}
