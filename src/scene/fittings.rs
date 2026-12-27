//! Recover small repeated, tapered fittings that decimation left as flat
//! slivers. Fit a two-sided outline in each fitting's own principal plane.
//! Keep the parent geometry single-sided and reuse its atlas.
use super::Part;
use glam::Vec3;

struct Outline {
    points: [Vec3; 5],
    normal: Vec3,
}

fn profile(group: &[usize], pos: &[[f32; 3]]) -> Option<Outline> {
    let offsets = |i: &usize| Vec3::from_array(pos[*i]);
    let center = group.iter().map(offsets).sum::<Vec3>() / group.len() as f32;
    let points = || group.iter().map(|i| offsets(i) - center);
    let far = |a: Vec3, b: Vec3| a.length_squared().total_cmp(&b.length_squared());
    // Power iteration on a bounded cloud of welded positions. Test the
    // principal axis and thickness so rings and sheets are not filled in.
    let mut axis = points().max_by(|a, b| far(*a, *b))?.try_normalize()?;
    for _ in 0..10 {
        axis = points()
            .map(|p| p * p.dot(axis))
            .sum::<Vec3>()
            .try_normalize()?;
    }
    let proj = |p: Vec3| p - axis * axis.dot(p);
    let major = points().map(proj).max_by(|a, b| far(*a, *b))?;
    let radial = major.try_normalize()?;
    let normal = axis.cross(radial).try_normalize()?;
    let radius = major.length();
    let thickness = points().map(|p| normal.dot(p).abs()).fold(0., f32::max);
    if !(0.002..=0.05).contains(&radius) || thickness < 0.75 * radius {
        return None;
    }
    let span = |dir: Vec3| {
        points()
            .map(|p| p.dot(dir))
            .fold(f32::NEG_INFINITY, f32::max)
    };
    let (lo, hi) = (-span(-axis), span(axis));
    let height = hi - lo;
    if !(2.0..=4.0).contains(&(height / radius)) || height > 0.125 {
        return None;
    }
    // The wider shoulder belongs at the pointed end, the narrow
    // attachment at the opposite end. Reject symmetric profiles.
    let r = |a: Vec3| {
        points()
            .filter(|p| p.dot(a) > height * 0.25)
            .map(|p| proj(p).length())
            .fold(0., f32::max)
    };
    let mid = center + axis * ((hi + lo) * 0.5);
    let (left, right) = (r(-axis), r(axis));
    let stem = left.min(right);
    if left.max(right) < 0.6 * radius || !(0.15..=0.5).contains(&(stem / radius)) {
        return None;
    }
    let up = if left > right { axis } else { -axis };
    let side = normal.cross(up);
    let pole = mid - up * height * 0.5;
    let neck = mid + up * height * 0.45;
    let shoulder = mid - up * height / 6.;
    let normal = side.cross(up);
    // Expand the attachment slightly to represent its transition to the
    // shoulder. Preserve the measured full width at the widest section.
    let width = stem + (radius - stem) * 0.25;
    let points = [
        pole,
        shoulder + side * radius,
        neck + side * width,
        neck - side * width,
        shoulder - side * radius,
    ];
    if points.iter().any(|q| q.abs().max_element() > 2.) {
        return None;
    }
    Some(Outline { points, normal })
}

