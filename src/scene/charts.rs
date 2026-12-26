//! Repair texture coordinates where permissive edge collapses join unrelated UV charts.
//! Only applies to static, single-level textured fits. The original source surface
//! supplies all UVs. Geometry, normals and triangle count stay fixed.
use glam::{Vec2, Vec3};
use std::collections::HashMap;

fn root(parent: &mut [u32], mut i: u32) -> u32 {
    while parent[i as usize] != i {
        let next = parent[i as usize];
        parent[i as usize] = parent[next as usize];
        i = next;
    }
    i
}

// Nearest point on the source triangle, expressed as weights of B and C.
// No extrapolation across UV island borders, even on narrow source slivers.
fn closest([a, b, c]: [Vec3; 3], p: Vec3) -> (f32, Vec2) {
    let ab = b - a;
    let ac = c - a;
    let q = p - a;
    let n = ab.cross(ac);
    let len2 = n.length_squared();
    let w = Vec2::new(q.cross(ac).dot(n), ab.cross(q).dot(n));
    if len2 > 0. && w.min_element() >= 0. && w.x + w.y <= len2 {
        let w = w / len2;
        return ((q - ab * w.x - ac * w.y).length_squared(), w);
    }
    let mut best = (f32::INFINITY, Vec2::ZERO);
    for (x, y, u, v) in [
        (a, b, Vec2::ZERO, Vec2::X),
        (b, c, Vec2::X, Vec2::Y),
        (c, a, Vec2::Y, Vec2::ZERO),
    ] {
        let e = y - x;
        let t = ((p - x).dot(e) / e.length_squared().max(f32::MIN_POSITIVE)).clamp(0., 1.);
        let d = (p - (x + e * t)).length_squared();
        if d < best.0 {
            best = (d, u.lerp(v, t));
        }
    }
    best
}

struct Chart<'a> {
    pos: &'a [[f32; 6]],
    tex: &'a [[f32; 2]],
    faces: &'a [u32],
    head: Vec<u32>,
    next: Vec<u32>,
}
impl Chart<'_> {
    fn project(&self, chart: u32, point: Vec3) -> (f32, [f32; 2]) {
        let mut f = self.head[chart as usize];
        let mut best = (f32::INFINITY, [0.; 2]);
        while f != u32::MAX {
            let i = &self.faces[f as usize * 3..];
            let ids = [i[0], i[1], i[2]].map(|j| j as usize);
            let (d, w) = closest(ids.map(|i| Vec3::from_slice(&self.pos[i])), point);
            if d < best.0 {
                let [a, b, c] = ids.map(|i| Vec2::from_array(self.tex[i]));
                best = (
                    d,
                    (a + (b - a) * w.x + (c - a) * w.y)
                        .clamp(Vec2::ZERO, Vec2::ONE)
                        .to_array(),
                );
            }
            f = self.next[f as usize];
        }
        best
    }
}

