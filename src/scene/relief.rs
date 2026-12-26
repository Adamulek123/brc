//! A disconnected, repeatedly textured embossing can cover a large fraction
//! of the surface, even when its charts occupy little of the material's UV
//! range. Keep its split vertices and reuse a single period of the source.
//!
//! The caller must pass the original (un-normalized) repeat UVs and one
//! material's sole mesh. Only use when all maps repeat in that UV space
//! (no non-periodic texture transform, vertex tint, or mixed UV sets).
//! Both packed() and source() use the same normalized domains as panels.
//! Apply the ordinary min + span * uv transform AFTER calling source().
use super::{Reduction, loses_extent, optimize};
use glam::{Vec2, Vec3};
use std::collections::{BTreeMap, HashMap};

// Three quarters of the inside width for the compact repeated charts.
// In a 160px or wider material rectangle this leaves >=4 gutter texels.
const START: f32 = 0.25;
const END: f32 = START - 1. / 32.;
const MIN_COMPONENT_FACES: usize = 64;
const MAX_COMPONENT_SHARE_DENOMINATOR: usize = 3;

#[derive(Clone, Debug)]
pub(super) struct Plan {
    coordinates: Vec<[f32; 2]>,
    // Normalized, unfolded input coordinates of the chosen texture period.
    offset: Vec2,
    span: Vec2,
    triangles: usize,
}

use super::root;
fn union(parent: &mut [usize], a: usize, b: usize) {
    let a = root(parent, a);
    let b = root(parent, b);
    parent[a.max(b)] = a.min(b);
}

// UV seams and split normals must not break apart a physical component.
// Use exact positions for connectivity only. Never weld actual vertices.
fn islands(idx: &[u32], verts: &[[f32; 6]]) -> BTreeMap<usize, Vec<usize>> {
    let mut parent: Vec<_> = (0..verts.len()).collect();
    let mut seen = HashMap::new();
    for &corner in idx {
        let i = corner as usize;
        let [x, y, z, ..] = verts[i];
        let key = super::position_key([x, y, z]);
        let first = *seen.entry(key).or_insert(i);
        union(&mut parent, first, i);
    }
    for t in idx.chunks_exact(3) {
        union(&mut parent, t[0] as usize, t[1] as usize);
        union(&mut parent, t[0] as usize, t[2] as usize);
    }
    let mut groups = BTreeMap::<usize, Vec<usize>>::new();
    for (i, t) in idx.chunks_exact(3).enumerate() {
        groups
            .entry(root(&mut parent, t[0] as usize))
            .or_default()
            .push(i);
    }
    groups
}

// Never interpolate through a wrap boundary. Only fold whole triangles,
// preserving orientation and tangent space. Require actual repeated
// coordinates in distinct periods, not merely two nearby UV clusters.
fn folded_bounds(ids: &[usize], idx: &[u32], uv: &[[f32; 2]]) -> Option<(Vec2, Vec2)> {
    let mut lo = Vec2::ONE;
    let mut hi = Vec2::ZERO;
    let mut periods = Vec::with_capacity(ids.len() * 3);
    for &i in ids {
        let corners = &idx[3 * i..3 * i + 3];
        let tile = Vec2::from_array(uv[corners[0] as usize]).floor();
        for &id in corners {
            let t = Vec2::from_array(uv[id as usize]);
            if t.floor() != tile {
                return None;
            }
            let point = t - tile;
            lo = lo.min(point);
            hi = hi.max(point);
            let key = (point * 1e5).round().as_ivec2().to_array();
            periods.push((key, tile.as_ivec2().to_array()));
        }
    }
    // Measure support outside each point's most frequent period. Using the
    // first period instead would let a single outlier match an entire chart.
    periods.sort_unstable();
    let mut matches = 0;
    for point in periods.chunk_by(|a, b| a.0 == b.0) {
        let largest = point.chunk_by(|a, b| a.1 == b.1).map(|p| p.len()).max()?;
        matches += point.len() - largest;
    }
    let extent = hi - lo;
    if matches * 8 < ids.len() * 3
        || extent.min_element() < 0.05
        || extent.max_element() > 0.5
        || extent.max_element() > 2. * extent.min_element()
    {
        return None;
    }
    Some((lo, hi))
}

