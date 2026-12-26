//! Repair flattened struts in moderately reduced, multi-piece assemblies.
use glam::Vec3;

// Approximate the diameter with two farthest-point sweeps. Measuring the
// largest distance to that axis keeps the aspect test rotation independent.
fn span_squared(group: &[usize], pos: &[[f32; 3]], aspect: f32) -> Option<f32> {
    let point = |i: usize| Vec3::from_array(pos[i]);
    let far = |a: Vec3| {
        group
            .iter()
            .map(|&i| point(i))
            .max_by(|b, c| b.distance_squared(a).total_cmp(&c.distance_squared(a)))
            .unwrap()
    };
    let a = far(point(group[0]));
    let axis = far(a) - a;
    let length2 = axis.length_squared();
    (length2 > 0.
        && group.iter().all(|&i| {
            (point(i) - a).cross(axis).length_squared() * aspect * aspect <= length2 * length2
        }))
    .then_some(length2)
}

fn areas(indices: &[u32], pos: &[[f32; 3]], roots: &[usize]) -> Vec<f32> {
    let mut out = vec![0.; pos.len()];
    for t in indices.chunks_exact(3) {
        let [a, b, c] = [t[0], t[1], t[2]].map(|i| Vec3::from_array(pos[i as usize]));
        out[roots[t[0] as usize]] += (b - a).cross(c - a).length();
    }
    out
}

pub(super) fn refine(
    source: &[u32],
    verts: &[[f32; 6]],
    uv: &[[f32; 2]],
    baseline: &[u32],
) -> Option<Vec<u32>> {
    if baseline.len() < 3 * 256
        || source.len() < 2 * baseline.len()
        || source.len() > 3 * 128_000
        || verts.len() > 128_000
    {
        return None;
    }
    let pos: Vec<_> = verts.iter().map(|v| [v[0], v[1], v[2]]).collect();
    let (groups, roots) = super::attachments::islands(source, &pos);
    if groups.len() >= 12
        && let Some(result) = rails(source, verts, uv, baseline, &pos, &groups, &roots)
    {
        return Some(result);
    }
    if source.len() >= 4 * baseline.len()
        || groups.len() < 2
        || groups.len() * 3 * 32 > baseline.len()
        || groups.iter().any(|g| g.len() < 16)
    {
        return None;
    }
    let original = areas(source, &pos, &roots);
    let old = areas(baseline, &pos, &roots);
    // Area loss reveals a flattened shaft even when both endpoints survive.
    // Use the farthest pair estimate for a rotation-independent aspect test.
    let flattened = groups.iter().any(|g| {
        let id = roots[g[0]];
        if old[id] >= 0.95 * original[id] {
            return false;
        }
        span_squared(g, &pos, 8.).is_some()
    });
    if !flattened {
        return None;
    }
    // Keep UVs in the error metric and allow
    // downstream projection to repair corners on collapsed seams.
    let reduced = meshopt::simplify_with_attributes_and_locks_decoder(
        source,
        &pos,
        &super::attributes(verts, uv),
        &[0.002, 0.002, 0.002, 0.1, 0.1],
        20,
        &vec![meshopt::SimplifyVertex::None; verts.len()],
        baseline.len(),
        0.2,
        meshopt::SimplifyOptions::Permissive,
        None,
    );
    if reduced.is_empty()
        || reduced.len() > baseline.len()
        || super::loses_extent(&pos, source, &reduced)
    {
        return None;
    }
    let new = areas(&reduced, &pos, &roots);
    let mut before = 0.;
    let mut after = 0.;
    for g in groups {
        let id = roots[g[0]];
        let error = (new[id] - original[id]).abs();
        if new[id] == 0. || error > 0.03 * original[id] {
            return None;
        }
        before += (old[id] - original[id]).abs();
        after += error;
    }
    (after * 2. < before).then(|| meshopt::optimize_vertex_cache(&reduced, verts.len()))
}