pub(super) fn split(
    source: &[u32],
    verts: &[[f32; 6]],
    uv: &[[f32; 2]],
    baseline: &mut Vec<u32>,
    material: usize,
    name: &str,
) -> Option<Part> {
    const MIN_OUTLINES: usize = 32;
    const FAN: [u32; 9] = [0, 1, 2, 0, 2, 3, 0, 3, 4];
    // Enough indices for the outlines and at least one parent triangle.
    if !(MIN_OUTLINES * FAN.len() + 3..=18000).contains(&baseline.len())
        || source.len() < 4 * baseline.len()
        || source.len() > 3 * 128000
        || verts.len() > 256000
    {
        return None;
    }
    let pos: Vec<_> = verts.iter().map(|v| [v[0], v[1], v[2]]).collect();
    let (groups, labels) = super::attachments::islands(source, &pos);
    if !(MIN_OUTLINES..=2048).contains(&groups.len()) {
        return None;
    }
    let mut counts = vec![0usize; pos.len()];
    for t in baseline.chunks_exact(3) {
        let id = labels[t[0] as usize];
        if t.iter().any(|&v| labels[v as usize] != id) {
            return None;
        }
        counts[id] += 1;
    }
    // A fitting may have UV seams on every flank. Sample one source
    // triangle instead of interpolating across unrelated atlas charts.
    let mut patches = vec![None; pos.len()];
    for t in source.chunks_exact(3) {
        let [a, b, c] = [t[0], t[1], t[2]].map(|i| i as usize);
        let point = |i: usize| Vec3::from_array(pos[i]);
        let area = (point(b) - point(a))
            .cross(point(c) - point(a))
            .length_squared();
        let patch = &mut patches[labels[a]];
        if patch.is_none_or(|(best, _)| area > best) {
            let center = std::array::from_fn(|k| (uv[a][k] + uv[b][k] + uv[c][k]) / 3.);
            *patch = Some((area, center));
        }
    }
    let mut selected = vec![false; pos.len()];
    let mut rows = Vec::new();
    let mut tex = Vec::new();
    let mut faces = Vec::new();
    let mut freed = 0;
    for group in groups {
        let id = labels[group[0]];
        if !(12..=48).contains(&group.len()) || !(2..=6).contains(&counts[id]) {
            continue;
        }
        let Some(out) = profile(&group, &pos) else {
            continue;
        };
        let base = rows.len() as u32;
        let center = patches[id]?.1;
        let n = out.normal;
        for q in out.points {
            tex.push(center);
            rows.push([q.x, q.y, q.z, n.x, n.y, n.z]);
        }
        faces.extend(FAN.map(|i| base + i));
        selected[id] = true;
        freed += counts[id] * 3;
    }
    // Never exceed the old triangle count or consume the entire parent.
    if faces.len() < MIN_OUTLINES * FAN.len() || faces.len() > freed || freed >= baseline.len() {
        return None;
    }
    let pose = super::pack_rows(rows.iter());
    baseline.retain(|&i| !selected[labels[i as usize]]);
    Some(Part {
        name: name.to_owned(),
        material,
        double_sided: true,
        uv: tex,
        levels: vec![faces],
        poses: vec![pose],
        keys: vec![1],
        ranges: vec![],
        mesh_collider: false,
        self_distance: None,
        skin: None,
        cloth: None,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    fn cloud() -> Vec<[f32; 3]> {
        // A broad lower bell tapering to a narrow mounting stem.
        let mut points = vec![[0., -0.03, 0.]];
        for (height, radius) in [
            (-0.02, 0.015),
            (-0.008, 0.020),
            (0.012, 0.007),
            (0.028, 0.005),
        ] {
            for i in 0..6 {
                let (s, c) = (i as f32 * std::f32::consts::TAU / 6.).sin_cos();
                points.push([radius * c, height, radius * s]);
            }
        }
        points
    }

    #[test]
    fn taper_follows_source_axis_and_rejects_flat_or_symmetric_parts() {
        let mut points = cloud();
        let ids: Vec<_> = (0..points.len()).collect();
        for _ in 0..3 {
            let outline = profile(&ids, &points).unwrap();
            assert!(outline.points[0].distance(Vec3::from_array(points[0])) < 0.0001);
            assert!(outline.normal.is_normalized());
            for p in &mut points {
                p.rotate_left(1);
            }
        }
        let mut flat = points.clone();
        for p in &mut flat {
            p[2] = 0.;
        }
        assert!(profile(&ids, &flat).is_none());
        let mut other = points.clone();
        for p in &mut other {
            p[1] = -p[1];
        }
        points.extend(other);
        assert!(profile(&(0..points.len()).collect::<Vec<_>>(), &points).is_none());
    }

    #[test]
    fn replaces_under_budget_shells_without_consuming_their_parent() {
        let mut verts = vec![];
        let mut source = vec![];
        let mut base = vec![];
        let mut uv = vec![];
        let mut expected = vec![];
        for j in 0..32 {
            let b = verts.len() as u32;
            // Offset one shoulder so (12, 7, 18) is uniquely largest.
            let mut points = cloud();
            points[7] = [0.0207, -0.008, 0.001];
            for (i, [x, y, z]) in points.into_iter().enumerate() {
                verts.push([x + j as f32 * 0.05, y, z, 1., 0., 0.]);
                uv.push([(32 * j + i) as f32 / 1024., (i * i) as f32 / 1024.]);
            }
            let center = [(96 * j + 37) as f32 / 3072., 517. / 3072.];
            expected.extend([center; 5]);
            for h in 0..4 {
                for k in 0..6 {
                    let i = b + 1 + h * 6 + k;
                    let next = b + 1 + h * 6 + (k + 1) % 6;
                    if h == 0 {
                        source.extend([b, i, next]);
                    } else {
                        source.extend([i - 6, next - 6, i, next - 6, next, i]);
                    }
                }
            }
            base.extend([b, b + 1, b + 2, b + 2, b + 1, b, b + 1, b + 3, b + 6]);
        }
        base.extend([0, 3, 4]);
        let before = base.clone();
        assert!(split(&source, &verts, &uv, &mut base, 0, "").is_none());
        assert_eq!(base, before);
        base.truncate(base.len() - 3);
        let b = verts.len() as u32;
        for v in [Vec3::X, Vec3::Y, Vec3::Z] {
            verts.push([v.x, v.y, v.z, 0., 0., 1.]);
            uv.push([0., 0.]);
        }
        let parent = [b, b + 1, b + 2];
        source.extend(parent);
        base.extend(parent);
        let p = split(&source, &verts, &uv, &mut base, 0, "").unwrap();
        assert_eq!(base, parent);
        assert!(p.double_sided);
        assert_eq!(p.levels[0].len() + parent.len(), before.len());
        assert_eq!(p.uv, expected);
    }
}