pub(super) fn plan(idx: &[u32], verts: &[[f32; 6]], uv: &[[f32; 2]]) -> Option<Plan> {
    if !idx.len().is_multiple_of(3)
        || idx.len() > 3 * 32768
        || idx.len() < 3 * MIN_COMPONENT_FACES * MAX_COMPONENT_SHARE_DENOMINATOR
        || verts.len() > 32768
        || uv.len() != verts.len()
        || idx.iter().any(|&i| i as usize >= verts.len())
        || !verts.iter().flatten().all(|v| v.is_finite())
        || !uv.iter().flatten().all(|v| v.abs() <= 64.)
    {
        return None;
    }
    let mut min = Vec2::splat(f32::INFINITY);
    let mut max = -min;
    for &id in idx {
        let t = Vec2::from_array(uv[id as usize]);
        min = min.min(t);
        max = max.max(t);
    }
    let range = max - min;
    if range.min_element() < 0.1 || range.max_element() <= 1. {
        return None;
    }
    let groups = islands(idx, verts);
    if groups.len() < 2 {
        return None;
    }
    let point = |id: u32| Vec3::from_slice(&verts[id as usize]).as_dvec3();
    let area = |i: usize| {
        let a = point(idx[3 * i]);
        (point(idx[3 * i + 1]) - a)
            .cross(point(idx[3 * i + 2]) - a)
            .length()
    };
    let count = idx.len() / 3;
    let total: f64 = (0..count).map(area).sum();
    if total <= 0. {
        return None;
    }
    // Large relief components are at risk when proportional face
    // budgets give it much less than its share of surface area.
    let mut best = None;
    let mut largest = 0.;
    for faces in groups.values() {
        if faces.len() < MIN_COMPONENT_FACES
            || faces.len() * MAX_COMPONENT_SHARE_DENOMINATOR > count
        {
            continue;
        }
        let size: f64 = faces.iter().copied().map(area).sum();
        if size <= largest
            || size < 0.2 * total
            || size * (count as f64) < 1.5 * total * faces.len() as f64
        {
            continue;
        }
        let Some((lo, hi)) = folded_bounds(faces, idx, uv) else {
            continue;
        };
        // Pick a representative period fully inside the source bounds.
        let shift = (min - lo - Vec2::splat(1e-5)).ceil();
        if (hi + shift - max).max_element() > 1e-5 {
            continue;
        }
        largest = size;
        best = Some((faces, lo, hi, shift));
    }
    let (faces, lo, hi, shift) = best?;
    let mut coordinates: Vec<_> = uv
        .iter()
        .map(|&v| {
            let p = ((Vec2::from_array(v) - min) / range).clamp(Vec2::ZERO, Vec2::ONE);
            [p.x * END, p.y]
        })
        .collect();
    for &i in faces {
        for &id in &idx[3 * i..3 * i + 3] {
            let t = Vec2::from_array(uv[id as usize]);
            let p = ((t - t.floor() - lo) / (hi - lo)).clamp(Vec2::ZERO, Vec2::ONE);
            coordinates[id as usize] = [START + p.x * (1. - START), p.y];
        }
    }
    Some(Plan {
        coordinates,
        offset: (lo + shift - min) / range,
        span: (hi - lo) / range,
        triangles: faces.len(),
    })
}

