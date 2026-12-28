//! Bounded simplification of disconnected, textured mechanical details.
//! Keep original vertex IDs for the downstream normal and UV repair passes.
use glam::Vec3;
use meshopt::SimplifyVertex;
use std::collections::HashMap;

use super::root;
pub(super) fn islands(source: &[u32], pos: &[[f32; 3]]) -> (Vec<Vec<usize>>, Vec<usize>) {
    // Match positions, not vertex IDs. Normals and UVs are routinely split at
    // seams. Exact comparison keeps nearby spokes and overlapping plates apart.
    let mut weld = HashMap::with_capacity(pos.len().min(source.len()));
    let mut parents = vec![usize::MAX; pos.len()];
    let mut unique = Vec::new();
    for &v in source {
        let i = v as usize;
        // A shared vertex always maps to its first representative. Only
        // distinct IDs (including split seams) need a position lookup.
        if parents[i] != usize::MAX {
            continue;
        }
        let key = super::position_key(pos[i]);
        parents[i] = *weld.entry(key).or_insert_with(|| {
            unique.push(i);
            i
        });
    }
    drop(weld);
    for t in source.chunks_exact(3) {
        let [a, b, c] = [t[0], t[1], t[2]].map(|v| root(&mut parents, v as usize));
        parents[b] = a;
        parents[c] = a;
    }
    for i in 0..parents.len() {
        parents[i] = if parents[i] == usize::MAX {
            i
        } else {
            root(&mut parents, i)
        };
    }
    let mut lookup = vec![usize::MAX; pos.len()];
    let mut groups = Vec::new();
    for i in unique {
        let id = parents[i];
        if lookup[id] == usize::MAX {
            lookup[id] = groups.len();
            groups.push(Vec::new());
        }
        groups[lookup[id]].push(i);
    }
    (groups, parents)
}

// Protect each end in multiple directions. Merely keeping the longest axis
// leaves an almost invisible two-triangle ribbon when viewed from the side.
fn supports(group: &[usize], pos: &[[f32; 3]], out: &mut Vec<usize>) {
    if group.len() < 6 {
        return;
    }
    let p = |i: usize| Vec3::from_array(pos[i]);
    let extreme = |score: &dyn Fn(Vec3) -> f32| {
        let mut best = (f32::NEG_INFINITY, group[0]);
        for &i in group {
            let value = score(p(i));
            if value > best.0 {
                best = (value, i)
            }
        }
        best.1
    };
    let far = |v: Vec3| extreme(&|q| (q - v).length_squared());
    let a = p(far(p(group[0])));
    let b = p(far(a));
    let length = a.distance(b);
    // At the normalized 3.65-unit scale, ignore fittings under 5% of the scene.
    if length < 0.18 {
        return;
    }
    let axis = (b - a) / length;
    let across = |q: Vec3| (q - a) - axis * (q - a).dot(axis);
    let extent = across(p(extreme(&|q| across(q).length_squared())));
    let radius = extent.length();
    if radius < 4. / 16383. {
        return;
    }
    let side = extent / radius;
    let up = axis.cross(side).normalize_or_zero();
    if radius * 10. < length {
        // Cap the axial contribution locally so that radial support wins over
        // a single tip. This works for tilted struts and open-ended cables.
        for (start, dir) in [(a, axis), (b, -axis)] {
            for normal in [up, -up, side, -side] {
                out.push(extreme(&|q| {
                    let distance = (q - start).dot(dir);
                    if distance > 2. * radius {
                        return f32::NEG_INFINITY;
                    }
                    (q - start).dot(normal) - 0.125 * distance
                }));
            }
        }
    } else if length > 0.3
        && (p(extreme(&|q| q.dot(up))) - p(extreme(&|q| -q.dot(up)))).dot(up) < radius * 0.2
    {
        // A thin sign can have just eight corners. Its front and mounting
        // planes have the same silhouette. Collapsing one onto the other
        // sinks a corner into the supporting wall even with a perfect outline.
        if group.len() <= 12 {
            out.extend_from_slice(group);
            return;
        }
        // Planar signs or thin rings. Their silhouette is sensitive to drift
        // along either broad axis even when their thickness is negligible.
        for v in [axis, side, axis + side, axis - side] {
            out.push(extreme(&|q| q.dot(v)));
            out.push(extreme(&|q| -q.dot(v)));
        }
    }
}

// Test for a path winding around the center. A slotted ring can occupy
// every angular bin. Unwrap the angle along welded edges and require two
// paths to the same point whose winding numbers differ.
fn winds(triangles: &[[usize; 3]], group: &[usize], pos: &[[f32; 3]], turns: &[f32]) -> bool {
    let key = |i: usize| super::position_key(pos[i]);
    let ids: HashMap<_, _> = group
        .iter()
        .enumerate()
        .map(|(i, &v)| (key(v), i))
        .collect();
    let mut links = vec![Vec::new(); group.len()];
    for tri in triangles {
        let [a, b, c] = tri.map(|v| ids[&key(v)]);
        for (u, v) in [(a, b), (b, c), (c, a)] {
            links[u].push(v);
            links[v].push(u);
        }
    }
    let mut seen = vec![None; group.len()];
    let mut stack = vec![(0, 0)];
    while let Some((i, offset)) = stack.pop() {
        if let Some(previous) = seen[i] {
            if previous != offset {
                return true;
            }
            continue;
        }
        seen[i] = Some(offset);
        for &j in &links[i] {
            stack.push((j, offset + (turns[i] - turns[j]).round() as i32));
        }
    }
    false
}

