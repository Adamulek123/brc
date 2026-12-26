//! Preserve narrow ridged surfaces. A normal isotropic mip averages grooves
//! into grey. Keep native row spacing on high-contrast strips and compress
//! only across the axis along which the source changes little.
use super::{Material, Object, Pixels, Vec2};
use std::collections::BTreeMap;

const WIDTH: usize = 6;
const INNER: usize = WIDTH - 2;
// Two protected islands may share one atlas column. Preserve a two-pixel
// gutter on every side, with a larger vertical allowance for tall signs.
const COLUMN: usize = 68;
const SLOT: usize = 128;

// Detect dense, bidirectional strokes on light neutral panels. Text and line
// art are both useful. Reject smooth metal and one-directional grooves.
fn printed(tex: &Pixels, lo: Vec2, hi: Vec2) -> bool {
    let dim = Vec2::new(tex.width as f32, tex.height as f32);
    let span = (hi - lo) * dim;
    if span.min_element() < 48. || span.max_element() > 192. {
        return false;
    }
    let [x, y] = (lo * dim).as_usizevec2().to_array();
    let [w, h] = span.as_usizevec2().to_array();
    let mut brightness = 0;
    let mut chroma = 0;
    let mut white = 0;
    let mut black = 0;
    let mut edges = [0; 2];
    for row in y + 3..y + h - 3 {
        for col in x + 3..x + w - 3 {
            let i = (row * tex.width + col) * 3;
            let (r, g, b) = (tex.data[i], tex.data[i + 1], tex.data[i + 2]);
            brightness += g as usize;
            white += usize::from(g >= 192);
            black += usize::from(g <= 64);
            chroma += (r.max(g).max(b) - r.min(g).min(b)) as usize;
            for (counter, stride) in edges.iter_mut().zip([3, 3 * tex.width]) {
                *counter += usize::from(g.abs_diff(tex.data[i + 1 + stride]) > 24);
            }
        }
    }
    let n = (w - 6) * (h - 6);
    // Reverse print needs a bright ink population and a genuinely dark
    // background. Avoid allocating a label tile for mottled grey metal.
    let reverse = black * 2 > n && white * 20 > n;
    (brightness > n * 120 || reverse) && chroma < n * 15 && edges.into_iter().all(|e| e * 32 > n)
}