pub(super) fn repair(
    rows: &mut Vec<[f32; 6]>,
    indices: &mut [u32],
    uv: &mut Vec<[f32; 2]>,
    ids: &[usize],
    bind: &[[f32; 6]],
    source: &[u32],
    tex: &[[f32; 2]],
) -> usize {
    if bind.len() > 128_000
        || source.len() > 3 * 128_000
        || tex.iter().flatten().any(|u| !(0.0..=1.0).contains(u))
    {
        return 0;
    }
    let pos = |i: usize| Vec3::from_slice(&bind[i]);
    let coord = |i: usize| Vec2::from_array(tex[i]);
    let mut parent: Vec<u32> = (0..bind.len() as u32).collect();
    let mut scale = vec![0f32; bind.len()];
    let mut size = vec![0u32; bind.len()];
    for tri in source.chunks_exact(3) {
        for k in 0..3 {
            let i = tri[k] as usize;
            let j = tri[(k + 1) % 3] as usize;
            let a = root(&mut parent, i as u32);
            let b = root(&mut parent, j as u32);
            parent[b as usize] = a;
            let delta = coord(i) - coord(j);
            let s = delta.length_squared() / (pos(i) - pos(j)).length_squared().max(1e-14);
            scale[i] = scale[i].max(s);
            scale[j] = scale[j].max(s);
        }
    }
    for i in 0..parent.len() {
        parent[i] = root(&mut parent, i as u32);
    }
    let mut chart = Chart {
        pos: bind,
        tex,
        faces: source,
        head: vec![u32::MAX; bind.len()],
        next: Vec::with_capacity(source.len() / 3),
    };
    for (f, t) in source.chunks_exact(3).enumerate() {
        let c = parent[t[0] as usize] as usize;
        size[c] += 1;
        chart.next.push(chart.head[c]);
        chart.head[c] = f as u32;
    }
    let mut split = HashMap::<(u32, u32), u32>::new();
    let mut count = 0;
    let mut queries = 4_000_000usize;
    for face in indices.chunks_exact_mut(3) {
        let vertices = [face[0], face[1], face[2]].map(|i| ids[i as usize]);
        let charts = vertices.map(|i| parent[i]);
        // Require a disconnected chart AND a large jump relative to both
        // source neighborhoods. Tiled, constant and clean edges are left alone.
        if !(0..3).any(|k| {
            let other = (k + 1) % 3;
            let i = vertices[k];
            let j = vertices[other];
            let density = scale[i].max(scale[j]);
            charts[k] != charts[other]
                && density > 0.
                && (coord(i) - coord(j)).length_squared()
                    > 9. * density * (pos(i) - pos(j)).length_squared().max(1e-12)
        }) {
            continue;
        }
        let cost = charts
            .iter()
            .map(|&c| size[c as usize] as usize * 2)
            .sum::<usize>();
        if cost > queries {
            continue;
        }
        queries -= cost;
        let mut best = (f32::INFINITY, 0, [[0.; 2]; 3]);
        for (k, &c) in charts.iter().enumerate() {
            if charts[..k].contains(&c) {
                continue;
            }
            let mut projected = vertices.map(|i| tex[i]);
            let mut error = 0.;
            for j in 0..3 {
                if charts[j] != c {
                    let (d, t) = chart.project(c, pos(vertices[j]));
                    projected[j] = t;
                    error += d;
                }
            }
            if error < best.0 {
                best = (error, c, projected);
            }
        }
        // Positive density requires at least one incident source face.
        debug_assert!(best.0.is_finite());
        let mut changed = false;
        for k in 0..3 {
            if charts[k] != best.1 && best.2[k] != uv[face[k] as usize] {
                changed = true;
                let old = face[k];
                face[k] = *split.entry((old, best.1)).or_insert_with(|| {
                    let id = rows.len() as u32;
                    rows.push(rows[old as usize]);
                    uv.push(best.2[k]);
                    id
                });
            }
        }
        count += usize::from(changed);
    }
    count
}

#[test]
fn disconnected_uv_jump_is_split_without_changing_geometry() {
    let v = |x, y| [x, y, 0., 0., 0., 1.];
    let bind = [
        v(0., 0.),
        v(1., 0.),
        v(0., 1.),
        v(0., 1.),
        v(1., 1.),
        v(0., 2.),
    ];
    let tex = [
        [0., 0.],
        [0.1, 0.],
        [0., 0.1],
        [0.8, 0.8],
        [0.9, 0.8],
        [0.8, 0.9],
    ];
    let mut rows = bind.to_vec();
    let mut uv = tex.to_vec();
    let mut idx = [0, 1, 3, 3, 4, 5];
    let ids = [0, 1, 2, 3, 4, 5];
    let source = [0, 1, 2, 3, 4, 5];
    assert_eq!(
        repair(&mut rows, &mut idx, &mut uv, &ids, &bind, &source, &tex),
        1
    );
    assert_eq!(idx, [0, 1, 6, 3, 4, 5]);
    assert_eq!(uv[6], tex[2]);
    assert_eq!(rows[6], bind[3]);
    assert_eq!(&uv[..6], &tex);
    // Connected triangles and out-of-tile UVs must remain untouched.
    let mut same = source;
    assert_eq!(
        repair(&mut rows, &mut same, &mut uv, &ids, &bind, &source, &tex),
        0
    );
    assert_eq!(same, source);
    let mut tiled = tex;
    tiled[3][0] += 1.;
    let mut cross = [0, 1, 3];
    assert_eq!(
        repair(&mut rows, &mut cross, &mut uv, &ids, &bind, &source, &tiled),
        0
    );
    assert_eq!(cross, [0, 1, 3]);
}
