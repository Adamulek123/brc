//! Median-split bounding volume hierarchy for shadow segments.
//! Ray direction is the whole segment from a point on a face to a light sample.
use super::{Mesh, Point, cross, dot, sub};
use anyhow::{Result, ensure};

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
    pub(super) fn new(meshes: &[Mesh]) -> Result<Self> {
        let mut faces = Vec::new();
        for m in meshes {
            for &[a, b, c, _] in &m.triangles {
                ensure!(
                    a.max(b).max(c) < m.vertices.len(),
                    "invalid shadow triangle"
                );
                faces.push([a, b, c].map(|i| m.vertices[i]));
            }
        }
        ensure!(!faces.is_empty(), "no lit surfaces");
        Ok(Self::build(&mut faces))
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
    pub(super) fn blocked(&self, from: Point, d: Point) -> bool {
        self.intersect(from, d, d.map(|x| 1. / x))
    }
    fn intersect(&self, from: Point, d: Point, inv: Point) -> bool {
        let (mut near, mut far) = (0.00001f32, 0.99999f32);
        for j in 0..3 {
            if d[j] == 0. {
                if from[j] < self.min[j] || from[j] > self.max[j] {
                    return false;
                }
                continue;
            }
            let a = (self.min[j] - from[j]) * inv[j];
            let b = (self.max[j] - from[j]) * inv[j];
            near = near.max(a.min(b));
            far = far.min(a.max(b));
            if far < near {
                return false;
            }
        }
        match &self.node {
            Node::Fork(nodes) => nodes.iter().any(|tree| tree.intersect(from, d, inv)),
            Node::Leaf(tris) => tris.iter().any(|&[a, b, c]| {
                let (e1, e2) = (sub(b, a), sub(c, a));
                let p = cross(d, e2);
                let det = dot(e1, p);
                if det.abs() < 1e-8 {
                    return false;
                }
                let t = sub(from, a);
                let u = dot(t, p) / det;
                if !(0.0..=1.0).contains(&u) {
                    return false;
                }
                let q = cross(t, e1);
                let v = dot(d, q) / det;
                v >= 0. && u + v <= 1. && (0.00001..0.99999).contains(&(dot(e2, q) / det))
            }),
        }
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
