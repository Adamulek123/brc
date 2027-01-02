//! Fit jobs share only this request's decoded GLB or evaluated Blender stages.
use super::*;
use std::path::PathBuf;
mod refine;

// Cluster compatible draws without crossing potentially coincident surfaces.
// Bounds come from the actual quantized positions. A one-unit guard absorbs
// float conversion noise. Keep the order of every pair of transparent draws.
pub(super) fn cluster(parts: &mut [Part], opaque: &[bool]) -> Result<()> {
    // At most 8,000 triangle boxes and 512² dependency bits. A large
    // component can enclose many others without touching any of them.
    // Pruning collapsed triangles can leave unused rows in packed poses.
    if !(3..=512).contains(&parts.len())
        || parts.iter().map(|p| p.uv.len()).sum::<usize>() > 48_000
        || parts.iter().map(|p| p.levels[0].len()).sum::<usize>() > 24_000
    {
        return Ok(());
    }
    type Bounds = ([i32; 3], [i32; 3]);
    let overlap =
        |a: &Bounds, b: &Bounds| (0..3).all(|k| a.0[k] <= b.1[k] + 1 && b.0[k] <= a.1[k] + 1);
    let mut bounds = Vec::with_capacity(parts.len());
    let mut faces = Vec::with_capacity(parts.len());
    for p in parts.iter() {
        let mut lo = [i32::MAX; 3];
        let mut hi = [i32::MIN; 3];
        let data = BASE64_STANDARD.decode(&p.poses[0])?;
        let mut boxes = Vec::with_capacity(p.levels[0].len() / 3);
        for tri in p.levels[0].chunks_exact(3) {
            let mut min = [i32::MAX; 3];
            let mut max = [i32::MIN; 3];
            for &id in tri {
                for axis in 0..3 {
                    let i = id as usize * 12 + axis * 2;
                    let v = i16::from_le_bytes([data[i], data[i + 1]]) as i32;
                    min[axis] = min[axis].min(v);
                    max[axis] = max[axis].max(v);
                }
            }
            for axis in 0..3 {
                lo[axis] = lo[axis].min(min[axis]);
                hi[axis] = hi[axis].max(max[axis]);
            }
            boxes.push((min, max));
        }
        bounds.push((lo, hi));
        faces.push(boxes);
    }
    let mut dependencies = vec![[0u64; 8]; parts.len()];
    let mut before = vec![0usize; parts.len()];
    for b in 0..parts.len() {
        for a in 0..b {
            if (!opaque[parts[a].material] && !opaque[parts[b].material])
                || (overlap(&bounds[a], &bounds[b])
                    && faces[a]
                        .iter()
                        .any(|u| overlap(u, &bounds[b]) && faces[b].iter().any(|v| overlap(u, v))))
            {
                dependencies[b][a / 64] |= 1 << (a % 64);
                before[b] += 1;
            }
        }
    }
    let blocks = |a: usize, b: usize| dependencies[b][a / 64] & (1 << (a % 64)) != 0;
    let kind = |i: usize| opaque[parts[i].material].then_some(parts[i].double_sided);
    let mut order = Vec::with_capacity(parts.len());
    let mut current = None;
    for _ in 0..parts.len() {
        // Prefer continuing an opaque run. Otherwise take the earliest ready draw.
        let a = (0..parts.len())
            .filter(|&i| before[i] == 0)
            .min_by_key(|&i| current.is_some() && kind(i) != current)
            .context("invalid static draw ordering")?;
        current = kind(a);
        before[a] = usize::MAX;
        order.push(a);
        for (b, n) in before.iter_mut().enumerate().skip(a + 1) {
            if blocks(a, b) {
                *n -= 1;
            }
        }
    }
    let groups = |indices: &[usize]| {
        indices
            .windows(2)
            .filter(|pair| kind(pair[0]).is_some() && kind(pair[0]) == kind(pair[1]))
            .count()
    };
    if groups(&order) > groups(&(0..parts.len()).collect::<Vec<_>>()) {
        let mut dest = vec![0; parts.len()];
        for (to, from) in order.into_iter().enumerate() {
            dest[from] = to;
        }
        for i in 0..parts.len() {
            while dest[i] != i {
                let j = dest[i];
                parts.swap(i, j);
                dest.swap(i, j);
            }
        }
    }
    Ok(())
}