// Both searches start with the longest displacement, then project
// perpendicular to it. Keep the lengths for the shape-specific tests.
fn centered_extents(group: &[usize], pos: &[[f32; 3]]) -> (Vec3, impl Fn(Vec3) -> Vec3) {
    let point = move |&i: &usize| Vec3::from_array(pos[i]);
    let center = group.iter().map(point).sum::<Vec3>() / group.len() as f32;
    let farthest = move |axis: Vec3| {
        group
            .iter()
            .map(point)
            .map(|p| p - center)
            .map(|d| d - axis * d.dot(axis))
            .max_by(|a, b| a.length_squared().total_cmp(&b.length_squared()))
            .unwrap()
    };
    (center, farthest)
}

// A chain of small fittings can have dozens of disconnected shells. A
// whole-object bound still passes when every other link disappears.
// Keep the ends and the sides of each repeated shell in its own frame.
fn link_anchors(
    groups: &[Vec<usize>],
    pos: &[[f32; 3]],
    budget: usize,
) -> Option<Vec<SimplifyVertex>> {
    if !(8..=96).contains(&groups.len()) || groups.len() * 16 > budget {
        return None;
    }
    let mut frequency = std::collections::BTreeMap::new();
    for g in groups {
        if !(64..=1024).contains(&g.len()) {
            return None;
        }
        *frequency.entry(g.len()).or_insert(0usize) += 1;
    }
    if frequency.values().copied().max()? * 2 < groups.len() {
        return None;
    }
    let p = |i: usize| Vec3::from_array(pos[i]);
    let mut flags = vec![SimplifyVertex::None; pos.len()];
    let mut slender = 0;
    for g in groups {
        let (_, farthest) = centered_extents(g, pos);
        let long = farthest(Vec3::ZERO);
        let x = long.try_normalize()?;
        let transverse = farthest(x);
        let y = transverse.try_normalize()?;
        if long.length() > 0.5 {
            return None;
        }
        if long.length() > 2. * transverse.length() {
            slender += 1;
        }
        for axis in [x, y, x.cross(y)] {
            for dir in [axis, -axis] {
                let &v = g
                    .iter()
                    .max_by(|&&i, &&j| p(i).dot(dir).total_cmp(&p(j).dot(dir)))?;
                flags[v] = SimplifyVertex::Lock;
            }
        }
    }
    (slender * 2 >= groups.len()).then_some(flags)
}

// A narrow circular rail can disappear almost completely in a mesh that
// also contains small rivets. Its bounding box alone misses entire arcs.
// Recognize closed thin annuli by sampling cross-sections around their axis.
pub(super) fn rails(
    source: &[u32],
    pos: &[[f32; 3]],
    budget: usize,
) -> Option<Vec<SimplifyVertex>> {
    let (groups, component) = islands(source, pos);
    if groups.len() < 4 {
        return None;
    }
    let p = |i: usize| Vec3::from_array(pos[i]);
    let mut locks = Vec::new();
    let mut by_component = HashMap::<usize, Vec<[usize; 3]>>::new();
    for group in groups {
        if !(144..=4096).contains(&group.len()) {
            continue;
        }
        let (c, axis) = centered_extents(&group, pos);
        let x = axis(Vec3::ZERO);
        let radius = x.length();
        if radius < 0.25 {
            continue;
        }
        let x = x / radius;
        let y = axis(x).normalize_or_zero();
        let z = x.cross(y);
        // Refine the plane normal by averaging the axial residuals.
        let tilt = group
            .iter()
            .map(|&i| {
                let d = p(i) - c;
                (d - d.dot(z) * z) * d.dot(z)
            })
            .sum::<Vec3>()
            * (2. / (radius * radius * group.len() as f32));
        let z = (z - tilt).normalize_or_zero();
        let y = z.cross(x).normalize_or_zero();
        let x = y.cross(z);
        let n = (group.len() / 12).clamp(24, 48);
        let mut sections = vec![Vec::new(); n];
        let mut turns = Vec::with_capacity(group.len());
        for &i in &group {
            let d = p(i) - c;
            if d.dot(z).abs() > radius * 0.025 || d.length() < 0.96 * radius {
                break;
            }
            let turn = d.dot(y).atan2(d.dot(x)) / std::f32::consts::TAU;
            turns.push(turn);
            sections[((turn * n as f32).round() as i32).rem_euclid(n as i32) as usize].push(i);
        }
        if sections.iter().any(|s| s.len() < 3) || turns.len() != group.len() {
            continue;
        }
        if locks.len() + 3 * n > budget / 4 {
            continue;
        }
        if by_component.is_empty() {
            for f in source.chunks_exact(3) {
                let tri = [f[0] as usize, f[1] as usize, f[2] as usize];
                by_component.entry(component[tri[0]]).or_default().push(tri);
            }
        }
        if !winds(&by_component[&component[group[0]]], &group, pos, &turns) {
            continue;
        }
        for section in sections {
            let extreme = |v: Vec3| {
                *section
                    .iter()
                    .max_by(|&&i, &&j| p(i).dot(v).total_cmp(&p(j).dot(v)))
                    .unwrap()
            };
            locks.extend([
                extreme(z),
                extreme(-z),
                *section
                    .iter()
                    .min_by(|&&i, &&j| {
                        p(i).distance_squared(c)
                            .total_cmp(&p(j).distance_squared(c))
                    })
                    .unwrap(),
            ]);
        }
    }
    if locks.is_empty() {
        return None;
    }
    let mut flags = vec![SimplifyVertex::None; pos.len()];
    for i in locks {
        flags[i] = SimplifyVertex::Lock;
    }
    Some(flags)
}