// Source faces smaller than the position quantization grid can collapse
// even when their unquantized area is positive. Do not spend a triangle
// on a zero-area face in the delivered packet. Integer-valued f64 keeps
// the cross product exact over the packed i16 domain.
fn survives_pack(verts: &[[f32; 6]], tri: &[u32]) -> bool {
    let point = |i: u32| {
        let [x, y, z, ..] = verts[i as usize];
        glam::DVec3::from_array([x, y, z].map(|c| f64::from((c * 16383.).round() as i16)))
    };
    let a = point(tri[0]);
    (point(tri[1]) - a)
        .cross(point(tri[2]) - a)
        .length_squared()
        > 0.
}

impl Plan {
    pub(super) fn packed(&self, id: usize) -> [f32; 2] {
        self.coordinates[id]
    }

    pub(super) fn source(&self, uv: [f32; 2]) -> [f32; 2] {
        let [u, v] = uv;
        if u < (START + END) * 0.5 {
            [(u / END).clamp(0., 1.), v]
        } else {
            let p = Vec2::new(((u - START) / (1. - START)).clamp(0., 1.), v);
            (self.offset + self.span * p)
                .clamp(Vec2::ZERO, Vec2::ONE)
                .to_array()
        }
    }

    pub(super) fn protected(&self, id: usize) -> bool {
        self.packed(id)[0] >= START
    }

