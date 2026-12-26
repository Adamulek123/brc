//! Preserve disconnected details when even one tetrahedron per island
//! would exceed a static fit budget. Only used with untextured materials.
use glam::Vec3;
use std::collections::{HashMap, HashSet};

struct Island {
    ids: Vec<u32>,
    center: Vec3,
    axes: [Vec3; 3],
}

fn bounds(ids: Vec<u32>, verts: &[[f32; 6]]) -> Option<Island> {
    // Take the longest chord, then the longest chord perpendicular to it,
    // then the remaining thickness. No preferred camera or world direction.
    let p = |i: u32| Vec3::from_slice(&verts[i as usize]);
    let mut center = Vec3::ZERO;
    let mut axes = [Vec3::ZERO; 3];
    for k in 0..3 {
        let mut longest = Vec3::ZERO;
        for (i, &a) in ids.iter().enumerate() {
            for &b in &ids[..i] {
                let mut d = p(a) - p(b);
                for &axis in &axes[..k] {
                    d -= axis * (d.dot(axis) / axis.length_squared());
                }
                if d.length_squared() > longest.length_squared() {
                    longest = d;
                    if k == 0 {
                        center = (p(a) + p(b)) * 0.5;
                    }
                }
            }
        }
        // The entire scene spans 3.65 units. Reject large solids, sheets,
        // needles and details too thin for the packed position grid.
        let width = longest.length();
        if !(4.0 / 16383.0..=0.125).contains(&width) || width < axes[0].length() / 8.0 {
            return None;
        }
        axes[k] = longest;
    }
    Some(Island { ids, center, axes })
}

pub(super) fn reduce(
    idx: &[u32],
    verts: &[[f32; 6]],
    budget: usize,
) -> Option<(Vec<u32>, Vec<[f32; 6]>)> {
    const MIN_ISLANDS: usize = 32;
    const MAX_VERTS: usize = 32;
    let faces = idx.len() / 3;
    if budget < MIN_ISLANDS
        || faces < 4 * MIN_ISLANDS
        || !(2 * budget..=64 * budget).contains(&faces)
    {
        return None;
    }

    // Weld positions across normal/UV splits. Require consistently wound
    // closed surfaces, so open foliage and separate sheets stay untouched.
    let mut welded = HashMap::new();
    let mut links = HashMap::<u32, Vec<u32>>::new();
    let mut edges = HashSet::new();
    for face in idx.chunks_exact(3) {
        let [a, b, c] = [face[0], face[1], face[2]].map(|i| {
            let [x, y, z, ..] = verts[i as usize];
            let key = [x, y, z].map(|v| if v == 0.0 { 0 } else { v.to_bits() });
            *welded.entry(key).or_insert(i)
        });
        for edge @ (from, to) in [(a, b), (b, c), (c, a)] {
            if !edges.insert(edge) {
                return None;
            }
            links.entry(from).or_default().push(to);
        }
    }
    if edges.iter().any(|&(a, b)| !edges.contains(&(b, a))) {
        return None;
    }

    let mut islands = Vec::new();
    for &root in idx {
        if !links.contains_key(&root) {
            continue;
        }
        let mut stack = vec![root];
        let mut ids = Vec::new();
        let mut corners = 0;
        while let Some(i) = stack.pop() {
            if let Some(neighbors) = links.remove(&i) {
                ids.push(i);
                if ids.len() > MAX_VERTS {
                    return None;
                }
                corners += neighbors.len();
                stack.extend(neighbors);
            }
        }
        // A closed triangular surface without holes has F = 2V - 4.
        // Avoid filling rings or pinched shells sharing a vertex.
        if ids.len() < 4 || corners != 3 * (2 * ids.len() - 4) {
            return None;
        }
        islands.push(bounds(ids, verts)?);
    }
    let count = islands.len();
    if count < MIN_ISLANDS || !(count..4 * count).contains(&budget) {
        return None;
    }

    // Keep at least one centered triangle per solid. Spend three extra
    // faces on each of the largest solids to add two intersecting diamonds.
    // A diamond inscribed on the axes would lose much of a rounded outline.
    // Scale its radii by 1.2, between inscribed and area-matched (sqrt(pi/2)).
    let area = |i: &Island| i.axes[0].length_squared() * i.axes[1].length_squared();
    islands.sort_by(|a, b| area(b).total_cmp(&area(a)));
    let mut remaining = budget - count;
    let mut out = Vec::with_capacity(budget * 3);
    let mut adjusted = verts.to_vec();
    for Island { ids, center, axes } in islands {
        let [u, v, w] = axes.map(|axis| axis * 0.6);
        let mut write = |i: usize, offset: Vec3| {
            let point = center + offset;
            if point.abs().max_element() > 2.0 {
                return None;
            }
            let row = &mut adjusted[ids[i] as usize];
            row[..3].copy_from_slice(&point.to_array());
            row[3..].copy_from_slice(&offset.normalize().to_array());
            Some(())
        };
        if remaining >= 3 && ids.len() >= 6 {
            for (i, offset) in [u, -u, v, -v, w, -w].into_iter().enumerate() {
                write(i, offset)?;
            }
            for i in [2, 4] {
                out.extend([ids[0], ids[i], ids[1], ids[0], ids[1], ids[i + 1]]);
            }
            remaining -= 3;
        } else {
            write(0, u)?;
            write(1, -0.5 * u + 0.8660254 * v)?;
            write(2, -0.5 * u - 0.8660254 * v)?;
            out.extend_from_slice(&ids[..3]);
        }
    }
    Some((out, adjusted))
}

