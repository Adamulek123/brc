//! Transfer the source's smooth normal field to a reduced static surface.
//! Only positions, indices, and authored normals participate. Coordinates are
//! in normalized stage space. Nothing is published until all queries succeed.
//! Peak scratch per call stays below 2.5 MiB on 64-bit targets (65,536
//! source centroids, 16,384 bounds, 6,000 sample sets, 18,000 normals).
use glam::Vec3;

const LEAF: usize = 8;
const SOURCE_LIMIT: usize = 65_536;
const TARGET_LIMIT: usize = 6_000;
// Bound even adversarial overlapping geometry. Each BVH node and each
// triangle distance test consumes one unit, shared across every sample.
pub(super) const SEARCH_LIMIT: usize = 6_000_000;
const DISTANCE: f32 = 0.028;
const MIN_COSINE: f32 = 0.978;
const MAX_DELTA: f32 = 0.12;
const PRIOR: f32 = 0.05;
const STEPS: usize = 10;
const S: f32 = 7. / 60.;
const L: f32 = 1. - 2. * S;
const QUADRATURE: [[f32; 3]; 7] = [
    [L, S, S],
    [S, L, S],
    [S, S, L],
    [1. / 3.; 3],
    [0., 0.5, 0.5],
    [0.5, 0., 0.5],
    [0.5, 0.5, 0.],
];

fn ids(t: &[u32]) -> [usize; 3] {
    [t[0] as usize, t[1] as usize, t[2] as usize]
}

fn blend([a, b, c]: [Vec3; 3], [u, v, w]: [f32; 3]) -> Vec3 {
    a * u + b * v + c * w
}

// Return the squared distance and barycentric coordinates of the nearest
// point on a nondegenerate triangle. Outside the face, clamp to its edges.
fn closest([a, b, c]: [Vec3; 3], p: Vec3, face: Vec3) -> Option<(f32, [f32; 3])> {
    let ab = b - a;
    let ac = c - a;
    let n = ab.cross(ac);
    let d = n.length_squared();
    if d < 1e-22 || n.dot(face) <= 0. {
        return None;
    }
    let v = (p - a).cross(ac).dot(n);
    let w = ab.cross(p - a).dot(n);
    if v >= 0. && w >= 0. && v + w <= d {
        let v = v / d;
        let w = w / d;
        return Some((p.distance_squared(a + ab * v + ac * w), [1. - v - w, v, w]));
    }
    let mut best = (f32::INFINITY, [0.; 3]);
    for (i, (x, y)) in [(a, b), (b, c), (c, a)].into_iter().enumerate() {
        let e = y - x;
        let t = ((p - x).dot(e) / e.length_squared().max(f32::MIN_POSITIVE)).clamp(0., 1.);
        let dist = p.distance_squared(x + e * t);
        if dist < best.0 {
            let mut weights = [0.; 3];
            weights[i] = 1. - t;
            weights[(i + 1) % 3] = t;
            best = (dist, weights);
        }
    }
    Some(best)
}

#[derive(Clone, Copy)]
struct Bounds {
    lo: Vec3,
    hi: Vec3,
}
impl Bounds {
    const EMPTY: Self = Self {
        lo: Vec3::splat(f32::INFINITY),
        hi: Vec3::splat(f32::NEG_INFINITY),
    };

    fn include(&mut self, p: Vec3) {
        self.lo = self.lo.min(p);
        self.hi = self.hi.max(p);
    }

    fn distance(self, p: Vec3) -> f32 {
        p.distance_squared(p.clamp(self.lo, self.hi))
    }
}

struct Face {
    center: Vec3,
    index: u32,
}

struct Index<'a> {
    bind: &'a [[f32; 6]],
    indices: &'a [u32],
    order: Vec<Face>,
    bounds: Vec<Bounds>,
}

struct Query {
    point: Vec3,
    direction: Vec3,
    face: Vec3,
    distance: f32,
    ambiguous: bool,
    normal: Vec3,
}