struct Strip {
    lo: Vec2,
    hi: Vec2,
    start: usize,
    height: usize,
    material: usize,
    object: usize,
    vertices: Vec<usize>,
    label: Option<usize>,
}
#[derive(Default)]
pub(in crate::scene) struct Plan(Vec<Strip>);
impl Plan {
    pub(super) fn width(&self) -> usize {
        self.strip_width() + COLUMN * usize::from(self.labels() > 0)
    }
    pub(super) fn strip_width(&self) -> usize {
        WIDTH * self.0.iter().filter(|s| s.label.is_none()).count()
    }
    pub(super) fn labels(&self) -> usize {
        self.0.iter().filter(|s| s.label.is_some()).count()
    }
    pub(super) fn detect(objects: &[Object], mats: &[Material], images: &[Option<Pixels>]) -> Self {
        let mut out = Self::default();
        let mut probes = 0;
        let mut label_probes = 0;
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
                || m.layers.transmissive_solid()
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
                if !(4..=96).contains(&chart.len()) {
                    continue;
                }
                let points = || chart.iter().map(|&i| Vec2::from_array(obj.uv[i]));
                let lo = points().fold(Vec2::ONE, Vec2::min);
                let hi = points().fold(Vec2::ZERO, Vec2::max);
                let dim = Vec2::new(tex.width as f32, tex.height as f32);
                let span = (hi - lo) * dim;
                if out.labels() < 2
                    && chart.len() <= 32
                    && label_probes < 64
                    && span.min_element() >= 48.
                    && span.max_element() <= 192.
                {
                    label_probes += 1;
                    if printed(tex, lo, hi) {
                        out.0.push(Strip {
                            lo,
                            hi,
                            start: 0,
                            height: tex.height,
                            material,
                            object,
                            vertices: chart,
                            label: Some(out.labels()),
                        });
                        continue;
                    }
                }
                if chart.len() < 8
                    || span.x < 8.
                    || span.y < 64.
                    || span.y < 3. * span.x
                    || span.y > 250.
                {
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
                        label: None,
                        lo,
                        hi,
                        start: y - 1,
                        height: tex.height,
                        material,
                        object,
                        vertices: chart,
                    });
                    if out.0.len() - out.labels() == 3 {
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
        let mut strip = 0;
        for s in &self.0 {
            let i = strip;
            strip += usize::from(s.label.is_none());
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
                    if let Some(slot) = s.label {
                        let v = ((p[1] - s.lo.y) / (s.hi.y - s.lo.y)).clamp(0., 1.);
                        // The caller adds the two-pixel gutter offset.
                        p[0] = ((256 - COLUMN) as f32 + u * (COLUMN - 4) as f32) / width as f32;
                        p[1] = ((slot * SLOT) as f32 + v * (SLOT - 4) as f32) / 252.;
                        continue;
                    }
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
        let mut strip = 0;
        for s in &self.0 {
            let map = mats[s.material].color.unwrap();
            let tex = images[map.index].as_ref().unwrap();
            if let Some(slot) = s.label {
                let step = (s.hi - s.lo) / Vec2::new((COLUMN - 4) as f32, (SLOT - 4) as f32);
                for row in 0..SLOT {
                    for col in 0..COLUMN {
                        let uv = s.lo
                            + step
                                * Vec2::new(
                                    col.clamp(2, COLUMN - 3) as f32 - 1.5,
                                    row.clamp(2, SLOT - 3) as f32 - 1.5,
                                );
                        let a = 2 + (uv.x * (width - 4) as f32) as usize;
                        let b = 2 + (uv.y * 252.) as usize;
                        let mut sample = atlas[b * 256 + a];
                        let rgb = tex.sample::<false>(uv, false, None, None);
                        sample[..3]
                            .copy_from_slice(&(rgb * 255.).to_array().map(|c| c.round() as u8));
                        atlas[(slot * SLOT + row) * 256 + 256 - COLUMN + col] = sample;
                    }
                }
                continue;
            }
            let i = strip;
            strip += 1;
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
pub(super) fn islands(indices: &[u32], len: usize) -> impl Iterator<Item = Vec<usize>> + use<> {
    let mut links: Vec<usize> = (0..len).collect();
    use crate::scene::root;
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
fn grooves_cannot_bypass_solid_tint() {
    use serde_json::json;
    let object: Object = serde_json::from_value(json!({
        "name":"groove","groups":[{"material":0,"indices":[0,1,2,2,3,4,4,5,6,6,7,0]}],
        "uv":[[0,0.25],[0.5,0.25],[0,0.3125],[0.5,0.3125],
              [0,0.375],[0.5,0.375],[0,0.4375],[0.5,0.4375]],
        "samples":[[0,0]]
    }))
    .unwrap();
    let images = [Some(Pixels {
        width: 32,
        height: 512,
        alpha: vec![],
        data: (0..512)
            .flat_map(|y| [255, if y % 2 == 0 { 255 } else { 0 }, 0].repeat(32))
            .collect(),
    })];
    let width = |thickness| {
        let m = super::tinted_material(
            json!({
                "pbrMetallicRoughness":{"metallicFactor":0,"baseColorTexture":{"index":0}},
                "extensions":{
                    "KHR_materials_transmission":{"transmissionFactor":1},
                    "KHR_materials_volume":{"thicknessFactor":thickness}
                }
            }),
            glam::Vec4::ONE,
        )
        .unwrap();
        Plan::detect(std::slice::from_ref(&object), &[m], &images).width()
    };
    assert_eq!(width(0), WIDTH);
    assert_eq!(width(1), 0);
}

#[test]
fn selected_rows_align_with_source_and_ignore_other_islands() {
    let groups: Vec<_> = islands(&[2, 0, 1, 0, 3, 2, 4, 5, 6], 8).collect();
    assert_eq!(groups.len(), 2);
    assert!(groups.contains(&vec![0, 1, 2, 3]));
    let plan = Plan(vec![Strip {
        label: None,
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

#[test]
fn neutral_print_requires_two_stroke_directions_and_retains_gutters() {
    let panel = |both| Pixels {
        width: 64,
        height: 64,
        alpha: vec![],
        data: (0..4096)
            .flat_map(|i| {
                [if i % 8 == 3 || (both && i / 64 % 8 == 3) {
                    48
                } else {
                    200
                }; 3]
            })
            .collect(),
    };
    assert!(!printed(&panel(false), Vec2::ZERO, Vec2::ONE));
    assert!(printed(&panel(true), Vec2::ZERO, Vec2::ONE));
    let mut reverse = panel(true);
    for c in &mut reverse.data {
        *c = 255 - *c;
    }
    assert!(printed(&reverse, Vec2::ZERO, Vec2::ONE));
    for c in &mut reverse.data {
        *c = (*c).min(160);
    }
    assert!(!printed(&reverse, Vec2::ZERO, Vec2::ONE));
    let m = super::tinted_material(
        serde_json::json!({
            "pbrMetallicRoughness":{"baseColorTexture":{"index":0}}
        }),
        glam::Vec4::ONE,
    )
    .unwrap();
    // At 1:1 scale each source pixel encodes its coordinates.
    let images = [Some(Pixels {
        width: 64,
        height: 124,
        alpha: vec![],
        data: (1..=124u8)
            .flat_map(|y| (1..=64u8).flat_map(move |x| [x, y, 255]))
            .collect(),
    })];
    for slot in 0..2 {
        let plan = Plan(vec![Strip {
            lo: Vec2::ZERO,
            hi: Vec2::ONE,
            start: 0,
            height: 124,
            object: 0,
            material: 0,
            vertices: vec![0, 1, 2],
            label: Some(slot),
        }]);
        let mut uv = [[0., 0.], [1., 1.], [0.5, 0.5]];
        plan.remap(0, &mut uv, &[0, 1, 2], &[0, 1, 2]);
        let mut atlas = vec![[0; 10]; 256 * 256];
        plan.fill(&mut atlas, std::slice::from_ref(&m), &images);
        for (i, p) in uv[..2].iter().enumerate() {
            assert!(
                (p[0] * (252 - plan.width()) as f32 + 2.
                    - (258 - COLUMN + i * (COLUMN - 4)) as f32)
                    .abs()
                    < 1e-4
            );
            assert!((p[1] * 252. + 2. - (slot * SLOT + 2 + i * (SLOT - 4)) as f32).abs() < 1e-4);
            let x = (p[0] * (252 - plan.width()) as f32 + 2.).round() as usize - i;
            let y = (p[1] * 252. + 2.).round() as usize - i;
            let expected = if i == 0 { [1, 1, 255] } else { [64, 124, 255] };
            for dx in 0..=2 {
                for dy in 0..=2 {
                    let offset = dy * 256 + dx;
                    let corner = y * 256 + x;
                    let pos = if i == 0 {
                        corner - offset
                    } else {
                        corner + offset
                    };
                    assert_eq!(atlas[pos][..3], expected);
                }
            }
        }
        assert_eq!(atlas[((1 - slot) * SLOT) * 256 + 255], [0; 10]);
    }
}
