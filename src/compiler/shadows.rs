//! Median-split bounding volume hierarchy for shadow segments.
//! Ray direction is the whole segment from a point on a face to a light sample.
use super::{Mesh, Point, cross, dot, sub};

type Triangle = [Point; 3];
pub(super) struct Tree {
    min: Point,
    max: Point,
    node: Node,
}
enum Node {
    Leaf(Vec<Triangle>),
    Fork(Box<[Tree; 2]>),
}
impl Tree {
    // compile validates all face indices and rejects empty packets before shading.
    pub(super) fn new(meshes: &[Mesh]) -> Self {
        let mut faces = Vec::new();
        for m in meshes {
            for &[a, b, c, _] in &m.triangles {
                faces.push([a, b, c].map(|i| m.vertices[i]));
            }
        }
        Self::build(&mut faces)
    }
    fn build(faces: &mut [Triangle]) -> Self {
        let mut min = [f32::INFINITY; 3];
        let mut max = [f32::NEG_INFINITY; 3];
        for p in faces.iter().flatten() {
            for j in 0..3 {
                min[j] = min[j].min(p[j]);
                max[j] = max[j].max(p[j]);
            }
        }
        let node = if faces.len() <= 6 {
            Node::Leaf(faces.to_vec())
        } else {
            let range = sub(max, min);
            let axis = (0..3)
                .max_by(|&a, &b| range[a].total_cmp(&range[b]))
                .unwrap();
            let mid = faces.len() / 2;
            let position = |t: &Triangle| t[0][axis] + t[1][axis] + t[2][axis];
            faces.select_nth_unstable_by(mid, |a, b| position(a).total_cmp(&position(b)));
            let (left, right) = faces.split_at_mut(mid);
            Node::Fork(Box::new([Self::build(left), Self::build(right)]))
        };
        Tree { min, max, node }
    }
    // Bound a whole light's segments at once. At any distance t, the bundle
    // fits in from + t * [lo, hi]. A box must overlap on all three axes for
    // some common t before any of its triangles can occlude a sample.
    pub(super) fn candidates(&self, from: Point, lo: Point, hi: Point, result: &mut Vec<Occluder>) {
        let (mut near, mut far) = (0f32, 1f32);
        for j in 0..3 {
            let a = self.min[j] - from[j] - 1e-5;
            let b = self.max[j] - from[j] + 1e-5;
            if a > 0. {
                if hi[j] <= 0. {
                    return;
                }
                near = near.max(a / hi[j]);
            } else if hi[j] < 0. {
                far = far.min(a / hi[j]);
            }
            if b < 0. {
                if lo[j] >= 0. {
                    return;
                }
                near = near.max(b / lo[j]);
            } else if lo[j] > 0. {
                far = far.min(b / lo[j]);
            }
            if far < near {
                return;
            }
        }
        match &self.node {
            Node::Fork(nodes) => {
                for child in nodes.iter() {
                    child.candidates(from, lo, hi, result);
                }
            }
            Node::Leaf(tris) => {
                for &[a, b, c] in tris {
                    let rays = [a, b, c].map(|v| sub(v, from));
                    // A ray hitting a triangle must lie on the same side of all
                    // three oriented edge planes. Keep ambiguous silhouettes.
                    let (mut pos, mut neg) = (false, false);
                    for i in 0..3 {
                        let n = cross(rays[i], rays[(i + 1) % 3]);
                        let mut min = 0.;
                        let mut max = 0.;
                        for j in 0..3 {
                            let l = n[j] * lo[j];
                            let h = n[j] * hi[j];
                            min += l.min(h);
                            max += l.max(h);
                        }
                        let eps = 1e-5 * (1. + min.abs() + max.abs());
                        pos |= min > eps;
                        neg |= max < -eps;
                    }
                    if !(pos && neg) {
                        let e1 = sub(b, a);
                        let e2 = sub(c, a);
                        let t = sub(from, a);
                        let q = cross(t, e1);
                        result.push(Occluder {
                            e1,
                            e2,
                            t,
                            q,
                            distance: dot(e2, q),
                        });
                    }
                }
            }
        }
    }
}

pub(super) struct Occluder {
    e1: Point,
    e2: Point,
    t: Point,
    q: Point,
    distance: f32,
}
impl Occluder {
    #[inline]
    pub(super) fn blocks(&self, d: Point) -> bool {
        let p = cross(d, self.e2);
        let det = dot(self.e1, p);
        if det.abs() < 1e-8 {
            return false;
        }
        let u = dot(self.t, p) / det;
        if !(0.0..=1.0).contains(&u) {
            return false;
        }
        let v = dot(d, self.q) / det;
        v >= 0. && u + v <= 1. && (0.00001..0.99999).contains(&(self.distance / det))
    }
}