impl<'a> Index<'a> {
    fn new(bind: &'a [[f32; 6]], indices: &'a [u32]) -> Self {
        let order: Vec<_> = indices
            .chunks_exact(3)
            .enumerate()
            .map(|(index, t)| {
                let [a, b, c] = ids(t).map(|i| Vec3::from_slice(&bind[i]));
                Face {
                    center: (a + b + c) / 3.,
                    index: index as u32,
                }
            })
            .collect();
        let n = order.len();
        let mut tree = Self {
            bind,
            indices,
            order,
            bounds: vec![Bounds::EMPTY; 2 * n.div_ceil(LEAF).next_power_of_two()],
        };
        tree.build(1, 0, n);
        tree
    }

    // Median splits guarantee depth <= 13, including identical centroids.
    fn build(&mut self, node: usize, begin: usize, end: usize) -> Bounds {
        let mut bounds = Bounds::EMPTY;
        let faces = &mut self.order[begin..end];
        if faces.len() <= LEAF {
            for f in faces {
                for i in ids(&self.indices[3 * f.index as usize..]) {
                    bounds.include(Vec3::from_slice(&self.bind[i]));
                }
            }
        } else {
            for f in &*faces {
                bounds.include(f.center);
            }
            let span = bounds.hi - bounds.lo;
            let axis = if span.x >= span.y && span.x >= span.z {
                0
            } else if span.y >= span.z {
                1
            } else {
                2
            };
            let mid = (begin + end) / 2;
            faces.select_nth_unstable_by(mid - begin, |a, b| {
                a.center[axis]
                    .total_cmp(&b.center[axis])
                    .then(a.index.cmp(&b.index))
            });
            bounds = self.build(2 * node, begin, mid);
            let other = self.build(2 * node + 1, mid, end);
            bounds.include(other.lo);
            bounds.include(other.hi);
        }
        self.bounds[node] = bounds;
        bounds
    }

    fn visit(&self, node: usize, faces: &[Face], q: &mut Query, work: &mut usize) -> Option<()> {
        *work = work.checked_sub(1)?;
        if self.bounds[node].distance(q.point) > q.distance {
            return Some(());
        }
        if faces.len() > LEAF {
            let (left, right) = faces.split_at(faces.len() / 2);
            let a = 2 * node;
            let b = a + 1;
            if self.bounds[a].distance(q.point) <= self.bounds[b].distance(q.point) {
                self.visit(a, left, q, work)?;
                self.visit(b, right, q, work)?;
            } else {
                self.visit(b, right, q, work)?;
                self.visit(a, left, q, work)?;
            }
            return Some(());
        }
        *work = work.checked_sub(faces.len())?;
        for entry in faces {
            let corners = ids(&self.indices[3 * entry.index as usize..]);
            let points = corners.map(|i| Vec3::from_slice(&self.bind[i]));
            let Some((dist, bary)) = closest(points, q.point, q.face) else {
                continue;
            };
            if dist > q.distance {
                continue;
            }
            let source = corners.map(|i| Vec3::from_slice(&self.bind[i][3..]));
            let n = blend(source, bary).normalize_or_zero();
            // Coincident faces and unwelded seams can be equally close.
            // Keep the side whose authored direction matches the target.
            let alignment = n.dot(q.direction);
            if dist == q.distance {
                let prior = q.normal.dot(q.direction);
                if alignment == prior {
                    q.ambiguous |= n != q.normal;
                    continue;
                }
                if alignment < prior {
                    continue;
                }
            }
            if alignment > MIN_COSINE {
                q.distance = dist;
                q.normal = n;
                q.ambiguous = false;
            }
        }
        Some(())
    }
}

struct Sample {
    ids: [usize; 3],
    weight: f32,
    // A zero direction denotes an unmatched sample.
    normals: [Vec3; 7],
}