#[test]
fn rail_anchors_follow_the_plane_and_require_a_closed_loop() {
    let mut pos = Vec::new();
    let mut faces = Vec::new();
    for i in 0..72u32 {
        let (s, c) = (std::f32::consts::TAU * i as f32 / 72.).sin_cos();
        for j in 0..6u32 {
            let (z, r) = (std::f32::consts::TAU * j as f32 / 6.).sin_cos();
            let y = (1. + 0.005 * r) * s;
            let h = z * 0.005;
            pos.push([
                (1. + 0.005 * r) * c + 0.25,
                0.6 * y - 0.8 * h,
                0.8 * y + 0.6 * h,
            ]);
            let a = i * 6;
            let b = (i + 1) % 72 * 6;
            let k = (j + 1) % 6;
            faces.extend([a + j, b + j, a + k, a + k, b + j, b + k]);
        }
    }
    for i in 0..3 {
        let a = pos.len() as u32;
        let h = i as f32 / 8.;
        pos.extend([[h, 0., 0.], [h, 0.01, 0.], [h, 0., 0.01]]);
        faces.extend([a, a + 1, a + 2]);
    }
    let flags = rails(&faces, &pos, 512).unwrap();
    assert!(
        flags[..432]
            .chunks_exact(24)
            .all(|s| s.contains(&SimplifyVertex::Lock))
    );
    assert!(flags[432..].iter().all(|f| *f == SimplifyVertex::None));
    assert!(rails(&faces, &pos, 256).is_none());
    assert!(rails(&faces[36..], &pos, 512).is_none());
    assert!(rails(&faces[18 * 36..], &pos, 512).is_none());
}

// A raised rectangular plate may sit less than one simplification error
// above the casing. Pin the large, parallel support faces inside its slab
// as well. This keeps the casing behind the label without moving the label.
fn backing(group: &[usize], pos: &[[f32; 3]], source: &[u32], out: &mut Vec<usize>) {
    let p = |i: usize| Vec3::from_array(pos[i]);
    let a = p(group[0]);
    let mut ds = group[1..].iter().map(|&i| p(i) - a).collect::<Vec<_>>();
    ds.sort_by(|x, y| x.length_squared().total_cmp(&y.length_squared()));
    let depth = ds[0].length();
    let span = ds[6].length();
    if span < 0.3 || depth < 4. / 16383. || depth > ds[1].length() * 0.05 {
        return;
    }
    let normal = ds[0] / depth;
    let mut near = 1;
    for d in &ds {
        let z = d.dot(normal);
        if z.abs() < depth * 0.05 {
            near += 1;
        } else if (z - depth).abs() > depth * 0.05 {
            return;
        }
    }
    if near != 4 {
        return;
    }
    let center = a + ds[6] * 0.5;
    for t in source.chunks_exact(3) {
        let tri = [t[0], t[1], t[2]].map(|i| p(i as usize));
        if tri
            .iter()
            .any(|v| (*v - center).dot(normal).abs() >= depth * 0.45)
        {
            continue;
        }
        let [u, v, w] = tri;
        if ((u + v + w) / 3.).distance_squared(center) <= span * span * 0.25
            && (v - u).cross(w - u).dot(normal).abs() > span * span * 0.02
        {
            out.extend(t.iter().map(|&i| i as usize));
        }
    }
}