// Static fit positions are already in one normalized coordinate system.
// The pose stride is 12 bytes, so each Base64 string ends on a full triple.
pub(super) fn merge_static(mut parts: Vec<Part>, opaque: &[bool], pool: bool) -> Vec<Part> {
    // A single opaque material can alternate paired faces and two-sided
    // shells on every object. Preserve the existing fit's stable grouping
    // by sidedness under part pressure. Never reorder different materials.
    if pool
        && let Some(first) = parts.first()
        && opaque[first.material]
        && parts.iter().all(|p| p.material == first.material)
    {
        let side = first.double_sided;
        parts.sort_by_key(|p| p.double_sided != side);
    }
    let mut out: Vec<Part> = Vec::new();
    for mut part in parts {
        if !opaque[part.material] {
            out.push(part);
            continue;
        }
        // Keep potentially overlapping materials in draw order.
        // Their UVs already address a common atlas.
        if let Some(dst) = out.last_mut()
            && opaque[dst.material]
            && dst.double_sided == part.double_sided
            && (pool || dst.material == part.material)
            && dst.levels[0].len() + part.levels[0].len() <= 48_000
        {
            let offset = dst.uv.len() as u32;
            if dst.ranges.is_empty() {
                dst.ranges
                    .push((dst.levels[0].len() / 3, dst.material, dst.name.clone()));
            }
            dst.levels[0].extend(part.levels[0].iter().map(|&v| v + offset));
            dst.ranges
                .push((dst.levels[0].len() / 3, part.material, part.name));
            dst.uv.append(&mut part.uv);
            dst.poses[0].push_str(&part.poses[0]);
        } else {
            out.push(part);
        }
    }
    out
}

// One fit group shares source objects and material order across atlas trials.
pub(super) struct Geometry {
    pub layout: Option<std::sync::Arc<structure::Layout>>,
    pub source: usize,
    pub parts: Vec<Part>,
    pub issues: Vec<Value>,
}

pub(super) fn small(parts: &[Part], issues: &[Value]) -> bool {
    // At most one static pose and one level. Bound the retained clone,
    // including names and the generated per-object diagnostic strings.
    if parts.len() > 128 || issues.len() > 128 {
        return false;
    }
    let bytes = parts
        .iter()
        .map(|p| 512 + p.name.len() + p.uv.len() * 8 + p.levels[0].len() * 4 + p.poses[0].len())
        .sum::<usize>();
    bytes <= 768 * 1024
        && issues.iter().all(|i| {
            i.as_object().is_some_and(|o| {
                o.values()
                    .all(|v| v.as_str().is_none_or(|s| s.len() <= 256))
            })
        })
}

type Camera = std::sync::Arc<std::sync::OnceLock<Vec<(glam::Vec4, glam::Vec4)>>>;
// Hold the winning fit until packet refinement is decided. No second
// simplification, source read or ModuleScript parsing during GLB export.
pub(super) struct Export {
    pub layout: Option<std::sync::Arc<structure::Layout>>,
    pub parts: Vec<Part>,
    pub atlas: Vec<u8>,
    pub size: usize,
    pub center: [f32; 3],
    pub scale: f32,
    pub basis: Option<[[f32; 4]; 4]>,
}

// One choice per fit, including packet refits. Only explicit feature
// incompatibilities select a module. Import, validation and I/O errors propagate.
#[derive(Default)]
pub(super) struct Delivery {
    requested: Format,
    pub reason: Option<String>,
}

impl Delivery {
    pub fn glb(&self) -> bool {
        self.requested != Format::Module && self.reason.is_none()
    }

    pub fn incompatible(&mut self, reason: String) -> Result<()> {
        ensure!(self.requested == Format::Auto, "{reason}");
        self.reason = Some(reason);
        Ok(())
    }