// Preserve the long faces of repeated thin rails. Their short end faces are
// expensive relative to the span and are the first place to spend less.
fn rails(
    source: &[u32],
    verts: &[[f32; 6]],
    uv: &[[f32; 2]],
    baseline: &[u32],
    pos: &[[f32; 3]],
    groups: &[Vec<usize>],
    roots: &[usize],
) -> Option<Vec<u32>> {
    let point = |i: usize| Vec3::from_array(pos[i]);
    let mut rail = vec![0.; verts.len()];
    let mut count = 0;
    let mut longest = 0f32;
    for g in groups {
        if !(12..=160).contains(&g.len()) {
            continue;
        }
        if let Some(length2) = span_squared(g, pos, 25.) {
            rail[roots[g[0]]] = length2;
            longest = longest.max(length2);
            count += 1;
        }
    }
    if count < 12
        || rail
            .iter()
            .filter(|&&length| length >= 0.97 * longest)
            .count()
            < 12
    {
        return None;
    }
    let mut fixed = Vec::new();
    let mut other = Vec::new();
    let mut seen = vec![false; verts.len()];
    for t in source.chunks_exact(3) {
        let key = roots[t[0] as usize];
        let threshold = 0.72 * rail[key];
        if threshold == 0. {
            other.extend_from_slice(t);
            continue;
        }
        if (0..3).any(|i| {
            point(t[i] as usize).distance_squared(point(t[(i + 1) % 3] as usize)) >= threshold
        }) {
            fixed.extend_from_slice(t);
            seen[key] = true;
        }
    }
    if seen.iter().filter(|&&b| b).count() != count
        || fixed.len() * 3 > baseline.len()
        || other.is_empty()
    {
        return None;
    }
    // Do not replace an intact grille or sacrifice area on a partially
    // tessellated rail whose long faces cover only part of its length.
    let before = areas(baseline, pos, roots);
    let original = areas(source, pos, roots);
    let restored = areas(&fixed, pos, roots);
    let mut ids = (0..rail.len()).filter(|&i| rail[i] > 0.);
    if ids.clone().any(|i| restored[i] < 0.80 * original[i])
        || !ids.any(|i| before[i] < 0.95 * restored[i])
    {
        return None;
    }
    let remaining = baseline.len() - fixed.len();
    let reduced = meshopt::simplify_with_attributes_and_locks_decoder(
        &other,
        pos,
        &super::attributes(verts, uv),
        &[0.01, 0.01, 0.01, 0.15, 0.15],
        20,
        &vec![meshopt::SimplifyVertex::None; verts.len()],
        remaining,
        0.075,
        meshopt::SimplifyOptions::Permissive,
        None,
    );
    if reduced.is_empty() || reduced.len() > remaining {
        return None;
    }
    fixed.extend(reduced);
    if super::loses_extent(pos, source, &fixed) {
        return None;
    }
    Some(meshopt::optimize_vertex_cache(&fixed, verts.len()))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn restores_tube_surface_without_adding_triangles() {
        let mut verts = vec![];
        let mut uv = vec![];
        let mut source = vec![];
        let mut half = vec![];
        for offset in [-0.5, 0.5] {
            let start = verts.len() as u32;
            for y in 0..=12 {
                for j in 0..16 {
                    let (s, c) = (j as f32 * std::f32::consts::TAU / 16.).sin_cos();
                    verts.push([offset + 0.04 * s, y as f32 / 12., 0.04 * c, s, 0., c]);
                    uv.push([s, c]);
                    if y < 12 {
                        let a = start + y * 16 + j;
                        let b = start + y * 16 + (j + 1) % 16;
                        let quad = [a, b, b + 16, b + 16, a + 16, a];
                        source.extend(quad);
                        if j < 8 {
                            half.extend(quad);
                        }
                    }
                }
            }
        }
        let fixed = refine(&source, &verts, &uv, &half).unwrap();
        assert!(fixed.len() <= half.len());
        let pos: Vec<_> = verts.iter().map(|v| [v[0], v[1], v[2]]).collect();
        let (groups, roots) = super::super::attachments::islands(&source, &pos);
        let full = areas(&source, &pos, &roots);
        let restored = areas(&fixed, &pos, &roots);
        for g in groups {
            let i = roots[g[0]];
            assert!(restored[i] > 0.97 * full[i]);
        }
        assert!(refine(&source, &verts, &uv, &fixed).is_none());
        for v in &mut verts {
            v[1] *= 0.1;
        }
        assert!(refine(&source, &verts, &uv, &half).is_none());
    }

    #[test]
    fn repeated_rails_keep_long_faces_only_when_there_is_room() {
        let mut verts = vec![];
        let mut source = vec![];
        for k in 0..12 {
            let start = verts.len() as u32;
            for x in [0., 1.] {
                for j in 0..6 {
                    let (s, c) = (j as f32 * std::f32::consts::TAU / 6.).sin_cos();
                    verts.push([x, k as f32 / 10. + s * 0.01, c * 0.01, 0., s, c]);
                }
            }
            for j in 0..6 {
                let a = start + j;
                let b = start + (j + 1) % 6;
                source.extend([a, b, a + 6, a + 6, b, b + 6]);
            }
        }
        let sides = source.len();
        // Planar backing can surrender triangles to restore the missing rails.
        let base = verts.len() as u32;
        for i in 0..=24 {
            for j in 0..=24 {
                verts.push([i as f32 / 24., j as f32 / 24., 0., 0., 0., 1.]);
                if i < 24 && j < 24 {
                    let a = base + i * 25 + j;
                    source.extend([a, a + 1, a + 25, a + 25, a + 1, a + 26]);
                }
            }
        }
        let uv: Vec<_> = verts.iter().map(|p| [p[0], p[1]]).collect();
        let backing = &source[sides..];
        assert!(refine(&source, &verts, &uv, &backing[..3 * 400]).is_none());
        let fixed = refine(&source, &verts, &uv, &backing[..3 * 500]).unwrap();
        assert!(fixed.len() <= 3 * 500);
        assert_eq!(fixed.iter().filter(|&&id| id < base).count(), sides);
        assert!(refine(&source, &verts, &uv, &fixed).is_none());
    }
}