#[cfg(test)]
mod tests {
    use super::*;

    // Separate corners simulate hard normals and UV seams in exported solids.
    fn solids(count: usize) -> (Vec<u32>, Vec<[f32; 6]>) {
        let mut verts = Vec::new();
        for i in 0..count {
            let center = Vec3::X * (i as f32 - 16.0) * 0.1;
            let radius = if i < 16 { 0.01 } else { 0.02 };
            for [a, b] in [
                [Vec3::X, Vec3::Y],
                [Vec3::Y, -Vec3::X],
                [-Vec3::X, -Vec3::Y],
                [-Vec3::Y, Vec3::X],
            ] {
                for dir in [a, b, Vec3::Z, b, a, -Vec3::Z] {
                    let [x, y, z] = (center + radius * dir).to_array();
                    verts.push([x, y, z, 0., 0., 1.]);
                }
            }
        }
        ((0..verts.len() as u32).collect(), verts)
    }

    #[test]
    fn retains_each_solid_and_spends_more_on_larger_ones() {
        let (idx, verts) = solids(32);
        let (out, adjusted) = reduce(&idx, &verts, 80).unwrap();
        assert_eq!(out.len(), 80 * 3);
        assert_eq!(
            reduce(&idx, &verts, 80).unwrap(),
            (out.clone(), adjusted.clone())
        );
        let mut counts = [0; 32];
        for triangle in out.chunks_exact(3) {
            let island = triangle[0] / 24;
            counts[island as usize] += 1;
            for &i in triangle {
                assert_eq!(i / 24, island);
                let v = adjusted[i as usize];
                assert!((Vec3::from_slice(&v[3..]).length() - 1.).abs() < 1e-5);
            }
        }
        assert_eq!(counts[..16], [1; 16]);
        assert_eq!(counts[16..], [4; 16]);
    }

    #[test]
    fn refuses_an_open_shell_even_with_enough_closed_islands() {
        let (idx, verts) = solids(33);
        assert!(reduce(&idx, &verts, 80).is_some());
        assert!(reduce(&idx[3..], &verts, 80).is_none());
    }

    #[test]
    fn declines_large_or_thin_shells_and_inappropriate_budgets() {
        let (idx, verts) = solids(32);
        assert!(reduce(&idx, &verts, 31).is_none());
        assert!(reduce(&idx, &verts, 128).is_none());
        let mut large = verts.clone();
        let center = Vec3::X * -1.6;
        for v in &mut large[..24] {
            let point = center + (Vec3::from_slice(v) - center) * 7.;
            v[..3].copy_from_slice(&point.to_array());
        }
        assert!(reduce(&idx, &large, 80).is_none());
        let mut thin = verts;
        for v in &mut thin[..24] {
            v[2] *= 0.1;
        }
        assert!(reduce(&idx, &thin, 80).is_none());
    }

    #[test]
    fn refuses_expansion_beyond_packed_position_range() {
        let (idx, mut verts) = solids(32);
        for v in &mut verts[31 * 24..] {
            v[2] += 1.98;
        }
        assert!(verts.iter().all(|v| v[2] <= 2.0));
        assert!(reduce(&idx, &verts, 80).is_none());
    }
}