    pub fn check_stage(
        &mut self,
        stage: &Stage,
        atlas: &[u8],
        direct: bool,
        static_fit: bool,
    ) -> Result<()> {
        ensure!(
            direct
                || stage
                    .meters_per_unit
                    .is_some_and(|s| s.is_finite() && s > 0.),
            "missing static GLB audit from Blender, update the Blender bridge shipped with brc"
        );
        if !static_fit
            || stage.particles.iter().any(|p| !p.is_empty())
            || stage.bones.as_object().is_some_and(|b| !b.is_empty())
            || !stage.colliders.is_empty()
            || !stage.obstacles.is_empty()
            || !stage.probes.is_empty()
        {
            return self.incompatible("GLB export requires a single static pose without rigs, simulation, colliders or probes. This fit contains only the saved frame.".into());
        }
        // A transmission proxy can look opaque after fitting. Check both the
        // original diagnostics and the final alpha and emission channels.
        if stage.issues.iter().any(|issue| {
            matches!(
                issue["channel"].as_str(),
                Some("Transmission Weight" | "Diffuse Transmission")
            )
        }) || stage.tiles.iter().any(|tile| {
            let [x, y, w] = tile.rect;
            (y..y + tile.height()).any(|v| {
                atlas[(v * stage.size + x) * 10..(v * stage.size + x + w) * 10]
                    .chunks_exact(10)
                    .any(|p| p[3] != 255 || p[9] != 0)
            })
        }) {
            return self.incompatible("GLB export requires opaque, non-emissive materials. Use module output for transparency, transmission or emission".into());
        }
        Ok(())
    }
}

#[derive(Default)]
pub(super) struct Scratch {
    pub delivery: Delivery,
    pub glb: Option<Export>,
    pub packed: Option<String>,
    pub control: Option<(Value, Vec<u8>)>,
    pub control_image: Option<Image>,
    coverage_validation: bool,
    pub control_mask: Vec<u8>,
    pub automatic: bool,
    pub multi_angle: bool,
    pub angles: Option<angles::Controls>,
    // At most one successful comparison for each of the four fit sizes.
    pub passes: std::collections::BTreeMap<usize, (String, Value)>,
    pub geometry: std::collections::BTreeMap<usize, Geometry>,
    pub strip: bool,
    pub camera: Camera,
    pub atlases: std::collections::BTreeMap<usize, Vec<u8>>,
}

/// One decoded source per contiguous group. Constructed inside the request,
/// never owned by a worker or shared with a later request.
#[derive(Default)]
pub(crate) struct FitGroup {
    source: Option<direct::Source>,
    preparation: std::time::Duration,
    scratch: Scratch,
}

impl FitGroup {
    pub(crate) fn packet(&mut self) -> &mut Option<String> {
        &mut self.scratch.packed
    }
    // A speculative failure is retried in order by the regular path, where
    // preflight diagnostics still take precedence over a decode error.
    pub(crate) fn prepare_small(&mut self, input: &Path) -> bool {
        if !input
            .metadata()
            .is_ok_and(|m| m.is_file() && m.len() <= direct::SMALL_FIT_BYTES as u64)
        {
            return false;
        }
        let start = Instant::now();
        let decoded = direct::decode(input, 512);
        self.preparation = start.elapsed();
        let Ok(source) = decoded else {
            return false;
        };
        let small = source.scene.compact_fit();
        self.source = Some(source);
        small
    }
    pub(crate) fn take_preparation(&mut self) -> std::time::Duration {
        std::mem::take(&mut self.preparation)
    }
    pub(crate) fn prepared(&self) -> bool {
        self.source.is_some()
    }
    pub(crate) fn reset(&mut self) {
        let camera = self.scratch.camera.clone();
        let strip = self.scratch.strip;
        *self = Self::default();
        self.scratch.camera = camera;
        self.scratch.strip = strip;
    }
    pub(crate) fn pair(&mut self, peer: &mut Self) {
        self.scratch.strip = true;
        peer.scratch.strip = true;
        peer.scratch.camera = self.scratch.camera.clone();
    }
}