// Each lane represents a ray to a different point on the same emitter.
// The same ordered dot products and segment tests run on the portable path.
#[cfg(target_arch = "x86_64")]
#[target_feature(enable = "avx2")]
pub(super) fn visibility(
    orig: Point,
    samples: &[Point; super::COUNT],
    candidates: &[Occluder],
) -> u128 {
    use std::arch::x86_64::*;
    let splat = |v| _mm256_set1_ps(v);
    let dot = |[x, y, z]: [__m256; 3], p: Point| {
        _mm256_add_ps(
            _mm256_add_ps(_mm256_mul_ps(x, splat(p[0])), _mm256_mul_ps(y, splat(p[1]))),
            _mm256_mul_ps(z, splat(p[2])),
        )
    };
    let mut visible = 0u128;
    for (batch, group) in samples.chunks_exact(8).enumerate() {
        let component = |i: usize| {
            _mm256_sub_ps(
                _mm256_setr_ps(
                    group[0][i],
                    group[1][i],
                    group[2][i],
                    group[3][i],
                    group[4][i],
                    group[5][i],
                    group[6][i],
                    group[7][i],
                ),
                splat(orig[i]),
            )
        };
        let d = [component(0), component(1), component(2)];
        let mut keep = 255;
        for o in candidates {
            let cross = |i: usize, j: usize| {
                _mm256_sub_ps(
                    _mm256_mul_ps(d[i], splat(o.e2[j])),
                    _mm256_mul_ps(d[j], splat(o.e2[i])),
                )
            };
            let p = [cross(1, 2), cross(2, 0), cross(0, 1)];
            let det = dot(p, o.e1);
            let abs = _mm256_andnot_ps(splat(-0.0), det);
            let u = _mm256_div_ps(dot(p, o.t), det);
            let mut inside = _mm256_cmp_ps::<_CMP_GE_OQ>(abs, splat(1e-8));
            inside = _mm256_and_ps(inside, _mm256_cmp_ps::<_CMP_GE_OQ>(u, splat(0.)));
            inside = _mm256_and_ps(inside, _mm256_cmp_ps::<_CMP_LE_OQ>(u, splat(1.)));
            if _mm256_movemask_ps(inside) & keep == 0 {
                continue;
            }
            let v = _mm256_div_ps(dot(d, o.q), det);
            let t = _mm256_div_ps(splat(o.distance), det);
            inside = _mm256_and_ps(inside, _mm256_cmp_ps::<_CMP_GE_OQ>(v, splat(0.)));
            inside = _mm256_and_ps(
                inside,
                _mm256_cmp_ps::<_CMP_LE_OQ>(_mm256_add_ps(u, v), splat(1.)),
            );
            inside = _mm256_and_ps(inside, _mm256_cmp_ps::<_CMP_GE_OQ>(t, splat(0.00001)));
            inside = _mm256_and_ps(inside, _mm256_cmp_ps::<_CMP_LT_OQ>(t, splat(0.99999)));
            keep &= !_mm256_movemask_ps(inside);
            if keep == 0 {
                break;
            }
        }
        visible |= (keep as u128) << (batch * 8);
    }
    visible
}
#[cfg(test)]
impl Tree {
    fn blocked(&self, from: Point, d: Point) -> bool {
        let mut candidates = Vec::new();
        self.candidates(from, d, d, &mut candidates);
        candidates.iter().any(|o| o.blocks(d))
    }
}
#[test]
fn segment_rejects_self_and_geometry_behind_light() {
    let tree = Tree::build(&mut [[[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]]]);
    assert!(tree.blocked([0.3, 0.3, 1.], [0., 0., -2.]));
    assert!(!tree.blocked([0.3, 0.3, 0.], [0., 0., 1.]));
    assert!(!tree.blocked([0.3, 0.3, 1.], [0., 0., -0.1]));
    assert!(!tree.blocked([0.8, 0.8, 1.], [0., 0., -2.]));
}

#[test]
fn disk_bundle_matches_exhaustive_segment_tests() {
    let mut state = 1234u32;
    let mut random = || {
        state = state.wrapping_mul(1664525).wrapping_add(1013904223);
        (state as f32 / u32::MAX as f32) * 2. - 1.
    };
    let mut triangles: Vec<Triangle> = (0..120)
        .map(|_| {
            let p = [random(), random(), random()];
            [
                p,
                [p[0] + 0.18, p[1], p[2] + 0.05],
                [p[0], p[1] + 0.21, p[2] - 0.03],
            ]
        })
        .collect();
    let tree = Tree::build(&mut triangles);
    let mut partial_shadow = false;
    for _ in 0..24 {
        let from = [random(), random(), random()];
        let target = [random(), random(), random()];
        let samples: [Point; super::COUNT] =
            std::array::from_fn(|_| std::array::from_fn(|i| target[i] + random() * 0.32));
        let dirs = samples.map(|p| sub(p, from));
        let lo = std::array::from_fn(|i| dirs.iter().map(|p| p[i]).fold(f32::INFINITY, f32::min));
        let hi =
            std::array::from_fn(|i| dirs.iter().map(|p| p[i]).fold(f32::NEG_INFINITY, f32::max));
        let mut candidates = vec![];
        tree.candidates(from, lo, hi, &mut candidates);
        let mut expected = 0u128;
        for (i, d) in dirs.into_iter().enumerate() {
            let blocked = triangles.iter().any(|&[a, b, c]| {
                let e1 = sub(b, a);
                let e2 = sub(c, a);
                let t = sub(from, a);
                let q = cross(t, e1);
                Occluder {
                    e1,
                    e2,
                    t,
                    q,
                    distance: dot(e2, q),
                }
                .blocks(d)
            });
            assert_eq!(blocked, candidates.iter().any(|o| o.blocks(d)));
            if !blocked {
                expected |= 1u128 << i;
            }
        }
        #[cfg(target_arch = "x86_64")]
        if std::is_x86_feature_detected!("avx2") {
            // SAFETY: checked the CPU feature immediately above.
            assert_eq!(expected, unsafe { visibility(from, &samples, &candidates) });
        }
        partial_shadow |= (1..super::COUNT).contains(&(expected.count_ones() as usize));
    }
    assert!(
        partial_shadow,
        "exercise both blocked and visible rays on one disk"
    );
}