// A repeated fitting on a panel often has an open mounting face and an
// otherwise complete shell. Collapse one edge only if both incident triangles
// exist, the vertex links intersect exactly there, and every split UV corner
// has a corresponding source edge. Closed components are left alone.
fn contract(faces: &[u32], pos: &[[f32; 3]], uv: &[[f32; 2]]) -> Option<Vec<u32>> {
    let mut keys = Vec::new();
    let mut links = [0u32; 16];
    let mut rim = [0u32; 16];
    let local: Vec<_> = faces
        .iter()
        .map(|&i| {
            let p = pos[i as usize];
            keys.iter().position(|&q| q == p).unwrap_or_else(|| {
                keys.push(p);
                keys.len() - 1
            })
        })
        .collect();
    if keys.len() > 16 {
        return None;
    }
    for t in local.chunks_exact(3) {
        for i in 0..3 {
            let (a, b) = (t[i], t[(i + 1) % 3]);
            if a == b || links[a] & (1 << b) != 0 {
                return None;
            }
            links[a] |= 1 << b;
            rim[a] ^= 1 << b;
            rim[b] ^= 1 << a;
        }
    }
    if rim.iter().filter(|&&m| m != 0).count() != 4
        || rim.iter().any(|m| m.count_ones() > 2)
        || keys.len() * 2 != faces.len() / 3 + 6
    {
        return None;
    }
    let mut best = None;
    let mut cost = f32::INFINITY;
    for a in 0..keys.len() {
        'pair: for b in 0..keys.len() {
            if links[a] & (1 << b) == 0
                || rim[a] != 0 && rim[b] != 0
                || ((links[a] | rim[a]) & (links[b] | rim[b])).count_ones() != 2
            {
                continue;
            }
            let distance = Vec3::from_array(keys[a]).distance_squared(Vec3::from_array(keys[b]));
            // Compare lost surface area and the change in oriented area on
            // surviving faces. Shorter edges break near ties.
            let mut loss = distance * 0.0001;
            let mut out = Vec::with_capacity(faces.len() - 6);
            for (t, ids) in local.chunks_exact(3).zip(faces.chunks_exact(3)) {
                let Some(i) = t.iter().position(|&k| k == a) else {
                    out.extend_from_slice(ids);
                    continue;
                };
                if t.contains(&b) {
                    let [p, q, r] = [t[0], t[1], t[2]].map(|j| Vec3::from_array(keys[j]));
                    loss += (q - p).cross(r - p).length();
                    continue;
                }
                let old = ids[i] as usize;
                let Some(next) =
                    local
                        .chunks_exact(3)
                        .zip(faces.chunks_exact(3))
                        .find_map(|(edge, c)| {
                            let j = edge.iter().position(|&k| k == a)?;
                            if uv[c[j] as usize] != uv[old] {
                                return None;
                            }
                            Some(c[edge.iter().position(|&k| k == b)?])
                        })
                else {
                    continue 'pair;
                };
                let normal = |p: usize| {
                    let p = Vec3::from_array(pos[p]);
                    let q = Vec3::from_array(pos[ids[(i + 1) % 3] as usize]);
                    let r = Vec3::from_array(pos[ids[(i + 2) % 3] as usize]);
                    (q - p).cross(r - p)
                };
                let winding = |p: usize| {
                    let p = glam::Vec2::from_array(uv[p]);
                    let q = glam::Vec2::from_array(uv[ids[(i + 1) % 3] as usize]);
                    let r = glam::Vec2::from_array(uv[ids[(i + 2) % 3] as usize]);
                    (q - p).perp_dot(r - p)
                };
                let n = normal(old);
                let m = normal(next as usize);
                loss += (n - m).length();
                if n.dot(m) <= 0.75 * n.length() * m.length()
                    || winding(old) * winding(next as usize) <= 0.
                {
                    continue 'pair;
                }
                out.extend_from_slice(ids);
                let k = out.len() - 3 + i;
                out[k] = next;
            }
            debug_assert_eq!(out.len() + 6, faces.len());
            if loss < cost {
                cost = loss;
                best = Some(out)
            }
        }
    }
    best
}

