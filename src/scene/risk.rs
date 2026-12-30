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

fn texture_detail(stage: &Stage, scene: &direct::Scene) -> Option<Value> {
    let textured = stage.tiles.iter().filter(|tile| !tile.constant);
    // fine_contrast probes at most 16K texels per material, 64K overall.
    // Keep its original priority when extra probes could crowd out a larger map.
    let cutoff = if textured.clone().count() > 4 {
        stage.size
    } else {
        // One cutoff for all maps. Include both two-pixel gutters so a
        // full-atlas material keeps the same eligibility as before.
        textured
            .map(|tile| tile.rect[2].max(tile.height()) + 4)
            .max()?
    };
    let mut evidence = scene.fine_contrast(cutoff)?;
    if cutoff < stage.size {
        evidence["atlas_size"] = stage.size.into();
        evidence["max_textured_tile_extent"] = cutoff.into();
    }
    Some(evidence)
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
        let tinted = stage
            .issues
            .iter()
            .any(|issue| issue["code"] == "hollow_glass_proxy" && issue["thickness"] == "uniform");
        let uncertainty = if tinted {
            "One alpha per interface cannot filter transmitted RGB independently or model refraction and varying path length."
        } else {
            "Tile alpha can include cutouts or unused texels. Optical fidelity is unverified."
        };
        risks.push(json!({"code":"material_transparency",
            "evidence":{"tiles_with_alpha_below_255":alpha,"transmission_channels":transmission},
            "uncertainty":uncertainty,
            "check":"Compare overlapping surfaces and edges on light and dark backgrounds in Studio."}));
    }
    let emission = stage
        .issues
        .iter()
        .filter(|i| i["channel"] == "Emission Strength")
        .count();
    if emission > 0 {
        risks.push(json!({"code":"shared_emission_tint",
            "evidence":{"emission_channels":emission},
            "uncertainty":"The scalar emissive mask shares the surface tint. Different surface and glow hues cannot be reproduced independently.",
            "check":"Compare the lit surface and the unlit glow against the source in Studio."}));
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
        .or_else(|| texture_detail(stage, scene?));
    if let Some(evidence) = contrast {
        risks.push(json!({"code":"fine_texture_detail","evidence":evidence,
            "uncertainty":"Contrast can come from patterns or unused texels. Text and readability are unverified.",
            "check":"Compare fine markings and any lettering at native size and at the intended viewing distance."}));
    }
    risks
}

#[test]
fn label_that_fits_the_atlas_can_still_shrink_in_a_tile() -> Result<()> {
    let dir = TestDir(output_dir(None)?);
    let input = dir.0.join("label.glb");
    let mut image = Image::new(64, 64);
    for (i, pixel) in image.data.iter_mut().enumerate() {
        let (x, y) = (i % 64, i / 64);
        let ink =
            (matches!(x, 8 | 20) && (8..=22).contains(&y)) || (y == 15 && (8..=20).contains(&x));
        *pixel = if ink { [0; 3] } else { [255; 3] };
    }
    fs::write(dir.0.join("label.png"), image.encode()?)?;
    let data: Vec<_> = [0f32, 0., 0., 1., 0., 0., 0., 1., 0.]
        .into_iter()
        .chain([0., 0., 1.].repeat(3))
        .chain([0., 0., 1., 0., 0., 1.])
        .flat_map(f32::to_le_bytes)
        .collect();
    let primitives: Vec<_> = (0..4)
        .map(|id| {
            json!({
                "attributes":{"POSITION":0,"NORMAL":1,"TEXCOORD_0":2},"material":id
            })
        })
        .collect();
    let doc = json!({
        "asset":{"version":"2.0"},"scenes":[{"nodes":[0]}],"nodes":[{"mesh":0}],
        "meshes":[{"primitives":primitives}],
        "materials":[{"pbrMetallicRoughness":{"baseColorTexture":{"index":0}}},{},{},{}],
        "textures":[{"source":0}],"images":[{"uri":"label.png"}],
        "buffers":[{"byteLength":data.len()}],
        "bufferViews":[{"buffer":0,"byteLength":36},{"buffer":0,"byteOffset":36,"byteLength":36},
            {"buffer":0,"byteOffset":72,"byteLength":24}],
        "accessors":[
            {"bufferView":0,"componentType":5126,"count":3,"type":"VEC3","min":[0,0,0],"max":[1,1,0]},
            {"bufferView":1,"componentType":5126,"count":3,"type":"VEC3"},
            {"bufferView":2,"componentType":5126,"count":3,"type":"VEC2"}
        ]
    });
    fs::write(&input, test_glb(&doc, &data))?;
    let scene = direct::decode(&input, 32)?.scene;
    let risks = |size| -> Result<_> {
        let import = scene
            .clone()
            .paint_with_layout(size, false, None, true, false)?;
        Ok(assess(&import.stage, &[], &import.atlas, Some(&scene)))
    };
    let small = risks(64)?;
    assert_eq!(small.len(), 1);
    assert_eq!(small[0]["code"], "fine_texture_detail");
    let evidence = &small[0]["evidence"];
    assert_eq!(evidence["atlas_size"], 64);
    assert_eq!(evidence["max_textured_tile_extent"], 32);
    assert_eq!(evidence["decoded_base_color"], json!([64, 64]));
    assert!(risks(128)?.is_empty());
    Ok(())
}
