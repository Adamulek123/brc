//! Recover the broad surface direction when heavy reduction leaves rim
//! normals on a curved, clear sheet. Material and static checks live in
//! geometry(). Work is shared across the scene, including rejected fits.
use glam::Vec3;

pub(super) const SEARCH_LIMIT: usize = 4_000_000;
const MAX_FACES: usize = 32_768;
const MAX_ROWS: usize = 6_000;
const BROAD: f32 = 0.55;

struct Face {
    center: Vec3,
    cross: Vec3,
    area: f32,
}

fn point(row: &[f32; 6]) -> Vec3 {
    Vec3::from_slice(row)
}

fn face(vertices: &[[f32; 6]], t: &[u32]) -> Option<Face> {
    let get = |i: u32| vertices.get(i as usize).map(point);
    let (a, b, c) = (get(t[0])?, get(t[1])?, get(t[2])?);
    let cross = (b - a).cross(c - a);
    let area = cross.length();
    (area.is_finite() && area > 0.).then_some(Face {
        center: (a + b + c) / 3.,
        cross,
        area,
    })
}

/// Split the bevel off the broad sheet when one of its corners would
/// inherit an opposing normal. Check the actual packed grid; even a tiny
/// reversed triangle can catch a bright reflection on its wrong side.
pub(super) fn fit(
    bind: &[[f32; 6]],
    good: &[u32],
    rows: &mut Vec<[f32; 6]>,
    levels: &mut [u32],
    uv: &mut Vec<[f32; 2]>,
    work: &mut usize,
) -> Option<usize> {
    if rows.len() > MAX_ROWS || levels.len() > 18000 || uv.len() != rows.len() {
        return None;
    }
    let mut fitted = rows.clone();
    let count = fit_bounded(bind, good, &mut fitted, levels, work)?;
    let mut hard = Vec::new();
    for (i, t) in levels.chunks_exact(3).enumerate() {
        let q =
            [t[0], t[1], t[2]].map(|id| (point(&fitted[id as usize]) * 16383.).round().as_dvec3());
        let face = (q[1] - q[0]).cross(q[2] - q[0]).try_normalize()?;
        if t.iter().any(|&id| {
            let n = Vec3::from_slice(&fitted[id as usize][3..]);
            face.dot((n * 32767.).round().as_dvec3()) <= 0.
        }) {
            hard.push((3 * i, face.as_vec3()));
        }
    }
    if fitted.len() + 3 * hard.len() > MAX_ROWS {
        return None;
    }
    for (i, n) in hard {
        for id in &mut levels[i..i + 3] {
            let mut row = fitted[*id as usize];
            row[3..].copy_from_slice(&n.to_array());
            uv.push(uv[*id as usize]);
            *id = fitted.len() as u32;
            fitted.push(row);
        }
    }
    *rows = fitted;
    Some(count)
}