pub(crate) fn fit_profiles(
    jobs: Vec<Args>,
    input: &Path,
    report: &mut Value,
    brief: bool,
    blender: Option<&mut Blender>,
    group: &mut FitGroup,
    mut packet_refit: Option<u64>,
) -> Result<()> {
    let mut stages = std::collections::BTreeMap::new();
    let mut batch_ms = 0;
    let mut digest = None;
    // The optional first control doesn't request a deliverable.
    let requested = jobs.last().context("missing fit jobs")?.fit_format;
    let scratch = &mut group.scratch;
    scratch.delivery = Delivery {
        requested,
        reason: None,
    };
    let source = if jobs[0].direct_glb {
        let preserve = report["preserve_structure"] == true;
        if group.source.is_none() {
            let context = if preserve {
                "cannot preserve the static GLB hierarchy"
            } else {
                "static GLB import failed, try Blender evaluation with --input or save as .blend"
            };
            group.source = Some(direct::decode_fit(input, 512, preserve).context(context)?);
        }
        ensure!(
            group.source.as_ref().unwrap().scene.structure.is_some() == preserve,
            "cached GLB structure policy mismatch"
        );
        if scratch.delivery.glb()
            && let Some(reason) = group.source.as_ref().unwrap().scene.check_export()?
        {
            scratch.delivery.incompatible(reason)?;
        }
        group.source.as_ref()
    } else {
        // Evaluate once and paint each atlas once, independent of geometry targets.
        let mut seen = std::collections::BTreeSet::new();
        let requests = jobs
            .iter()
            .filter(|j| seen.insert(j.atlas_size))
            .map(|job| Args {
                input: job.input.clone(),
                atlas_size: job.atlas_size,
                fit_search: true,
                fit_format: requested,
                module_only: true,
                name: Some(format!("{}-extract", job.name.as_ref().unwrap())),
                ..Default::default()
            })
            .collect();
        let before = digest_file(input)?;
        let batch = extract_batch(requests, Instant::now(), blender, true)?;
        ensure!(
            before == digest_file(input)?,
            "Blender source changed during evaluation"
        );
        digest = Some(before);
        batch_ms = batch.ms;
        if requested == Format::Auto {
            // Read the shared audit once, including when every atlas was too small.
            let reason = fs::read_to_string(batch.jobs[0].2.join("stage/glb-blocker")).context(
                "missing automatic GLB audit, update the Blender bridge shipped with brc",
            )?;
            if !reason.is_empty() {
                scratch.delivery.incompatible(format!(
                    "{reason}. A module fit captures only the saved Blender frame."
                ))?;
            }
        }
        for (job, _, dir) in batch.jobs {
            stages.insert(job.atlas_size.unwrap(), dir.join("stage"));
        }
        report["extraction_stages"] = json!(stages);
        None
    };
    let mut reference = report["reference"].as_str().map(PathBuf::from);
    let mut candidates = vec![];
    let mut selected = Value::Null;
    let mut eligible = false;
    scratch.automatic = jobs[0].fit_baseline;
    let auto = report.get("optimization").is_some();
    let multi_angle = report.get("multi_angle").is_some();
    if multi_angle && scratch.angles.is_none() {
        scratch.angles = Some(
            source
                .context("missing GLB source")?
                .scene
                .angle_controls()?,
        );
    }
    scratch.multi_angle = multi_angle;
    let coverage_validation = (auto || multi_angle) && report["visual"] == "coverage_control";
    if scratch.coverage_validation != coverage_validation {
        // A black image can pass geometry coverage but fail RGB validation.
        scratch.control_image = None;
        scratch.coverage_validation = coverage_validation;
    }
    let mut retry = false;
    let mut pending = None;
    let mut held: Option<refine::Candidate> = None;
    let mut jobs = jobs.into_iter().map(|job| (job, false));
    while let Some((mut job, refining)) = pending.take().or_else(|| jobs.next()) {
        let size = job.atlas_size.unwrap();
        let budget = job.budget.unwrap();
        let baseline = job.fit_baseline;
        let fallback = auto && job.fit_adaptive && !baseline && !job.fit_bake_normals;
        if fallback && !retry && !refining {
            continue;
        }
        retry = false;
        let mut row = json!({"atlas_size":size,"budget":budget});
        let too_small = if let Some(source) = source {
            source.scene.check_size(size).is_err()
        } else {
            stages[&size].join("atlas-too-small").try_exists()?
        };
        if too_small {
            ensure!(
                !baseline,
                "too many materials for the control atlas, consolidate materials first"
            );
            row["violations"] = json!(["atlas_too_small"]);
            candidates.push(row);
            continue;
        }
        let dir = output_dir(job.name.clone())?;
        // A passing refit must compete with the first ordinary winner. Defer
        // writing either module until both searches have finished.
        let comparing = refining || held.is_some();
        if comparing {
            scratch.packed = Some(String::new());
        }
        let mut result = if baseline && let Some((saved, png)) = &scratch.control {
            let path = dir.join("first-lit.png");
            fs::write(&path, png)?;
            let mut value = saved.clone();
            value["reference"] = json!(path);
            value
        } else {
            crate::asset_report::begin(
                &dir,
                held.as_ref().and_then(|c| c.row["evidence"].as_str()),
            );
            let prepared = if let Some(source) = source {
                Prepared::Direct(dir, Box::new(source.clone()), Instant::now())
            } else {
                job.fit_stage = Some(stages[&size].clone());
                Prepared::Blender(dir, batch_ms, None, digest.clone())
            };
            job.fit_reference = reference.clone();
            compile_profile(&job, input, prepared, scratch, source.map(|s| &s.scene))?
        };
        if baseline {
            let path = PathBuf::from(result["reference"].as_str().context("missing control")?);
            if scratch.control_image.is_none() {
                scratch.control_image = Some(if coverage_validation {
                    ensure!(
                        scratch.control_mask.iter().any(|&v| v != 0),
                        "empty control geometry"
                    );
                    Image::reference(&path)?
                } else {
                    crate::agent::reference(&path).context(
                    "control view is blank, supply a reference or explicitly choose budget_only",
                )?
                });
            }
            reference = Some(path);
            report["control"] = result;
            continue;
        }
        let packet = comparing.then(|| scratch.packed.take()).flatten();
        let deferred = scratch
            .glb
            .take()
            .map(refine::Output::Glb)
            .or_else(|| {
                packet
                    .filter(|data| !data.is_empty())
                    .map(refine::Output::Packet)
            })
            .map(|data| (data, result.clone()));
        eligible |= result["resources"]["passed"] == true;
        if auto {
            let issues = result["issues"]
                .as_array()
                .context("missing fit diagnostics")?;
            let has = |code: &str| issues.iter().any(|i| i["code"] == code);
            let transferred = has("baked_detail_normals");
            let glazing = has("glazing_normals");
            let outlines = has("fitting_outlines");
            let anchors = has("attachment_anchors");
            let hollow = has("hollow_glass_proxy");
            let strips = has("directional_texture_strips");
            retry = !refining
                && transferred
                && !fallback
                && deferred.is_none()
                && !result["studio_key"].is_string();
            let metrics = &result["comparison"]["metrics"];
            // A single control view cannot clear transmission, small text or occlusion.
            // Surface borderline scores without changing the caller's acceptance limits.
            let marginal = metrics["iou"].as_f64().is_some_and(|v| v < 0.975)
                || metrics["color"].as_f64().is_some_and(|v| v > 0.045);
            row["decisions"] = json!({
                "normal_transfer": transferred,
                "glossy_normal_transfer":has("glossy_normal_transfer"),
                "glazing_normals":glazing,
                "fitting_outlines":outlines,
                "retried_without_transfer": fallback,
                "attachment_anchors":anchors,
                "reflective_cutout":has("reflective_cutout"),
                "hollow_glass":hollow,
                "periodic_texture":has("periodic_texture"),
                "periodic_surface_fit":has("periodic_surface_fit"),
                "sheen_roughness_only":has("sheen_roughness_only"),
                "ignored_occlusion":has("ignored_occlusion"),
                "adaptive_atlas":has("adaptive_atlas"),
                "directional_strips":strips,
                "review_fine_detail": has("protected_label_tiles") || has("component_proxies")
                    || has("repeat_relief") || has("paired_uv_panels")
                    || strips || anchors || outlines || has("crossbar_geometry") || has("periodic_sheet")
                    || issues.iter().any(|i| i["channel"] == "Sheen Weight"),
                "review_other_angles": marginal || report["visual"] == "disabled",
                "review_transparency": glazing || hollow || has("paired_sheet")
                    || issues.iter().any(|i| matches!(i["channel"].as_str(), Some("Transmission Weight" | "Diffuse Transmission"))),
            });
        }
        if let Some(risks) = result.get_mut("visual_risks") {
            let decisions = &mut row["decisions"];
            for risk in risks.as_array().context("missing visual risk list")? {
                let flag = match risk["code"].as_str() {
                    Some("material_transparency") => "review_transparency",
                    Some("shared_emission_tint") => "review_emission",
                    _ => "review_fine_detail",
                };
                decisions[flag] = true.into();
            }
            decisions["visual_risks"] = risks.take();
        }
        if refining {
            row["decisions"]["packet_refit"] = true.into();
            if job.fit_compact_uv {
                row["decisions"]["compact_uv"] = true.into();
            } else {
                scratch.geometry.remove(&budget);
            }
        }
        row["actual"] = result["resources"]["actual"].take();
        row["violations"] = result["resources"]["violations"].take();
        row["visual_passed"] = result["gate_passed"].take();
        let comparison = &mut result["comparison"];
        row["metrics"] = comparison
            .get_mut("metrics")
            .map(Value::take)
            .unwrap_or_default();
        for key in ["brightness", "coverage", "multi_angle"] {
            if let Some(value) = comparison.get_mut(key) {
                row[key] = value.take();
            }
        }
        if !scratch.delivery.glb() {
            row["module"] = result["game_module"].take();
            if let Some(path) = row["module"].as_str() {
                row["module_sha256"] = json!(digest_file(Path::new(path))?);
            }
        }
        row["evidence"] = result["evidence"].take();
        row["source_triangles"] = result["source_triangles"].take();
        if brief {
            crate::brief::project(&mut result);
        }
        for key in [
            "issues",
            "issue_counts",
            "material_blocker_count",
            "material_blockers",
        ] {
            if let Some(v) = result.get_mut(key) {
                row[key] = v.take();
            }
        }
        if let Some((data, manifest)) = deferred {
            let candidate = refine::Candidate {
                row,
                data,
                manifest,
            };
            if !comparing {
                selected = candidate.publish(false)?;
                if !brief {
                    candidates.push(selected.clone());
                }
                break;
            }
            if refining {
                held = Some(candidate);
                continue;
            }
            let detail = held.take().context("missing refit candidate")?;
            let (winner, alternate) = detail.choose(candidate);
            candidates.push(alternate);
            held = Some(winner);
            break;
        }
        if row["module"].is_string() || scratch.packed.as_ref().is_some_and(|p| !p.is_empty()) {
            selected = row;
            if !brief {
                candidates.push(selected.clone());
            }
            break;
        }
        if !retry
            && let Some(cap) = packet_refit
            && let Some(target) = refine::target(&row, cap)
            && source.is_some_and(|s| s.scene.check_size(size / 2).is_ok())
        {
            refine::configure(&mut job, &row, target);
            job.name = job.name.map(|n| format!("{n}-refit"));
            pending = Some((job, true));
            packet_refit = None;
        }
        candidates.push(row);
    }
    if let Some(winner) = held {
        selected = winner.publish(true)?;
        if !brief {
            candidates.push(selected.clone());
        }
    }
    report["resource_passed"] = eligible.into();
    if eligible && reference.is_some() {
        report["gate_passed"] = (!selected.is_null()).into();
    }
    if requested == Format::Auto {
        // A held packet refit can win even if a later candidate was blocked.
        if let Some(reason) = &scratch.delivery.reason
            && !selected["glb"].is_string()
        {
            report["format"] = json!("module");
            report["format_reason"] = json!(reason);
        } else {
            report["format"] = json!("glb");
        }
    }
    report["selected"] = selected;
    report["candidates"] = Value::Array(candidates);
    Ok(())
}