// Reclaim one edge from each of the smallest intact fittings and use the
// proceeds to restore all flattened siblings to at least eight triangles.
// Skip heterogeneous assemblies and retain the original total triangle cap.
fn balance(
    source: &[u32],
    pos: &[[f32; 3]],
    uv: &[[f32; 2]],
    baseline: &[u32],
    component: &[usize],
    strips: Option<&[bool]>,
) -> Option<Vec<u32>> {
    let mut shells = std::collections::BTreeMap::<usize, Vec<u32>>::new();
    let mut sizes = vec![0; pos.len()];
    let mut counts = vec![0; pos.len()];
    for t in source.chunks_exact(3) {
        sizes[component[t[0] as usize]] += 1
    }
    for t in baseline.chunks_exact(3) {
        counts[component[t[0] as usize]] += 1
    }
    let mut repetitions = [0; 17];
    for &n in &sizes {
        if (10..=16).contains(&n) {
            repetitions[n] += 1;
        }
    }
    for t in source.chunks_exact(3) {
        let c = component[t[0] as usize];
        let n = sizes[c];
        if (10..=16).contains(&n) && repetitions[n] >= 16 && (counts[c] <= 4 || counts[c] == n) {
            shells.entry(c).or_default().extend_from_slice(t);
            if shells.len() > 1024 {
                return None;
            }
        }
    }
    if shells.len() < 64 {
        return None;
    }
    let mut changes = std::collections::BTreeMap::new();
    let mut donors = Vec::new();
    let mut need = 0;
    for (c, mut faces) in shells {
        let points = || faces.iter().map(|&i| Vec3::from_array(pos[i as usize]));
        let span = points().fold(Vec3::splat(f32::NEG_INFINITY), Vec3::max)
            - points().fold(Vec3::splat(f32::INFINITY), Vec3::min);
        if span.length() > 0.25 {
            continue;
        }
        let Some(next) = contract(&faces, pos, uv) else {
            continue;
        };
        if counts[c] == sizes[c] {
            donors.push((span.length_squared(), c, next));
        } else {
            faces = next;
            while faces.len() > 3 * 8 {
                let Some(next) = contract(&faces, pos, uv) else {
                    break;
                };
                faces = next;
            }
            need += faces.len() / 3 - counts[c];
            changes.insert(c, faces);
        }
    }
    if changes.len() < 16 || need > 2 * donors.len() {
        return None;
    }
    // Keep ridged panels intact. Lock the actual source vertices so the
    // high-frequency pattern does not slide when a curved edge is reduced.
    let locked = strips.unwrap_or_default();
    let mut affected = std::collections::BTreeMap::<usize, Vec<u32>>::new();
    for (i, &v) in locked.iter().enumerate() {
        if v {
            affected.entry(component[i]).or_default();
        }
    }
    if !affected.is_empty() {
        for t in source.chunks_exact(3) {
            if let Some(f) = affected.get_mut(&component[t[0] as usize]) {
                f.extend_from_slice(t);
            }
        }
        for (c, f) in affected {
            if f.len() > 3072 || sizes[c] <= 16 || counts[c] >= sizes[c] {
                continue;
            }
            let target = (counts[c] + (2 * donors.len() - need).min(256)).min(sizes[c]);
            let candidate = meshopt::simplify_with_attributes_and_locks_decoder(
                &f,
                pos,
                uv.as_flattened(),
                &[0.25, 0.25],
                8,
                locked,
                target * 3,
                0.04,
                meshopt::SimplifyOptions::Permissive | meshopt::SimplifyOptions::PreserveFolds,
                None,
            );
            if candidate.len() / 3 <= target
                && candidate.len() / 3 >= counts[c]
                && !super::loses_extent(pos, &f, &candidate)
            {
                need += candidate.len() / 3 - counts[c];
                changes.insert(c, candidate);
            }
        }
    }
    donors.sort_by(|a, b| a.0.total_cmp(&b.0));
    for (_, c, next) in donors.into_iter().take(need.div_ceil(2)) {
        changes.insert(c, next);
    }
    let mut result = Vec::with_capacity(baseline.len());
    for t in baseline.chunks_exact(3) {
        if !changes.contains_key(&component[t[0] as usize]) {
            result.extend_from_slice(t)
        }
    }
    for faces in changes.values() {
        result.extend_from_slice(faces)
    }
    if result.len() > baseline.len() || super::loses_extent(pos, baseline, &result) {
        return None;
    }
    Some(meshopt::optimize_vertex_cache(&result, pos.len()))
}