/// Coordinates are in normalized stage space. Only publish a complete fit.
fn fit_bounded(
    bind: &[[f32; 6]],
    good: &[u32],
    rows: &mut [[f32; 6]],
    levels: &[u32],
    work: &mut usize,
) -> Option<usize> {
    let count = good.len() / 3;
    if !(64..=MAX_FACES).contains(&count)
        || !good.len().is_multiple_of(3)
        || rows.is_empty()
        || levels.is_empty()
        || !levels.len().is_multiple_of(3)
        || levels.len() > good.len() / 4
    {
        return None;
    }
    // At most 1 MiB of face and distance arrays plus the pending normals.
    *work = work.checked_sub(count * (rows.len() + 1))?;
    let mut faces = Vec::with_capacity(count);
    let mut sum = Vec3::ZERO;
    let mut area = 0.;
    for tri in good.chunks_exact(3) {
        let f = face(bind, tri)?;
        area += f.area;
        sum += f.cross;
        faces.push(f);
    }
    // A consistently wound sheet has a dominant direction even away from
    // the scene origin. Closed walls and opposing layers cancel instead.
    let axis = sum.try_normalize()?;
    if sum.length() < 0.7 * area {
        return None;
    }
    faces.retain(|f| f.cross.dot(axis) > BROAD * f.area);
    let broad: f32 = faces.iter().map(|f| f.area).sum();
    let resultant: Vec3 = faces.iter().map(|f| f.cross).sum();
    // Leave planar panels, including those with a narrow bevel, alone.
    if faces.len() < 7 || broad < 0.9 * area || resultant.length() >= 0.9998 * broad {
        return None;
    }

    let mut distances = Vec::with_capacity(faces.len());
    let mut normals = Vec::with_capacity(rows.len());
    let mut disagreement = false;
    for row in rows.iter() {
        let p = (point(row) * 16383.).round() / 16383.;
        distances.clear();
        distances.extend(faces.iter().map(|f| p.distance_squared(f.center)));
        // The seventh nearest centroid sets the Gaussian bandwidth. A
        // small variance floor stabilizes tightly tessellated borders.
        let variance = *distances.select_nth_unstable_by(6, f32::total_cmp).1 + 0.0001;
        let mut direction = Vec3::ZERO;
        let mut mass = 0.;
        for f in &faces {
            let weight = (-p.distance_squared(f.center) / variance).exp();
            direction += weight * f.cross;
            mass += weight * f.area;
        }
        // Do not blend across a sharp fold or spatially close layers.
        if direction.length() < 0.94 * mass {
            return None;
        }
        let normal = direction.try_normalize()?;
        disagreement |= normal.dot(Vec3::from_slice(&row[3..])) < 0.7;
        normals.push(normal);
    }
    if !disagreement {
        return None;
    }
    // Require the reconstructed field to agree with the retained surface,
    // allowing for narrow triangles at its perimeter.
    let mut alignment = 0.;
    let mut total = 0.;
    for tri in levels.chunks_exact(3) {
        let f = face(rows, tri)?;
        for &i in tri {
            alignment += f.cross.dot(normals[i as usize]);
            total += f.area;
        }
    }
    if alignment < 0.9 * total {
        return None;
    }
    for (row, n) in rows.iter_mut().zip(normals) {
        row[3..].copy_from_slice(&n.to_array());
    }
    Some(rows.len())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sheet(bend: f32) -> (Vec<[f32; 6]>, Vec<u32>) {
        let mut vertices = Vec::new();
        let mut indices = Vec::new();
        for j in 0..=8 {
            for i in 0..=8 {
                let x = i as f32 / 4. - 1.;
                let y = j as f32 / 4. - 1.;
                vertices.push([x, y, bend * x * x, 0., 0., 1.]);
                if i < 8 && j < 8 {
                    let a = 9 * j + i;
                    indices.extend([a, a + 1, a + 10, a, a + 10, a + 9]);
                }
            }
        }
        (vertices, indices)
    }

    const QUAD: [u32; 6] = [0, 1, 2, 0, 2, 3];

    fn corners(vertices: &[[f32; 6]]) -> [[f32; 6]; 4] {
        let mut rows = [0, 8, 80, 72].map(|i| vertices[i]);
        rows[0][3..].copy_from_slice(&[0., 1., 0.]);
        rows
    }

    #[test]
    fn recovers_curvature_on_both_edges() {
        let (vertices, indices) = sheet(0.15);
        let mut rows = corners(&vertices);
        let before = rows;
        let mut work = SEARCH_LIMIT;
        assert_eq!(
            fit_bounded(&vertices, &indices, &mut rows, &QUAD, &mut work),
            Some(4)
        );
        assert!(rows[0][3] > 0.1 && rows[1][3] < -0.1);
        for (row, old) in rows.iter().zip(before) {
            assert_eq!(row[..3], old[..3]);
            assert!(Vec3::from_slice(&row[3..]).is_normalized());
        }
        assert!(work < SEARCH_LIMIT);
    }

    #[test]
    fn preserves_planes_opposing_layers_and_aligned_normals() {
        for bend in [0., 0.15] {
            let (vertices, mut indices) = sheet(bend);
            let mut rows = corners(&vertices);
            if bend > 0. {
                let mut aligned = rows;
                aligned[0][3..].copy_from_slice(&[0., 0., 1.]);
                assert!(
                    fit_bounded(&vertices, &indices, &mut aligned, &QUAD, &mut {
                        SEARCH_LIMIT
                    })
                    .is_none()
                );
                indices.extend(indices.clone().into_iter().rev());
            }
            let before = rows;
            assert!(
                fit_bounded(&vertices, &indices, &mut rows, &QUAD, &mut { SEARCH_LIMIT }).is_none()
            );
            assert_eq!(rows, before);
        }
    }

    #[test]
    fn splits_a_small_reversed_edge_and_preserves_uvs() {
        let (vertices, indices) = sheet(0.15);
        let mut rows = corners(&vertices).to_vec();
        let mut near = rows[0];
        near[1] += 0.01;
        rows.push(near);
        let mut uv = vec![[0., 0.], [1., 0.], [1., 1.], [0., 1.], [0., 0.005]];
        let mut levels = vec![0, 1, 2, 0, 2, 3, 0, 4, 1];
        assert_eq!(
            fit(&vertices, &indices, &mut rows, &mut levels, &mut uv, &mut {
                SEARCH_LIMIT
            }),
            Some(5)
        );
        assert_eq!(levels[6..], [5, 6, 7]);
        assert_eq!(uv[5..], [uv[0], uv[4], uv[1]]);
        for row in &rows[5..] {
            assert!(row[5] < -0.99);
        }
    }

    #[test]
    fn checks_winding_after_rounding_and_rejects_collapse_atomically() {
        let (vertices, indices) = sheet(0.15);
        let mut rows = corners(&vertices).to_vec();
        // In grid units the oblique edge (4,2) has positive cross product
        // with (2.51,1.4), but negative with its packed value (3,1).
        for [x, y] in [[0., 0.], [4., 2.], [2.51, 1.4], [0.2, 0.3]] {
            rows.push([x / 16383., y / 16383., 0., 0., 0., 1.]);
        }
        let mut uv: Vec<_> = rows.iter().map(|p| [p[0], p[1]]).collect();
        let mut levels = [0, 1, 2, 0, 2, 3, 4, 5, 6, 4, 5, 7];
        assert!(face(&rows, &levels[6..9]).unwrap().cross.z > 0.);
        assert!(face(&rows, &levels[9..]).unwrap().cross.z > 0.);
        let before = (rows.clone(), uv.clone(), levels);
        let mut work = SEARCH_LIMIT;
        assert!(
            fit(
                &vertices,
                &indices,
                &mut rows,
                &mut levels,
                &mut uv,
                &mut work
            )
            .is_none()
        );
        assert_eq!((&rows, &uv, levels), (&before.0, &before.1, before.2));
        // Omit the collapsed face. Only the reversed face needs new normals.
        assert_eq!(
            fit(
                &vertices,
                &indices,
                &mut rows,
                &mut levels[..9],
                &mut uv,
                &mut work
            ),
            Some(8)
        );
        assert_eq!(levels[6..9], [8, 9, 10]);
        assert_eq!(uv[8..], uv[4..7]);
        assert!(rows[8..].iter().all(|row| row[5] < -0.99));
    }

    #[test]
    fn rejects_exhaustion_and_invalid_targets_atomically() {
        let (vertices, indices) = sheet(0.15);
        let mut rows = corners(&vertices);
        let before = rows;
        let mut budget = 1;
        assert!(fit_bounded(&vertices, &indices, &mut rows, &QUAD, &mut budget).is_none());
        assert_eq!(budget, 1);
        for target in [[0, 1, 2, 0, 2, 4], [0, 2, 1, 0, 3, 2]] {
            assert!(
                fit_bounded(&vertices, &indices, &mut rows, &target, &mut {
                    SEARCH_LIMIT
                })
                .is_none()
            );
            assert_eq!(rows, before);
        }
    }
}