#[cfg(test)]
pub(super) mod tests {
    use super::*;

    pub(in crate::scene) fn triangle(material: usize, double_sided: bool, tag: u8) -> Part {
        Part {
            ranges: vec![],
            mesh_collider: false,
            self_distance: None,
            skin: None,
            cloth: None,
            name: format!("part-{tag}"),
            material,
            double_sided,
            uv: vec![[tag as f32 / 255., 0.]; 3],
            levels: vec![vec![0, 1, 2]],
            poses: vec![BASE64_STANDARD.encode([tag; 36])],
            keys: vec![1],
        }
    }

    #[test]
    fn merges_only_compatible_geometry_and_rebases_indices() {
        let parts = merge_static(
            vec![
                triangle(0, false, 1),
                triangle(0, false, 4),
                triangle(0, true, 2),
                triangle(1, false, 3),
                triangle(0, false, 5),
            ],
            &[true, true],
            false,
        );
        assert_eq!(parts.len(), 4);
        assert_eq!(parts[3].name, "part-5");
        assert_eq!(parts[0].levels[0], [0, 1, 2, 3, 4, 5]);
        assert_eq!(parts[0].uv[3], [4. / 255., 0.]);
        assert_eq!(
            BASE64_STANDARD.decode(&parts[0].poses[0]).unwrap(),
            [[1; 36], [4; 36]].concat()
        );
        assert!(parts[1].double_sided);
        assert_eq!(parts[2].material, 1);
    }