pub(super) fn refine(
    source: &[u32],
    verts: &[[f32; 6]],
    uv: &[[f32; 2]],
    baseline: &[u32],
    budget: usize,
    redistribute: bool,
    strips: Option<&[bool]>,
) -> Option<Vec<u32>> {
    let count = baseline.len() / 3;
    if !(128..=6000).contains(&count)
        || count > budget
        || source.len() < 2 * baseline.len()
        || source.len() > 3 * 128_000
        || verts.len() > 128_000
    {
        return None;
    }
    let pos: Vec<_> = verts.iter().map(|v| [v[0], v[1], v[2]]).collect();
    let (groups, component) = islands(source, &pos);
    if redistribute && let Some(flags) = link_anchors(&groups, &pos, count) {
        let indices = meshopt::simplify_with_attributes_and_locks_decoder(
            source,
            &pos,
            uv.as_flattened(),
            &[0.01, 0.01],
            8,
            &flags,
            baseline.len(),
            0.075,
            meshopt::SimplifyOptions::Permissive | meshopt::SimplifyOptions::ErrorClamped,
            None,
        );
        if !indices.is_empty()
            && indices.len() <= baseline.len()
            && !super::loses_extent(&pos, source, &indices)
        {
            let mut used = vec![0usize; pos.len()];
            for f in indices.chunks_exact(3) {
                used[component[f[0] as usize]] += 1;
            }
            // Every source shell must survive. Reject candidates that
            // fragment links more than the original simplification.
            if groups.iter().all(|g| used[component[g[0]]] >= 4)
                && islands(&indices, &pos).0.len() < islands(baseline, &pos).0.len()
            {
                return Some(meshopt::optimize_vertex_cache(&indices, verts.len()));
            }
        }
    }
    if groups.len() >= 64
        && let Some(v) = balance(source, &pos, uv, baseline, &component, strips)
    {
        return Some(v);
    }
    if groups.len() < 2 {
        return None;
    }
    let mut anchors = Vec::new();
    let mut checks = 0;
    let mut backing_found = false;
    for group in groups {
        supports(&group, &pos, &mut anchors);
        if group.len() == 8 && checks < 8 {
            let before = anchors.len();
            backing(&group, &pos, source, &mut anchors);
            backing_found |= anchors.len() > before;
            checks += 1;
        }
    }
    anchors.sort_unstable();
    anchors.dedup();
    if anchors.is_empty() || anchors.len() > count / 8 {
        return None;
    }

    let mut retained = vec![false; pos.len()];
    let mut score = |indices: &[u32]| {
        retained.fill(false);
        for &i in indices {
            retained[i as usize] = true
        }
        anchors.iter().filter(|&&i| retained[i]).count()
    };
    let before = score(baseline);
    if before == anchors.len() {
        return None;
    }
    let mut flags = super::seam_flags(&pos, uv);
    for &i in &anchors {
        flags[i] = SimplifyVertex::Lock
    }
    let attr = super::attributes(verts, uv);
    let simplify = |error, options| {
        meshopt::simplify_with_attributes_and_locks_decoder(
            source,
            &pos,
            &attr,
            &[0.02, 0.02, 0.02, 0.15, 0.15],
            20,
            &flags,
            baseline.len(),
            error,
            options | meshopt::SimplifyOptions::RegularizeLight,
            None,
        )
    };
    let mut candidate = simplify(0.02, meshopt::SimplifyOptions::empty());

    if candidate.len() > baseline.len() {
        // Match the existing fit policy. Relax seams only in redistribution mode.
        candidate = if redistribute {
            super::relax_seams(&mut flags);
            super::reduce_preserving_folds(source, &pos, &attr, &flags, baseline.len(), 0.015)
        } else {
            simplify(0.06, meshopt::SimplifyOptions::Permissive)
        };
    }
    if candidate.len() > baseline.len() || candidate.is_empty() {
        return None;
    }
    // Avoid sacrificing an entire screw or label to pay for a cable. Retain
    // the original reduced triangles for any missing islands if they fit.
    let mut present = vec![false; pos.len()];
    for &i in &candidate {
        present[component[i as usize]] = true;
    }
    for t in baseline.chunks_exact(3) {
        if !present[component[t[0] as usize]] {
            if candidate.len() + 3 > baseline.len() {
                return None;
            }
            candidate.extend_from_slice(t);
        }
    }
    if score(&candidate) <= before || super::loses_extent(&pos, baseline, &candidate) {
        return None;
    }
    if !backing_found && !preserves_area(&pos, source, baseline, &candidate, strips) {
        return None;
    }
    Some(meshopt::optimize_vertex_cache(&candidate, verts.len()))
}

