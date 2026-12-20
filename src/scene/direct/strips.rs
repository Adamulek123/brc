//! Preserve narrow ridged surfaces. A normal isotropic mip averages grooves
//! into grey. Keep native row spacing on high-contrast strips and compress
//! only across the axis along which the source changes little.
use super::{Material, Object, Pixels, Vec2};
use std::collections::BTreeMap;

const WIDTH: usize = 6;
const INNER: usize = WIDTH - 2;
struct Strip {
    lo: Vec2,
    hi: Vec2,
    start: usize,
    height: usize,
    material: usize,
    object: usize,
    vertices: Vec<usize>,
}
#[derive(Default)]
pub(in crate::scene) struct Plan(Vec<Strip>);
impl Plan {
    pub(super) fn width(&self) -> usize {
        WIDTH * self.0.len()
    }
    pub(super) fn detect(objects: &[Object], mats: &[Material], images: &[Option<Pixels>]) -> Self {
        let mut out = Self::default();
        let mut probes = 0;
        let mut vertices = 0;
        let mut indices = 0;
        for (object, obj) in objects.iter().enumerate() {
            let material = obj.groups[0].material;
            let m = &mats[material];
            let Some(map) = m.color else { continue };
            if m.tint.is_some()
                || m.base != super::Vec3::ONE
                || map.transform.is_some()
                || map.nearest
                || m.occlusion_strength > 0.
                || m.layers.composite()
                || m.emission != super::Vec3::ZERO
                || m.layers.sheen != super::Vec3::ZERO
                || m.min.min_element() < 0.
                || m.max.max_element() > 1.
            {
                continue;
            }
            let Some(tex) = images[map.index].as_ref() else {
                continue;
            };
            if tex.height < 512 || !tex.alpha.is_empty() {
                continue;
            }
            vertices += obj.uv.len();
            indices += obj.groups[0].indices.len();
            if vertices > 128000 || indices > 384000 {
                break;
            }
            for chart in islands(&obj.groups[0].indices, obj.uv.len()) {
                if !(8..=96).contains(&chart.len()) {
                    continue;
                }
                let points = || chart.iter().map(|&i| Vec2::from_array(obj.uv[i]));
                let lo = points().fold(Vec2::ONE, Vec2::min);
                let hi = points().fold(Vec2::ZERO, Vec2::max);
                let dim = Vec2::new(tex.width as f32, tex.height as f32);
                let span = (hi - lo) * dim;
                if span.x < 8. || span.y < 64. || span.y < 3. * span.x || span.y > 250. {
                    continue;
                }
                let (x, y) = ((lo.x * dim.x) as usize, (lo.y * dim.y) as usize);
                if y == 0 || y + span.y.ceil() as usize + 3 >= tex.height {
                    continue;
                }
                probes += 1;
                if probes > 256 {
                    return out;
                }
                let mut dx = 0usize;
                let mut dy = 0usize;
                let mut n = 0;
                for b in y + 2..y + span.y as usize - 2 {
                    for a in x + 2..x + span.x as usize - 2 {
                        let p = 3 * (b * tex.width + a);
                        let s = |d: usize| tex.data[p + 1].abs_diff(tex.data[p + 1 + d]) as usize;
                        dx += s(3);
                        dy += s(3 * tex.width);
                        n += 1;
                    }
                }
                if dy > n * 32 && dy > 12 * dx {
                    out.0.push(Strip {
                        lo,
                        hi,
                        start: y - 1,
                        height: tex.height,
                        material,
                        object,
                        vertices: chart,
                    });
                    if out.0.len() == 3 {
                        return out;
                    }
                }
            }
        }
        out
    }
    pub(in crate::scene) fn retained(&self, obj: usize, len: usize) -> Vec<bool> {
        let mut mask = vec![false; len];
        for s in &self.0 {
            if s.object == obj {
                for &i in &s.vertices {
                    mask[i] = true;
                }
            }
        }
        mask
    }
    pub(in crate::scene) fn remap(
        &self,
        obj: usize,
        uv: &mut [[f32; 2]],
        ids: &[usize],
        idx: &[u32],
    ) {
        let width = 252 - self.width();
        for (i, s) in self.0.iter().enumerate() {
            if s.object != obj {
                continue;
            }
            let member = |v: &u32| {
                ids.get(*v as usize)
                    .is_some_and(|id| s.vertices.binary_search(id).is_ok())
            };
            if idx
                .chunks_exact(3)
                .any(|t| t.iter().any(member) && !t.iter().all(member))
            {
                continue;
            }
            for (p, id) in uv.iter_mut().zip(ids) {
                if s.vertices.binary_search(id).is_ok() {
                    let u = ((p[0] - s.lo.x) / (s.hi.x - s.lo.x)).clamp(0., 1.);
                    p[0] = ((width + 3 + i * WIDTH) as f32 + u * INNER as f32) / width as f32;
                    p[1] = (p[1] * s.height as f32 - s.start as f32) / 252.;
                }
            }
        }
    }
    pub(super) fn fill(
        &self,
        atlas: &mut [[u8; 10]],
        mats: &[Material],
        images: &[Option<Pixels>],
    ) {
        let width = 256 - self.width();
        for (i, s) in self.0.iter().enumerate() {
            let map = mats[s.material].color.unwrap();
            let tex = images[map.index].as_ref().unwrap();
            for row in 0usize..256 {
                let y = (row.saturating_sub(2) + s.start).min(tex.height - 1);
                let b = 2 + (252. * (y as f32 + 0.5) / tex.height as f32) as usize;
                for col in 0..WIDTH {
                    let u = s.lo.x
                        + (s.hi.x - s.lo.x) * ((col.clamp(1, INNER) as f32 - 0.5) / INNER as f32);
                    let a = 2 + (u * (width - 4) as f32) as usize;
                    let mut sample = atlas[b * 256 + a];
                    let j =
                        3 * (y * tex.width + ((u * tex.width as f32) as usize).min(tex.width - 1));
                    sample[..3].copy_from_slice(&tex.data[j..j + 3]);
                    atlas[row * 256 + width + i * WIDTH + col] = sample;
                }
            }
        }
    }
}
fn islands(indices: &[u32], len: usize) -> impl Iterator<Item = Vec<usize>> {
    let mut links: Vec<usize> = (0..len).collect();
    fn root(l: &mut [usize], mut i: usize) -> usize {
        while l[i] != i {
            l[i] = l[l[i]];
            i = l[i];
        }
        i
    }
    for t in indices.chunks_exact(3) {
        let [a, b, c] = [t[0], t[1], t[2]].map(|i| root(&mut links, i as usize));
        links[b] = a;
        links[c] = a;
    }
    let mut groups = BTreeMap::<usize, Vec<usize>>::new();
    for i in 0..len {
        let id = root(&mut links, i);
        if i != id || groups.contains_key(&i) {
            groups.entry(id).or_default().push(i);
        }
    }
    for (&id, group) in &mut groups {
        if group.binary_search(&id).is_err() {
            group.push(id);
            group.sort_unstable();
        }
    }
    groups.into_values()
}

