//! Advisory evidence only. Inspect successful fits before discarding the atlas.
use super::*;
use glam::Vec3;

// Prefer source topology so that simplification cannot hide a lost fitting.
// Bound the weld table independently of import limits. For larger sources and
// file-backed Blender stages use the first packed pose (<= 16k triangles).
fn components(stage: &Stage, samples: Option<&[Vec<[f32; 6]>]>, parts: &[Part]) -> Option<Value> {
    let mut points = Vec::new();
    let mut faces = Vec::new();
    let basis = if let Some(samples) = samples
        && samples.iter().map(Vec::len).sum::<usize>() <= 65_536
        && stage
            .objects
            .iter()
            .flat_map(|o| &o.groups)
            .map(|g| g.indices.len())
            .sum::<usize>()
            <= 300_000
    {
        let mut normalized = Vec::new();
        for obj in &*stage.objects {
            let offset = points.len() as u32;
            let vertices = &samples[obj.samples[0][0]];
            points.extend(vertices.iter().map(|v| [v[0], v[1], v[2]]));
            // Match geometry's face test, but keep exact source positions for welding.
            normalized.clone_from(vertices);
            for v in &mut normalized {
                normalize_vertex(v, stage.center, stage.scale).ok()?;
            }
            for group in &obj.groups {
                for tri in group.indices.chunks_exact(3) {
                    if !raster::degenerate(&normalized, tri) {
                        faces.extend(tri.iter().map(|i| offset + i));
                    }
                }
            }
        }
        "source"
    } else {
        if parts.iter().map(|p| p.uv.len()).sum::<usize>() > 65_536 {
            return None;
        }
        for part in parts {
            let offset = points.len() as u32;
            let data = BASE64_STANDARD.decode(&part.poses[0]).ok()?;
            points.extend(data.chunks_exact(12).map(|p| packed_vector(p).to_array()));
            faces.extend(part.levels[0].iter().map(|i| offset + i));
        }
        "packed"
    };
    let (islands, _) = attachments::islands(&faces, &points);
    if islands.len() < 2 {
        return None;
    }
    let span = |ids: &[usize]| {
        let mut lo = Vec3::splat(f32::INFINITY);
        let mut hi = -lo;
        for &i in ids {
            let p = Vec3::from_array(points[i]);
            lo = lo.min(p);
            hi = hi.max(p);
        }
        (hi - lo).max_element()
    };
    // Compare with the largest connected piece so wide spacing alone
    // cannot make equally sized objects look fragile.
    let largest = islands.iter().map(|ids| span(ids)).fold(0., f32::max);
    let count = islands
        .iter()
        .filter(|ids| span(ids) <= largest * 0.05)
        .count();
    (count > 0).then(|| {
        json!({"basis":basis,"small_components":count,
        "components":islands.len(),"max_span_fraction_of_largest":0.05})
    })
}

pub(super) fn assess(
    stage: &Stage,
    parts: &[Part],
    atlas: &[u8],
    scene: Option<&direct::Scene>,
) -> Vec<Value> {
    let mut risks = vec![];
    let mut used = vec![false; stage.tiles.len()];
    for part in parts {
        used[part.material] = true;
        for &(_, material, _) in &part.ranges {
            used[material] = true;
        }
    }
    let alpha = stage
        .tiles
        .iter()
        .zip(used)
        .filter(|(tile, used)| {
            let [x, y, w] = tile.rect;
            *used
                && (y..y + tile.height()).any(|row| {
                    let start = (row * stage.size + x) * 10;
                    atlas[start..start + w * 10]
                        .chunks_exact(10)
                        .any(|p| p[3] < 255)
                })
        })
        .count();
    let transmission = stage
        .issues
        .iter()
        .filter(|i| {
            matches!(
                i["channel"].as_str(),
                Some("Transmission Weight" | "Diffuse Transmission")
            )
        })
        .count();
    if alpha > 0 || transmission > 0 {
        risks.push(json!({"code":"material_transparency",
            "evidence":{"tiles_with_alpha_below_255":alpha,"transmission_channels":transmission},
            "uncertainty":"Tile alpha can include cutouts or unused texels. Optical fidelity is unverified.",
            "check":"Compare overlapping surfaces and edges on light and dark backgrounds in Studio."}));
    }
    if let Some(evidence) = components(stage, scene.map(|s| s.samples.as_ref()), parts) {
        risks.push(json!({"code":"small_components","evidence":evidence,
            "uncertainty":"Separate vertex islands can touch. This does not establish missing geometry.",
            "check":"Zoom in from the front and rear and compare small fittings and gaps with the source."}));
    }
    let contrast = stage
        .issues
        .iter()
        .find(|i| i["code"] == "protected_label_tiles")
        .map(|i| json!({"protected_high_contrast_tiles":i["count"]}))
        .or_else(|| scene?.fine_contrast(stage.size));
    if let Some(evidence) = contrast {
        risks.push(json!({"code":"fine_texture_detail","evidence":evidence,
            "uncertainty":"Contrast can come from patterns or unused texels. Text and readability are unverified.",
            "check":"Compare fine markings and any lettering at native size and at the intended viewing distance."}));
    }
    risks
}