// A raised label has dedicated occlusion constraints. A shared strip plan
// may also cover unrelated objects, which must still pass the area check.
fn preserves_area(
    pos: &[[f32; 3]],
    source: &[u32],
    baseline: &[u32],
    candidate: &[u32],
    strips: Option<&[bool]>,
) -> bool {
    if strips.is_some_and(|mask| mask.contains(&true)) {
        return true;
    }
    let projected = |indices: &[u32]| {
        indices.chunks_exact(3).fold(Vec3::ZERO, |sum, t| {
            let [a, b, c] = [t[0], t[1], t[2]].map(|i| Vec3::from_array(pos[i as usize]));
            sum + (b - a).cross(c - a).abs()
        })
    };
    let full = projected(source);
    let loss = |indices: &[u32]| (full - projected(indices)).abs().element_sum();
    loss(candidate) <= loss(baseline)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unrelated_strip_plan_does_not_excuse_lost_projected_area() {
        let p = [[0., 0., 0.], [1., 0., 0.], [1., 1., 0.], [0., 1., 0.]];
        let faces = [0, 1, 2, 0, 2, 3];
        let accepts = |mask| preserves_area(&p, &faces, &faces, &faces[..3], mask);
        assert!(!accepts(None));
        assert!(!accepts(Some(&[false; 4])));
        assert!(accepts(Some(&[true, false, false, false])));
    }

    #[test]
    fn exact_seams_connect_but_close_plates_remain_separate() {
        let p = [
            [0., 0., 0.],
            [1., 0., 0.],
            [0., 1., 0.],
            [-0., 1., 0.],
            [2., 1., 0.],
            [2., 0., 0.],
            [0., 1., 0.0001],
            [2., 1., 0.0001],
            [2., 0., 0.0001],
        ];
        let (groups, labels) = islands(&[0, 1, 2, 3, 4, 5, 6, 7, 8], &p);
        assert_eq!(groups, vec![vec![0, 1, 2, 4, 5], vec![6, 7, 8]]);
        assert_eq!(labels[0], labels[5]);
        assert_ne!(labels[5], labels[8]);
        let (groups, labels) = islands(&[4, 3, 5, 0, 1, 2, 4, 3, 5], &p);
        assert_eq!(groups, vec![vec![4, 3, 5, 0, 1]]);
        assert_eq!(labels, [0, 0, 0, 0, 0, 0, 6, 7, 8]);
        assert_eq!(islands(&[], &p).1, [0, 1, 2, 3, 4, 5, 6, 7, 8]);
    }

    #[test]
    fn oblique_rod_keeps_transverse_support_at_both_ends() {
        let mut p = Vec::new();
        for t in [0., 0.5, 1.] {
            for x in [-0.01, 0.01] {
                for y in [-0.01, 0.01] {
                    p.push([t + x, t - x, y]);
                }
            }
        }
        let mut anchors = Vec::new();
        supports(&(0..p.len()).collect::<Vec<_>>(), &p, &mut anchors);
        anchors.sort_unstable();
        anchors.dedup();
        for start in [0, 8] {
            let at_end = anchors
                .iter()
                .filter(|&&i| (start..start + 4).contains(&i))
                .count();
            assert!(at_end >= 3);
        }
    }

    #[test]
    fn refinement_restores_tube_cross_sections_inside_the_original_budget() {
        let mut v = vec![];
        let mut uv = vec![];
        let mut source = vec![];
        let mut strips = vec![];
        for offset in [0., 1.] {
            let start = v.len() as u32;
            for step in 0..=20 {
                for j in 0..8 {
                    let (y, z) = (std::f32::consts::TAU * j as f32 / 8.).sin_cos();
                    let t = step as f32 / 20.;
                    v.push([t, offset + y * 0.01, z * 0.01, 0., y, z]);
                    uv.push([t, j as f32 / 8.]);
                    if step < 20 {
                        let a = start + step * 8 + j;
                        let b = start + step * 8 + (j + 1) % 8;
                        let face = [a, b, b + 8, a, b + 8, a + 8];
                        source.extend(face);
                        if j < 2 {
                            strips.extend(face)
                        }
                    }
                }
            }
        }
        let out = refine(&source, &v, &uv, &strips, 160, false, None).unwrap();
        assert!(out.len() <= strips.len());
        assert_eq!(
            out,
            refine(&source, &v, &uv, &strips, 160, false, None).unwrap()
        );
        for start in [0, 168] {
            for end in [0, 160] {
                let base = start + end;
                assert!((base..base + 8).filter(|i| out.contains(i)).count() >= 3);
            }
        }
        assert!(refine(&source, &v, &uv, &strips, 159, false, None).is_none());
    }

    #[test]
    fn backing_only_locks_the_support_inside_the_plate() {
        let mut points = Vec::new();
        for z in [0., 0.006, 0.003, -0.02] {
            points.extend([[0., 0., z], [0.4, 0., z], [0.4, 0.3, z], [0., 0.3, z]]);
        }
        let mut anchors = Vec::new();
        backing(
            &[0, 1, 2, 3, 4, 5, 6, 7],
            &points,
            &[0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14],
            &mut anchors,
        );
        assert_eq!(anchors, vec![8, 9, 10]);
    }

    #[test]
    fn shallow_box_keeps_both_planes() {
        let points = std::array::from_fn::<_, 8, _>(|i| {
            [
                (i & 1) as f32 * 0.4,
                (i >> 1 & 1) as f32 * 0.28,
                (i >> 2) as f32 * 0.005,
            ]
        });
        let mut anchors = Vec::new();
        supports(&[0, 1, 2, 3, 4, 5, 6, 7], &points, &mut anchors);
        assert_eq!(anchors, (0..8).collect::<Vec<_>>());
    }

    #[test]
    fn planar_plate_keeps_corners_and_skips_tiny_fittings() {
        let mut plate = [
            [0., 0., 0.],
            [1., 0., 0.],
            [1., 1., 0.],
            [0., 1., 0.],
            [0.2, 0.3, 0.],
            [0.6, 0.2, 0.],
        ];
        let mut anchors = Vec::new();
        supports(&[0, 1, 2, 3, 4, 5], &plate, &mut anchors);
        for i in 0..4 {
            assert!(anchors.contains(&i))
        }
        let mut dense = plate.to_vec();
        dense.extend((1..10).map(|i| [i as f32 / 10., 0.5, 0.]));
        anchors.clear();
        supports(&(0..dense.len()).collect::<Vec<_>>(), &dense, &mut anchors);
        assert!(anchors.len() <= 8);
        assert!((0..4).all(|i| anchors.contains(&i)));

        for p in &mut plate {
            *p = p.map(|x| x * 0.01)
        }
        anchors.clear();
        supports(&[0, 1, 2, 3, 4, 5], &plate, &mut anchors);
        assert!(anchors.is_empty());
    }
}