fn samples(
    tree: &Index<'_>,
    rows: &[[f32; 6]],
    levels: &[u32],
    base: &[Vec3],
    work: &mut usize,
) -> Option<Vec<Sample>> {
    let mut out = Vec::with_capacity(levels.len() / 3);
    for tri in levels.chunks_exact(3) {
        let ids = ids(tri);
        // Match the packet's quantized positions. Only adjust normals.
        let points = ids.map(|i| (Vec3::from_slice(&rows[i]) * 16383.).round() / 16383.);
        let [a, b, c] = points;
        let face = (b - a).cross(c - a);
        if face.length_squared() < 1e-22 {
            continue;
        }
        let normals = ids.map(|i| base[i]);
        let mut matched = [Vec3::ZERO; 7];
        for (target, bary) in matched.iter_mut().zip(QUADRATURE) {
            let Some(direction) = blend(normals, bary).try_normalize() else {
                continue;
            };
            let mut q = Query {
                point: blend(points, bary),
                direction,
                face,
                distance: DISTANCE * DISTANCE,
                ambiguous: false,
                normal: Vec3::ZERO,
            };
            tree.visit(1, &tree.order, &mut q, work)?;
            // Equally plausible but conflicting sides cannot justify a change.
            *target = if q.ambiguous { direction } else { q.normal };
        }
        if matched.iter().any(|&v| v != Vec3::ZERO) {
            out.push(Sample {
                ids,
                weight: face.length().max(1e-9).sqrt(),
                normals: matched,
            });
        }
    }
    (!out.is_empty()).then_some(out)
}

fn valid(vertices: &[[f32; 6]], indices: &[u32], limit: usize) -> bool {
    !indices.is_empty()
        && indices.len().is_multiple_of(3)
        && indices.len() <= 3 * limit
        && vertices.len() <= 3 * limit
        && indices.iter().all(|&id| (id as usize) < vertices.len())
        && vertices
            .iter()
            .flatten()
            .all(|x| x.is_finite() && x.abs() <= 2.)
}

/// Fit per-vertex shading directions without changing topology or positions.
/// None means the input is ineligible, the search limit was reached, or
/// nothing survived quantization. In each case rows remain untouched.
#[cfg(test)]
fn fit(bind: &[[f32; 6]], good: &[u32], rows: &mut [[f32; 6]], levels: &[u32]) -> Option<usize> {
    fit_bounded(bind, good, rows, levels, &mut { SEARCH_LIMIT })
}

