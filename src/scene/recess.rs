//! A shallow pocket underneath a separate plaque can disappear without changing
//! the silhouette. Protect both ends of short wall edges on a broad inset face.
use glam::Vec3;
use std::collections::HashMap;

use super::position_key;

pub(super) fn anchors(source: &[u32], pos: &[[f32; 3]]) -> Vec<usize> {
    let point = |i: u32| Vec3::from_array(pos[i as usize]);
    // Positions are normalized to 3.65 units. A useful recess must have
    // both a broad floor and an appreciable area in the source.
    let mut floors = Vec::new();
    for tri in source.chunks_exact(3) {
        let ids = [tri[0], tri[1], tri[2]];
        let [a, b, c] = ids.map(point);
        let area = (b - a).cross(c - a);
        if area.length_squared() >= 0.012_f32.powi(2)
            && a.distance_squared(b)
                .max(a.distance_squared(c))
                .max(b.distance_squared(c))
                >= 0.25 * 0.25
        {
            if floors.len() >= 512 {
                return Vec::new();
            }
            floors.push((ids, area.normalize()));
        }
    }
    if floors.len() < 2 {
        return Vec::new();
    }
    // UV and normal seams split the floor from the wall. Match exact
    // positions, and ignore edges between nearby disconnected surfaces.
    let mut walls: HashMap<_, Vec<u32>> = HashMap::new();
    for &(ids, _) in &floors {
        for id in ids {
            walls.entry(position_key(pos[id as usize])).or_default();
        }
    }
    for t in source.chunks_exact(3) {
        for (i, j) in [(0, 1), (1, 2), (2, 0)] {
            let d = point(t[i]).distance_squared(point(t[j]));
            if (0.001 * 0.001..=0.02 * 0.02).contains(&d) {
                for (a, b) in [(i, j), (j, i)] {
                    if let Some(ends) = walls.get_mut(&position_key(pos[t[a] as usize]))
                        && ends.len() < 8
                    {
                        ends.push(t[b]);
                    }
                }
            }
        }
    }
    let mut out = Vec::new();
    for (ids, n) in floors {
        let mut rim = [0; 3];
        let mut depth = 0.;
        if ids.iter().enumerate().all(|(i, &a)| {
            walls[&position_key(pos[a as usize])].iter().any(|&b| {
                let edge = point(b) - point(a);
                let height = edge.dot(n);
                if height < 0.999 * edge.length()
                    || (i > 0 && (height - depth).abs() > depth * 0.03)
                {
                    return false;
                }
                if i == 0 {
                    depth = height;
                }
                rim[i] = b;
                true
            })
        }) {
            out.extend(ids.into_iter().chain(rim).map(|id| id as usize));
        }
    }
    out.sort_unstable();
    out.dedup();
    if !(8..=32).contains(&out.len()) {
        out.clear();
    }
    out
}

#[cfg(test)]
mod tests {
    use super::super::{Reduction, optimize};
    use super::anchors;

    fn pocket(height: f32, width: f32) -> (Vec<u32>, Vec<[f32; 3]>) {
        let mut p = Vec::new();
        for z in [0., 0., height] {
            for (x, y) in [(0., 0.), (width, 0.), (width, 0.2), (0., 0.2)] {
                p.push([x, y, z]);
            }
        }
        // Floor vertices and wall bases have separate indices at the UV seam.
        let mut idx = vec![0, 1, 2, 0, 2, 3];
        for i in 0..4 {
            let a = 4 + i;
            let b = 4 + (i + 1) % 4;
            idx.extend([a, a + 4, b, b, a + 4, b + 4]);
        }
        (idx, p)
    }

    #[test]
    fn only_a_broad_inset_with_a_matching_rim_gets_locks() {
        let (idx, pos) = pocket(0.009, 0.5);
        assert_eq!(anchors(&idx, &pos), [0, 1, 2, 3, 8, 9, 10, 11]);
        for (height, width) in [(0., 0.5), (-0.009, 0.5), (0.07, 0.5), (0.009, 0.08)] {
            let (idx, pos) = pocket(height, width);
            assert!(anchors(&idx, &pos).is_empty());
        }
        // Dense meshes skip detection even when they contain a matching pocket.
        assert!(anchors(&idx.repeat(257), &pos).is_empty());

        let mut uneven = pos.clone();
        uneven[8][2] *= 1.5;
        assert!(anchors(&idx, &uneven).is_empty());

        // The wall is close to the floor, but disconnected from it.
        let mut detached = pos;
        for p in &mut detached[4..] {
            p[2] += 0.0001;
        }
        assert!(anchors(&idx, &detached).is_empty());
    }

    #[test]
    fn adaptive_reduction_keeps_the_floor_and_walls_under_budget() {
        let (mut idx, mut pos) = pocket(0.009, 0.5);
        let pocket_indices = idx.len();
        // Surround the opening with a flat lip.
        pos.extend([
            [-0.1, -0.1, 0.009],
            [0.6, -0.1, 0.009],
            [0.6, 0.3, 0.009],
            [-0.1, 0.3, 0.009],
        ]);
        for i in 0..4 {
            let a = 8 + i;
            let b = 8 + (i + 1) % 4;
            idx.extend([a, a + 4, b, b, a + 4, b + 4]);
        }
        // Small tetrahedra compete for the same triangle budget.
        for x in 0..10 {
            for y in 0..8 {
                let i = pos.len() as u32;
                let x = 1. + x as f32 * 0.2;
                let y = y as f32 * 0.2;
                let d = 0.06;
                pos.extend([[x, y, 0.], [x + d, y, 0.], [x, y + d, 0.], [x, y, d]]);
                idx.extend([0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3].map(|j| i + j));
            }
        }
        let verts: Vec<_> = pos.iter().map(|&[x, y, z]| [x, y, z, 0., 0., 1.]).collect();
        let mut uv = vec![[0., 0.]; verts.len()];
        uv[..4].fill([0.5, 0.5]);
        for mode in [Reduction::Adaptive, Reduction::AdaptiveRedistribute] {
            let levels = optimize(&idx, &verts, &uv, 256, 1, false, mode);
            let reduced = &levels[0];
            assert!(reduced.len() <= 256 * 3);
            for face in idx[..pocket_indices].chunks_exact(3) {
                assert!(reduced.chunks_exact(3).any(|t| t == face), "lost {face:?}");
            }
        }
    }
}