#[cfg(test)]
mod balance_tests {
    use super::*;
    const OPEN: [u32; 30] = [
        0, 1, 3, 0, 3, 2, 2, 3, 7, 2, 7, 6, 6, 7, 5, 6, 5, 4, 4, 5, 1, 4, 1, 0, 7, 3, 1, 7, 1, 5,
    ];
    fn fitting(offset: f32) -> ([[f32; 3]; 8], [[f32; 2]; 8]) {
        let v = std::array::from_fn(|i| {
            [
                offset + (i / 4) as f32 * 0.06,
                ((i / 2) % 2) as f32 * 0.04,
                (i % 2) as f32 * 0.01,
            ]
        });
        let uv = v.map(|[x, y, z]| [x + z * 0.4, y + z * 0.3]);
        (v, uv)
    }

    #[test]
    fn closed_mesh_and_bad_uvs_are_untouched() {
        let (p, u) = fitting(0.);
        let mut closed = OPEN.to_vec();
        closed.extend([0, 2, 6, 0, 6, 4]);
        assert!(contract(&closed, &p, &u).is_none());
        assert!(contract(&OPEN, &p, &[[0., 0.]; 8]).is_none());
        let next = contract(&OPEN, &p, &u).unwrap();
        assert_eq!(next.len(), 24);
        let mut edges = std::collections::BTreeSet::new();
        for t in next.chunks_exact(3) {
            for i in 0..3 {
                let edge = (t[i], t[(i + 1) % 3]);
                assert!(edges.insert(edge));
            }
        }
        let mut rim: Vec<_> = edges
            .iter()
            .copied()
            .filter(|&(a, b)| !edges.contains(&(b, a)))
            .collect();
        assert_eq!(rim.len(), 4);
        let start = rim[0].0;
        let mut at = start;
        while !rim.is_empty() {
            let next = rim.iter().position(|&(a, _)| a == at).unwrap();
            at = rim.swap_remove(next).1;
            assert_eq!(at == start, rim.is_empty());
        }
    }

    #[test]
    fn restores_repeated_fittings_without_spending_extra_triangles() {
        let (mut p, mut u, mut source, mut reduced) = (vec![], vec![], vec![], vec![]);
        for i in 0..64 {
            let (v, t) = fitting(i as f32 * 0.15);
            p.extend(v);
            u.extend(t);
            let faces = OPEN.map(|id| id + i * 8);
            source.extend(faces);
            reduced.extend_from_slice(&faces[if i < 16 { 24 } else { 0 }..]);
        }
        let (_, groups) = islands(&source, &p);
        assert!(balance(&source, &p, &u, &source, &groups, None).is_none());
        let fixed = balance(&source, &p, &u, &reduced, &groups, None).unwrap();
        assert_eq!(fixed.len(), reduced.len());
        let mut counts = [0; 64];
        for t in fixed.chunks_exact(3) {
            assert!(t.iter().all(|i| i / 8 == t[0] / 8));
            counts[(t[0] / 8) as usize] += 1;
        }
        assert_eq!(counts, [8; 64]);

        // A separate heavily reduced sheet brings the assembly past
        // refine's 2:1 gate. Its two remaining faces cannot fund repairs.
        let start = p.len() as u32;
        for y in 0..=16 {
            for x in 0..=16 {
                let t = [x as f32 / 16., y as f32 / 16.];
                p.push([t[0], t[1], 1.]);
                u.push(t);
                if x < 16 && y < 16 {
                    let i = start + y * 17 + x;
                    source.extend([i, i + 1, i + 17, i + 17, i + 1, i + 18]);
                }
            }
        }
        let sheet = [0, 16, 272, 272, 16, 288].map(|i| start + i);
        reduced.extend(sheet);
        let verts: Vec<_> = p.iter().map(|&[x, y, z]| [x, y, z, 0., 0., 1.]).collect();
        let result = refine(
            &source,
            &verts,
            &u,
            &reduced,
            reduced.len() / 3,
            false,
            None,
        )
        .unwrap();
        let mut expected = fixed;
        expected.extend(sheet);
        let sorted = |indices: &[u32]| {
            let mut faces = indices.as_chunks::<3>().0.to_vec();
            faces.sort_unstable();
            faces
        };
        assert_eq!(result.len(), reduced.len());
        assert_eq!(sorted(&result), sorted(&expected));
    }
}

#[test]
fn link_anchors_keep_both_ends_and_reject_underfunded_groups() {
    let mut pos = Vec::new();
    let mut groups = Vec::new();
    for i in 0..10 {
        let start = pos.len();
        for j in 0..80 {
            let t = std::f32::consts::TAU * j as f32 / 80.;
            pos.push([
                i as f32 + 0.15 * t.cos(),
                0.03 * t.sin(),
                0.005 * (t * 3.).sin(),
            ]);
        }
        groups.push((start..pos.len()).collect::<Vec<_>>());
    }
    assert!(link_anchors(&groups, &pos, 159).is_none());
    let locks = link_anchors(&groups, &pos, 200).unwrap();
    for g in groups {
        assert!(locks[g[0]] == SimplifyVertex::Lock);
        assert!(locks[g[40]] == SimplifyVertex::Lock);
    }
}