pub(super) fn fit_bounded(
    bind: &[[f32; 6]],
    good: &[u32],
    rows: &mut [[f32; 6]],
    levels: &[u32],
    work: &mut usize,
) -> Option<usize> {
    if *work < good.len() / 3
        || levels.len() >= good.len()
        || !valid(bind, good, SOURCE_LIMIT)
        || !valid(rows, levels, TARGET_LIMIT)
    {
        return None;
    }
    let base: Vec<_> = rows
        .iter()
        .map(|r| {
            (Vec3::from_slice(&r[3..]) * 32767.)
                .round()
                .normalize_or_zero()
        })
        .collect();
    if base.contains(&Vec3::ZERO) {
        return None;
    }
    // Charge construction before allocating, including for abandoned fits.
    *work -= good.len() / 3;
    // Destroy the hierarchy before allocating solver scratch.
    let samples = samples(&Index::new(bind, good), rows, levels, &base, work)?;
    let mut mass = vec![0.; rows.len()];
    let mut sum = 0.;
    for s in &samples {
        for (target, bary) in s.normals.iter().zip(QUADRATURE) {
            if *target == Vec3::ZERO {
                continue;
            }
            sum += s.weight;
            for (i, w) in s.ids.into_iter().zip(bary) {
                mass[i] += w * s.weight;
            }
        }
    }
    let eps = 1e-6 * (sum / (7 * (levels.len() / 3)) as f32 + 1e-8);
    let mut adjust = vec![Vec3::ZERO; rows.len()];
    let mut delta = adjust.clone();
    let mut current = base.clone();
    // Jacobi updates read the previous iteration's directions for all
    // faces. A small prior and a per-vertex cap limit changes at seams.
    for _ in 0..STEPS {
        delta.fill(Vec3::ZERO);
        for s in &samples {
            let corners = s.ids.map(|i| current[i]);
            for (target, bary) in s.normals.iter().zip(QUADRATURE) {
                if *target == Vec3::ZERO {
                    continue;
                }
                let residual = (*target - blend(corners, bary).normalize_or_zero()) * s.weight;
                for (i, w) in s.ids.into_iter().zip(bary) {
                    delta[i] += w * residual;
                }
            }
        }
        for i in 0..rows.len() {
            let correction =
                (delta[i] - adjust[i] * (PRIOR * mass[i])) / (eps + (1. + PRIOR) * mass[i]);
            adjust[i] = (adjust[i] + correction).clamp_length_max(MAX_DELTA);
            current[i] = (base[i] + adjust[i]).try_normalize()?;
        }
    }
    // A vertex belongs to all incident faces. Preserve its prior direction
    // if the quantized correction crosses any of their tangent planes.
    for tri in levels.chunks_exact(3) {
        let corners = ids(tri);
        let [a, b, c] = corners.map(|i| (Vec3::from_slice(&rows[i]) * 16383.).round().as_dvec3());
        let face = (b - a).cross(c - a);
        for i in corners {
            let after = (current[i] * 32767.).round().as_dvec3().dot(face);
            if after < 0. {
                let prior = (Vec3::from_slice(&rows[i][3..]) * 32767.)
                    .round()
                    .as_dvec3()
                    .dot(face);
                if after < prior {
                    mass[i] = 0.;
                }
            }
        }
    }
    let mut count = 0;
    for (i, row) in rows.iter_mut().enumerate() {
        if mass[i] > 0.
            && adjust[i].length_squared() > 1e-14
            && (current[i] * 32767.).round() != (Vec3::from_slice(&row[3..]) * 32767.).round()
        {
            row[3..].copy_from_slice(&current[i].to_array());
            count += 1;
        }
    }
    (count > 0).then_some(count)
}

#[cfg(test)]
mod tests {
    use super::*;

    const TWO: [u32; 6] = [0, 1, 2, 3, 4, 5];
    const ONE: [u32; 3] = [0, 1, 2];

    fn patch(normal: Vec3, z: f32) -> [[f32; 6]; 3] {
        let [nx, ny, nz] = normal.normalize().to_array();
        [
            [0., 0., z, nx, ny, nz],
            [1., 0., z, nx, ny, nz],
            [0., 1., z, nx, ny, nz],
        ]
    }

    #[test]
    fn projects_an_interior_point_and_clamps_to_the_edge() {
        let tri = [Vec3::ZERO, 2. * Vec3::X, Vec3::Y];
        let (d, b) = closest(tri, Vec3::new(0.5, 0.25, 1.), Vec3::Z).unwrap();
        assert_eq!(d, 1.);
        assert_eq!(b, [0.5, 0.25, 0.25]);
        let (d, b) = closest(tri, Vec3::new(-1., 0.75, 0.), Vec3::Z).unwrap();
        assert_eq!(d, 1.);
        assert_eq!(b, [0.25, 0., 0.75]);
        assert!(closest(tri, Vec3::ZERO, -Vec3::Z).is_none());
        assert!(closest([Vec3::ZERO; 3], Vec3::ZERO, Vec3::Z).is_none());
    }

    #[test]
    fn nearer_incompatible_normals_do_not_mask_a_valid_match() {
        let bind = [patch(-Vec3::Z, 0.), patch(Vec3::new(0.08, 0., 1.), 0.01)].concat();
        let original = patch(Vec3::Z, 0.);
        let mut rows = original;
        // Repeat overlapping faces to exercise BVH branch traversal.
        assert_eq!(fit(&bind, &TWO.repeat(11), &mut rows, &ONE), Some(3));
        for (row, before) in rows.iter().zip(original) {
            assert_eq!(row[..3], before[..3]);
            let n = Vec3::from_slice(&row[3..]);
            assert!((n.length() - 1.).abs() < 1e-6);
            assert!((0.07..0.081).contains(&n.x));
        }
    }