#[test]
fn selected_rows_align_with_source_and_ignore_other_islands() {
    let groups: Vec<_> = islands(&[2, 0, 1, 0, 3, 2, 4, 5, 6], 8).collect();
    assert_eq!(groups.len(), 2);
    assert!(groups.contains(&vec![0, 1, 2, 3]));
    let plan = Plan(vec![Strip {
        lo: Vec2::new(0.25, 0.5),
        hi: Vec2::new(0.3, 0.6),
        start: 511,
        height: 1024,
        material: 0,
        object: 0,
        vertices: vec![0, 1, 2],
    }]);
    let mut uv = [[0.25, 0.5], [0.3, 0.6], [0.28, 0.55], [0.8, 0.1]];
    let orig = uv;
    plan.remap(0, &mut uv, &[0, 1, 2, 3], &[0, 1, 3]);
    assert_eq!(uv, orig);
    plan.remap(0, &mut uv, &[0, 1, 2, 3], &[0, 1, 2]);
    assert_eq!(uv[3], orig[3]);
    assert!((uv[0][0] * 246. + 2. - 251.).abs() < 1e-4);
    assert!((uv[1][0] * 246. + 2. - 255.).abs() < 1e-4);
    assert!((uv[0][1] * 252. - 1.).abs() < 1e-4);
}