    #[test]
    fn clustering_can_cross_empty_space_between_islands() {
        let opaque = [true, true, true];
        // The second draw has disconnected islands straddling a third draw.
        // Its aggregate bounds overlap even though no triangle boxes do.
        let mut gap = vec![
            triangle(0, false, 1),
            triangle(1, true, 2),
            triangle(2, false, 3),
        ];
        gap[1].poses[0].push_str(&triangle(1, true, 4).poses[0]);
        gap[1].levels[0].extend([3, 4, 5]);
        gap[1].uv.extend([[0., 0.]; 3]);
        cluster(&mut gap, &opaque).unwrap();
        assert_eq!(gap[1].material, 2);
    }

    #[test]
    fn pooling_keeps_glass_draws_separate_and_tracks_material_ranges() {
        let parts = merge_static(
            vec![
                triangle(1, false, 1),
                triangle(0, false, 2),
                triangle(2, false, 4),
                triangle(1, false, 3),
                triangle(0, true, 5),
            ],
            &[true, false, true],
            true,
        );
        assert_eq!(parts.len(), 4);
        assert_eq!(parts[0].name, "part-1");
        assert_eq!(parts[2].name, "part-3");
        assert_eq!(
            parts[1].ranges,
            [(1, 0, "part-2".into()), (2, 2, "part-4".into())]
        );
        assert_eq!(parts[1].levels[0], [0, 1, 2, 3, 4, 5]);
        assert!(parts[3].double_sided);
    }