    #[test]
    fn coincident_seams_choose_the_aligned_normal_in_either_order() {
        let a = patch(Vec3::new(0.10, 0., 1.), 0.);
        let b = patch(Vec3::new(-0.06, 0., 1.), 0.);
        let mut left = patch(Vec3::Z, 0.);
        let mut right = left;
        assert_eq!(fit(&[a, b].concat(), &TWO, &mut left, &ONE), Some(3));
        assert_eq!(fit(&[b, a].concat(), &TWO, &mut right, &ONE), Some(3));
        assert_eq!(left, right);
        assert!(left.iter().all(|row| row[3] < 0.));
    }

    #[test]
    fn symmetric_seams_do_not_choose_a_direction_by_input_order() {
        let a = patch(Vec3::new(0.10, 0., 1.), 0.);
        let b = patch(Vec3::new(-0.10, 0., 1.), 0.);
        for bind in [[a, b], [b, a]] {
            let mut rows = patch(Vec3::Z, 0.);
            let original = rows;
            assert_eq!(fit(&bind.concat(), &TWO, &mut rows, &ONE), None);
            assert_eq!(rows, original);
        }
    }

    #[test]
    fn grazing_normals_cannot_flip_behind_the_reduced_face() {
        let mut rows = patch(Vec3::new(1., 0., 0.03), 0.);
        let original = rows;
        let bind = patch(Vec3::new(1., 0., -0.05), 0.);
        assert_eq!(fit(&bind, &ONE.repeat(2), &mut rows, &ONE), None);
        assert_eq!(rows, original);
    }

    #[test]
    fn opposite_sides_of_a_seam_remain_independent() {
        let bind = [
            patch(Vec3::new(0.19, 0., 1.), 0.),
            patch(Vec3::new(-0.19, 0., -1.), 0.),
        ]
        .concat();
        let mut rows = [patch(Vec3::Z, 0.), patch(-Vec3::Z, 0.)].concat();
        let faces = [0, 1, 2, 3, 5, 4];
        assert_eq!(fit(&bind, &faces.repeat(2), &mut rows, &faces), Some(6));
        for (a, b) in rows[..3].iter().zip(&rows[3..]) {
            assert!((0.1..0.121).contains(&a[3]));
            assert!((0.1..0.121).contains(&-b[3]));
            assert!(a[5] > 0.99 && b[5] < -0.99);
        }
    }

    #[test]
    fn failed_or_irrelevant_queries_never_change_a_partial_result() {
        let original = patch(Vec3::Z, 0.);
        let mut rows = original;
        let bind = patch(Vec3::new(0., 0.08, 1.), 0.);
        let good = ONE.repeat(2);
        // Two triangles and one leaf per query, six successes then exhaustion.
        let mut remaining = 22;
        assert_eq!(
            fit_bounded(&bind, &good, &mut rows, &ONE, &mut remaining),
            None
        );
        assert!(remaining < 2);
        assert_eq!(
            fit_bounded(&bind, &good, &mut rows, &ONE, &mut remaining),
            None
        );
        assert_eq!(rows, original);
        for source in [
            patch(-Vec3::Z, 0.),
            patch(Vec3::Z, 0.),
            patch(Vec3::new(0., 0.08, 1.), 0.04),
        ] {
            assert_eq!(fit(&source, &good, &mut rows, &ONE), None);
            assert_eq!(rows, original);
        }
        let mut invalid = bind;
        invalid[0][0] = f32::NAN;
        assert_eq!(fit(&invalid, &good, &mut rows, &ONE), None);
        assert_eq!(fit(&bind, &good, &mut rows, &[0, 1, 3]), None);
        assert_eq!(fit(&bind, &[0, 1, 2, 0], &mut rows, &ONE), None);
        assert_eq!(
            fit(&bind, &ONE.repeat(SOURCE_LIMIT + 1), &mut rows, &ONE),
            None
        );
        assert_eq!(rows, original);
    }
}