    // Geometry passes normalized bind vertices here, after the stage
    // transform. UVs are the original normalized material coordinates,
    // before applying packed(). The caller should preserve authored
    // normals on protected ids and avoid reprojecting their UVs.
    pub(super) fn refine(
        &self,
        idx: &[u32],
        verts: &[[f32; 6]],
        uv: &[[f32; 2]],
        current: &[u32],
        spare: usize,
    ) -> Option<Vec<u32>> {
        if spare == 0 {
            return None;
        }
        let mut retained = Vec::new();
        for tri in current.chunks_exact(3) {
            let isolated = self.protected(tri[0] as usize);
            if tri[1..]
                .iter()
                .any(|&i| self.protected(i as usize) != isolated)
            {
                return None;
            }
            if !isolated {
                retained.extend_from_slice(tri);
            }
        }
        let count = (current.len() - retained.len()) / 3;
        if count == 0 {
            return None;
        }
        let goal = count.checked_add(spare)?;
        let mut detail = Vec::with_capacity(self.triangles * 3);
        for tri in idx.chunks_exact(3) {
            if self.protected(tri[0] as usize) && survives_pack(verts, tri) {
                detail.extend_from_slice(tri);
            }
        }
        if detail.len() <= count * 3 {
            return None;
        }
        let positions: Vec<_> = verts.iter().map(|p| [p[0], p[1], p[2]]).collect();
        let other = optimize(
            &detail,
            verts,
            uv,
            goal,
            1,
            true,
            Reduction::AdaptiveRedistribute,
        )
        .pop()?;
        if other.len() <= count * 3
            || other.len() > goal * 3
            || loses_extent(&positions, &detail, &other)
        {
            return None;
        }
        retained.extend(other);
        Some(retained)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[derive(Default)]
    struct Mesh {
        verts: Vec<[f32; 6]>,
        uv: Vec<[f32; 2]>,
        idx: Vec<u32>,
    }

    impl Mesh {
        fn grid(&mut self, n: u32, left: f32, width: f32, shift: f32) {
            let base = self.verts.len() as u32;
            for y in 0..=n {
                for x in 0..=n {
                    let u = x as f32 / n as f32;
                    let v = y as f32 / n as f32;
                    self.verts
                        .push([left + width * u, width * v, 0., 0., 0., 1.]);
                    self.uv.push([shift + 0.125 + u * 0.25, 0.25 + v * 0.25]);
                    if x < n && y < n {
                        let a = base + (n + 1) * y + x;
                        self.idx
                            .extend([a, a + 1, a + n + 1, a + 1, a + n + 2, a + n + 1]);
                    }
                }
            }
        }

        fn repeated(shift: f32) -> Self {
            let mut m = Self::default();
            // The first two grids share positions at their border but have
            // split indices and chart UVs one period apart.
            m.grid(4, -1., 1., 0.);
            m.grid(4, 0., 1., shift);
            m.grid(10, 1.25, 0.25, 0.);
            m
        }

        fn plan(&self) -> Option<Plan> {
            plan(&self.idx, &self.verts, &self.uv)
        }
    }

    #[test]
    fn chart_roundtrip_preserves_interpolation_across_split_vertices() {
        for shift in [-1., 1.] {
            let m = Mesh::repeated(shift);
            let p = m.plan().unwrap();
            assert_eq!(p.triangles, 64);
            let lo = Vec2::new(0.125 + shift.min(0.), 0.25);
            let span = Vec2::new(1.25, 0.25);
            for (i, t) in m.idx.chunks_exact(3).enumerate() {
                let mut source = Vec2::ZERO;
                let mut packed = Vec2::ZERO;
                for (&id, w) in t.iter().zip([0.25, 0.5, 0.25]) {
                    assert_eq!(p.protected(id as usize), i < 64);
                    source += Vec2::from_array(m.uv[id as usize]) * w;
                    packed += Vec2::from_array(p.packed(id as usize)) * w;
                }
                let actual = lo + span * Vec2::from_array(p.source(packed.to_array()));
                let delta = actual - source;
                assert!((delta - delta.round()).abs().max_element() < 1e-5);
                if i >= 64 {
                    assert!(delta.abs().max_element() < 1e-5);
                }
            }
            assert!(p.refine(&m.idx, &m.verts, &m.uv, &m.idx[3..], 0).is_none());
            let full = p.refine(&m.idx, &m.verts, &m.uv, &m.idx[3..], 1).unwrap();
            assert_eq!(full.len(), m.idx.len());
        }
    }

    #[test]
    fn minimum_component_can_fill_exactly_one_third_of_the_mesh() {
        let mut m = Mesh::repeated(1.);
        m.idx.truncate(192 * 3);
        assert_eq!(m.plan().unwrap().triangles, 64);
        m.idx.truncate(191 * 3);
        assert!(m.plan().is_none());
    }

    #[test]
    fn repeat_support_is_independent_of_face_order() {
        for minority in [4, 8] {
            let mut m = Mesh::repeated(1.);
            // Split the 64 connected faces and give each the same folded UVs.
            for (i, id) in m.idx[..64 * 3].iter_mut().enumerate() {
                let mut uv = [[0.125, 0.25], [0.375, 0.25], [0.125, 0.5]][i % 3];
                if i >= (64 - minority) * 3 {
                    uv[0] += 1.;
                }
                m.verts.push(m.verts[*id as usize]);
                *id = m.uv.len() as u32;
                m.uv.push(uv);
            }
            assert_eq!(m.plan().is_some(), minority == 8);
            m.idx[..64 * 3].rotate_right(minority * 3);
            assert_eq!(m.plan().is_some(), minority == 8);
        }
    }

    #[test]
    fn rejects_only_faces_lost_to_packet_precision() {
        let mut v = [[0.0; 6]; 3];
        v[1][0] = 1.;
        v[2][1] = 0.1 / 16383.;
        assert!(!survives_pack(&v, &[0, 1, 2]));
        v[2][1] = 1. / 16383.;
        assert!(survives_pack(&v, &[0, 1, 2]));
    }

    #[test]
    fn crossing_faces_and_unrelated_charts_stay_on_the_default_path() {
        assert!(Mesh::repeated(0.).plan().is_none());
        assert!(Mesh::repeated(1.1).plan().is_none());
        let mut m = Mesh::repeated(1.);
        m.uv[0][0] += 1.;
        assert!(m.plan().is_none());
        let mut m = Mesh::repeated(1.);
        m.idx[0] = u32::MAX;
        assert!(m.plan().is_none());
        let mut m = Mesh::repeated(1.);
        m.uv[0][0] = f32::NAN;
        assert!(m.plan().is_none());
    }
}