    #[test]
    fn clustering_can_cross_disjoint_draws_but_never_depth_ties() {
        let mut parts = vec![
            triangle(0, false, 1),
            triangle(1, true, 2),
            triangle(2, false, 3),
        ];
        let opaque = [true, true, true];
        let mut ties = parts.clone();
        ties[1].poses = ties[2].poses.clone();
        cluster(&mut ties, &opaque).unwrap();
        let tied = ties.iter().map(|p| p.material).filter(|&m| m != 0);
        assert!(tied.eq([1, 2]));
        cluster(&mut parts, &opaque).unwrap();
        assert_eq!(parts[1].material, 2);
        assert_eq!(parts[2].material, 1);
    }

    #[test]
    fn clustering_respects_one_unit_padding_on_each_axis() {
        let pose = |[x, y, z]: [i16; 3]| {
            let points = [[x, y, z], [x + 4, y, z], [x, y + 4, z + 4]];
            let bytes: Vec<_> = points
                .into_iter()
                .flat_map(|[x, y, z]| [x, y, z, 0, -1, 1])
                .flat_map(i16::to_le_bytes)
                .collect();
            BASE64_STANDARD.encode(bytes)
        };
        for axis in 0..3 {
            for gap in [1, 2] {
                let mut parts = [
                    triangle(0, false, 1),
                    triangle(1, true, 2),
                    triangle(2, false, 3),
                ];
                let mut shift = [0; 3];
                shift[axis] = 4 + gap;
                parts[0].poses[0] = pose([-20; 3]);
                parts[1].poses[0] = pose([0; 3]);
                parts[2].poses[0] = pose(shift);
                cluster(&mut parts, &[true; 3]).unwrap();
                let expected = if gap == 1 { 1 } else { 2 };
                assert_eq!(parts[1].material, expected, "axis {axis}, gap {gap}");
            }
        }
    }

    #[test]
    fn alternating_shells_group_only_for_single_opaque_material_under_pressure() {
        let parts = || {
            vec![
                triangle(0, true, 1),
                triangle(0, false, 2),
                triangle(0, true, 3),
            ]
        };
        assert_eq!(merge_static(parts(), &[false], true).len(), 3);
        assert_eq!(merge_static(parts(), &[true], false).len(), 3);
        let grouped = merge_static(parts(), &[true], true);
        assert_eq!(grouped.len(), 2);
        assert!(grouped[0].double_sided);
        assert_eq!(grouped[0].ranges[1].2, "part-3");
        let mut mixed = parts();
        mixed[1].material = 1;
        assert_eq!(merge_static(mixed, &[true, true], true).len(), 3);
    }

    #[test]
    fn merged_draw_stays_in_one_runtime_chunk() {
        let mut part = triangle(0, false, 1);
        part.levels[0] = [0, 1, 2].repeat(15_999);
        let parts = merge_static(
            vec![part, triangle(0, false, 2), triangle(0, false, 3)],
            &[true],
            true,
        );
        assert_eq!(parts.len(), 2);
        assert_eq!(parts[0].levels[0].len(), 48_000);
        assert_eq!(parts[1].levels[0], [0, 1, 2]);
    }
}
