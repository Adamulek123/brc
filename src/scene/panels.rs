//! Static fits of thin, textured shells. Match opposed rectangular UV
//! grids before sharing their paint. Keep both surfaces and the rim.
use glam::{Vec2, Vec3};
use std::collections::HashMap;

const EPS: f32 = 1e-5;

#[derive(Clone)]
struct Rect {
    lo: Vec2,
    span: Vec2,
}

impl Rect {
    fn at(&self, t: Vec2) -> Vec2 {
        self.lo + t * self.span
    }

    fn local(&self, p: Vec2) -> Vec2 {
        (p - self.lo) / self.span
    }
}

struct Grid {
    rect: Rect,
    rows: Vec<Vec<u32>>,
    area: f32,
}

// A corner count alone cannot distinguish a complete cell from a
// duplicated triangle and a hole. Each pair must omit opposite corners.
fn covered(faces: &[&[u32; 3]], slots: &[[u8; 2]], w: usize, h: usize) -> bool {
    let mut missing = vec![0u8; (w - 1) * (h - 1)];
    for tri in faces {
        let coords = tri.map(|id| slots[id as usize]);
        let x = coords.iter().map(|p| p[0]).min().unwrap();
        let y = coords.iter().map(|p| p[1]).min().unwrap();
        let mut mask = 0b1111u8;
        for [u, v] in coords {
            if u - x > 1 || v - y > 1 {
                return false;
            }
            mask &= !(1 << ((u - x) + 2 * (v - y)));
        }
        if mask.count_ones() != 1 {
            return false;
        }
        missing[y as usize * (w - 1) + x as usize] |= mask;
    }
    missing.iter().all(|&m| matches!(m, 0b1001 | 0b0110))
}

fn grids(idx: &[u32], verts: &[[f32; 6]], uv: &[[f32; 2]]) -> Option<(Vec<Grid>, Vec<usize>)> {
    let mut links = vec![vec![]; verts.len()];
    let mut owners = vec![usize::MAX; verts.len()];
    let mut slots = vec![[0u8; 2]; verts.len()];
    let (triangles, tail) = idx.as_chunks::<3>();
    if !tail.is_empty() {
        return None;
    }
    for (corner, &id) in idx.iter().enumerate() {
        links[id as usize].push(corner as u32);
    }
    let point = |i: u32| Vec3::from_slice(&verts[i as usize]);
    let tex = |i: u32| Vec2::from_array(uv[i as usize]);
    let mut grids = Vec::new();
    for root in 0..links.len() {
        if links[root].is_empty() {
            continue;
        }
        let mut stack = vec![root as u32];
        let mut ids = Vec::new();
        let mut lo = Vec2::ONE;
        let mut hi = Vec2::ZERO;
        let mut faces = Vec::new();
        while let Some(i) = stack.pop() {
            let neighbors = std::mem::take(&mut links[i as usize]);
            if !neighbors.is_empty() {
                ids.push(i);
                owners[i as usize] = root;
                lo = lo.min(tex(i));
                hi = hi.max(tex(i));
                for corner in neighbors {
                    let corner = corner as usize;
                    let tri = &triangles[corner / 3];
                    if corner.is_multiple_of(3) {
                        faces.push(tri);
                    }
                    stack.push(tri[(corner + 1) % 3]);
                }
            }
        }
        let span = hi - lo;
        if span.min_element() < EPS {
            // Rim strips with zero UV area must still share positions with
            // the two surfaces. We check that after matching all charts.
            continue;
        }
        let mut axes = [Vec::new(), Vec::new()];
        for (axis, coords) in axes.iter_mut().enumerate() {
            coords.extend(ids.iter().map(|&i| tex(i)[axis]));
            coords.sort_unstable_by(f32::total_cmp);
            coords.dedup_by(|a, b| (*a - *b).abs() < EPS);
        }
        let [w, h] = axes.each_ref().map(Vec::len);
        if w.min(h) < 2
            || w.max(h) > 128
            || w * h != ids.len()
            || faces.len() != 2 * (w - 1) * (h - 1)
            || grids.len() >= 64
        {
            return None;
        }
        let mut rows = vec![vec![u32::MAX; w]; h];
        for i in ids {
            let [x, y] =
                std::array::from_fn(|k| axes[k].partition_point(|&c| tex(i)[k] - c >= EPS));
            let slot = rows.get_mut(y)?.get_mut(x)?;
            if *slot != u32::MAX {
                return None;
            }
            *slot = i;
            slots[i as usize] = [x as u8, y as u8];
        }
        if !covered(&faces, &slots, w, h) {
            return None;
        }
        let area = rows
            .windows(2)
            .map(|p| {
                (1..w)
                    .map(|i| {
                        let a = point(p[0][i - 1]);
                        (point(p[0][i]) - a).cross(point(p[1][i - 1]) - a).length()
                    })
                    .sum::<f32>()
            })
            .sum();
        grids.push(Grid {
            rect: Rect { lo, span },
            rows,
            area,
        });
    }
    grids.sort_by(|a, b| a.area.total_cmp(&b.area));
    Some((grids, owners))
}

// Match every grid point, including the boundary. Similar UV rectangles
// alone are insufficient evidence of two sides of the same sheet.
fn opposite(a: &Grid, b: &Grid, verts: &[[f32; 6]], flip: usize) -> bool {
    if a.rows.len() != b.rows.len() || a.rows[0].len() != b.rows[0].len() {
        return false;
    }
    let pos = |i: u32| Vec3::from_slice(&verts[i as usize]);
    let normal = |i: u32| Vec3::from_slice(&verts[i as usize][3..]);
    let tolerance = a.area.sqrt() * 0.03;
    for (y, row) in a.rows.iter().enumerate() {
        for (x, &i) in row.iter().enumerate() {
            let j = b.rows[if flip == 1 { a.rows.len() - 1 - y } else { y }]
                [if flip == 0 { row.len() - 1 - x } else { x }];
            if pos(i).distance(pos(j)) > tolerance || normal(i).dot(normal(j)) > -0.95 {
                return false;
            }
        }
    }
    true
}

// Base color and optical alpha, then effective linear emission.
type Paint = ([u8; 4], [u8; 3]);

fn same_paint(a: &Grid, b: &Grid, uv: &[[f32; 2]], sample: &impl Fn([f32; 2]) -> Paint) -> bool {
    // Sample corresponding points on the surfaces. An inner shell may
    // have a slightly different unwrap because its arc lengths differ.
    let remap = |axis: usize, t: f32| {
        let value = |grid: &Grid, k: usize| {
            let id = if axis == 0 {
                grid.rows[0][k]
            } else {
                grid.rows[k][0]
            };
            uv[id as usize][axis]
        };
        let end = if axis == 0 {
            a.rows[0].len()
        } else {
            a.rows.len()
        };
        let i = (1..end).find(|&i| value(a, i) >= t).unwrap_or(end - 1);
        let f = (t - value(a, i - 1)) / (value(a, i) - value(a, i - 1));
        value(b, i - 1) * (1. - f) + value(b, i) * f
    };
    const SIDE: usize = 32;
    let mut rgb = 0;
    let mut glow_error = 0;
    let mut delta = 0i64;
    let mut squared = 0i64;
    let mut sums = [[0i64; 3]; 2];
    let mut energy = [0i64; 2];
    let mut alpha = 0;
    let mut bias = 0i32;
    for y in 0..SIDE {
        for x in 0..SIDE {
            let t = a
                .rect
                .at((Vec2::new(x as f32, y as f32) + 0.5) / SIDE as f32);
            let (front, front_glow) = sample(t.to_array());
            let (back, back_glow) = sample([remap(0, t.x), remap(1, t.y)]);
            for k in 0..3 {
                rgb += usize::from(front[k].abs_diff(back[k]));
                let d = i64::from(front_glow[k]) - i64::from(back_glow[k]);
                glow_error += d.abs();
                delta += d;
                squared += d * d;
                for (i, value) in [front_glow[k], back_glow[k]].into_iter().enumerate() {
                    let v = i64::from(value);
                    sums[i][k] += v;
                    energy[i] += v * v;
                }
            }
            alpha += usize::from(front[3].abs_diff(back[3]));
            bias += i32::from(front[3]) - i32::from(back[3]);
        }
    }
    const PIXELS: i64 = (SIDE * SIDE) as i64;
    const N: i64 = 3 * PIXELS;
    const TOLERANCE: i64 = 6;
    // The inside of a lit shell can add a neutral glow floor. Share its
    // outward paint only when both sides carry the same detailed pattern.
    // Bound the offset to one tolerance per face, then check the RMS
    // residual against the original tolerance. Compute spatial variance
    // per channel so a flat tint cannot count as detail.
    const MAX_OFFSET: i64 = 2 * TOLERANCE;
    let same_pattern = (0..3).all(|k| (sums[0][k] - sums[1][k]).abs() <= MAX_OFFSET * PIXELS)
        && N * squared - delta * delta <= (TOLERANCE * N).pow(2)
        && (0..2).all(|i| {
            PIXELS * energy[i] - sums[i].iter().map(|s| s * s).sum::<i64>()
                > MAX_OFFSET.pow(2) * N * PIXELS
        });
    rgb <= SIDE * SIDE * 3 * 6
        && (glow_error <= N * TOLERANCE || same_pattern)
        && alpha <= SIDE * SIDE * 6
        && bias.unsigned_abs() as usize <= SIDE * SIDE * 2
}

pub(super) struct Plan {
    pub(super) shelves: Vec<Shelf>,
    pairs: Vec<(u32, u32)>,
    charts: Vec<(Rect, Rect)>,
    packed: Vec<[f32; 2]>,
    indices: Vec<u32>,
    cuts: Vec<Vec<(u32, u32)>>,
}

impl Plan {
    #[cfg(test)]
    pub(super) fn test_shelves() -> Self {
        let rect = |x, y, w, h| Rect {
            lo: Vec2::new(x, y),
            span: Vec2::new(w, h),
        };
        let charts = vec![
            (rect(0., 0., 1., 0.6), rect(0.01, 0.01, 0.98, 0.58)),
            (rect(0., 0.6, 0.5, 0.4), rect(0.01, 0.61, 0.48, 0.38)),
            (rect(0.5, 0.6, 0.5, 0.4), rect(0.51, 0.61, 0.48, 0.38)),
        ];
        let packed = charts
            .iter()
            .flat_map(|(_, r)| [r.lo.to_array(), (r.lo + r.span).to_array()])
            .collect();
        Self {
            shelves: vec![],
            pairs: vec![],
            charts,
            packed,
            indices: vec![],
            cuts: vec![],
        }
    }

    pub(super) fn new(
        idx: &[u32],
        verts: &[[f32; 6]],
        uv: &[[f32; 2]],
        sample: impl Fn([f32; 2]) -> Paint,
    ) -> Option<Self> {
        if idx.len() > 3 * 32768 || verts.len() > 65536 || verts.len() != uv.len() {
            return None;
        }
        let (mut grids, owners) = grids(idx, verts, uv)?;
        let mut charts: Vec<(Rect, Rect)> = Vec::new();
        let mut aliases = HashMap::<_, Vec<u32>>::new();
        let position = |i: u32| {
            let [x, y, z, ..] = verts[i as usize];
            super::position_key([x, y, z])
        };
        for i in 0..verts.len() as u32 {
            let duplicates = aliases.entry(position(i)).or_default();
            if duplicates.len() >= 16 {
                return None;
            }
            duplicates.push(i);
        }
        let mut locations = vec![None; verts.len()];
        let mut ranked = Vec::new();
        let mut pairs = Vec::new();
        while let Some(a) = grids.pop() {
            let (j, flip) = grids
                .iter()
                .enumerate()
                .find_map(|(i, b)| (0..2).find(|&k| opposite(&a, b, verts, k)).map(|k| (i, k)))?;
            let mut b = grids.remove(j);
            if flip == 0 {
                for row in &mut b.rows {
                    row.reverse();
                }
            } else {
                b.rows.reverse();
            }
            if !same_paint(&a, &b, uv, &sample) {
                return None;
            }
            let chart = charts
                .iter()
                .position(|(r, _)| {
                    r.lo.abs_diff_eq(a.rect.lo, EPS) && r.span.abs_diff_eq(a.rect.span, EPS)
                })
                .unwrap_or_else(|| {
                    charts.push((a.rect.clone(), a.rect.clone()));
                    charts.len() - 1
                });
            for (&p, &q) in a.rows.iter().flatten().zip(b.rows.iter().flatten()) {
                pairs.push((p, q));
                let local = a.rect.local(Vec2::from_array(uv[p as usize]));
                for i in [p, q] {
                    locations[i as usize] = Some((chart, local));
                }
            }
            let mut rows = a.rows;
            let mut axis = 0;
            if rows.len() > rows[0].len() {
                let transpose = |rows: &[Vec<u32>]| {
                    (0..rows[0].len())
                        .map(|x| rows.iter().map(|r| r[x]).collect())
                        .collect::<Vec<_>>()
                };
                rows = transpose(&rows);
                b.rows = transpose(&b.rows);
                axis = 1;
            }
            // Collapse matching columns together. Choose the vertex with
            // the smallest interpolation error in texture coordinates.
            let mut previous = 0.0f32;
            while rows[0].len() > 3 {
                let cost = |x: usize| {
                    let mut sum = 0.;
                    for row in &rows {
                        let [i, j, k] = [row[x - 1], row[x], row[x + 1]].map(|id| id as usize);
                        let t = (uv[j][axis] - uv[i][axis]) / (uv[k][axis] - uv[i][axis]);
                        let pos = |id: usize| Vec3::from_slice(&verts[id]);
                        sum += pos(i).lerp(pos(k), t).distance_squared(pos(j));
                    }
                    sum / rows.len() as f32
                };
                let (x, error) = (1..rows[0].len() - 1)
                    .map(|x| (x, cost(x)))
                    .min_by(|a, b| a.1.total_cmp(&b.1))?;
                let mut cut = Vec::new();
                for row in rows.iter_mut().chain(&mut b.rows) {
                    let to = row[x - 1];
                    for &id in &aliases[&position(row.remove(x))] {
                        // Keep the original normal and UV seam on a rim.
                        // Never collapse across distinct chart boundaries.
                        let dest = aliases[&position(to)]
                            .iter()
                            .find(|&&j| owners[j as usize] == owners[id as usize])?;
                        cut.push((id, *dest));
                    }
                }
                previous = previous.max(error);
                ranked.push((previous, cut));
            }
        }
        if charts.is_empty() {
            return None;
        }
        // Shelf pack unique charts. Use a small clamped gutter between
        // rectangles so the bilinear footprint stays on the same panel.
        let width = charts.iter().map(|(r, _)| r.span.x).fold(0., f32::max);
        let (mut x, mut y, mut height) = (0., 0., 0.0f32);
        for (rect, packed) in &mut charts {
            if x + rect.span.x > width + EPS {
                x = 0.;
                y = height;
            }
            packed.lo = Vec2::new(x, y);
            x += rect.span.x;
            height = height.max(y + rect.span.y);
        }
        for (_, packed) in &mut charts {
            let size = Vec2::new(width, height);
            packed.lo = packed.lo / size + 0.01;
            packed.span = packed.span / size - 0.02;
            if packed.span.min_element() < 0.02 {
                return None;
            }
        }
        let mut packed = vec![[0.; 2]; verts.len()];
        for (id, slot) in packed.iter_mut().enumerate() {
            if owners[id] == usize::MAX {
                continue;
            }
            let (chart, local) = locations[id].or_else(|| {
                aliases[&position(id as u32)]
                    .iter()
                    .find_map(|&i| locations[i as usize])
            })?;
            *slot = charts[chart].1.at(local).to_array();
        }
        ranked.sort_by(|a, b| a.0.total_cmp(&b.0));
        Some(Self {
            shelves: Vec::new(),
            charts,
            pairs,
            packed,
            indices: idx.to_vec(),
            cuts: ranked.into_iter().map(|(_, cut)| cut).collect(),
        })
    }

    pub(super) fn source(&self, uv: [f32; 2]) -> [f32; 2] {
        let p = Vec2::from_array(uv);
        let mut best = f32::INFINITY;
        let mut source = Vec2::ZERO;
        for (from, to) in &self.charts {
            let t = to.local(p).clamp(Vec2::ZERO, Vec2::ONE);
            let d = p.distance_squared(to.at(t));
            if d < best {
                best = d;
                source = from.at(t);
            }
        }
        source.to_array()
    }

    pub(super) fn packed(&self, id: usize) -> [f32; 2] {
        self.packed[id]
    }

    // A broad illuminated sheet above a row of smaller charts. Snap their
    // boundaries to texels before filtering and clamp the two sides of each
    // gutter independently. Leave irregular multi-row layouts untouched.
    pub(super) fn layout(&mut self, w: usize, h: usize) {
        if !(2..=8).contains(&self.charts.len()) || w < 64 || h < 48 || w > 512 || h > 512 {
            return;
        }
        let main = &self.charts[0].1;
        if main.span.x < 0.95
            || main.span.y < 0.5
            || self.charts[1..].iter().any(|(_, r)| {
                (r.lo.y - self.charts[1].1.lo.y).abs() > EPS || r.lo.y < main.lo.y + main.span.y
            })
        {
            return;
        }
        let y = (h + 4) * 4 / 5 - 2;
        let mut shelves = vec![];
        let sum = self.charts[1..].iter().map(|(r, _)| r.span.x).sum::<f32>();
        let mut cursor = 0;
        let mut acc = 0.;
        let mut packed = vec![];
        for (i, (from, _)) in self.charts.iter().enumerate() {
            let [x0, y0, x1, y1] = if i == 0 {
                [0, 0, w, y]
            } else {
                acc += from.span.x;
                let end = if i + 1 == self.charts.len() {
                    w
                } else {
                    (acc / sum * w as f32).round() as usize
                };
                if end <= cursor + 6 {
                    return;
                }
                let bounds = [cursor, y + 2, end - usize::from(end < w) * 2, h];
                cursor = end;
                bounds
            };
            shelves.push(Shelf {
                lo: from.lo,
                hi: from.lo + from.span,
                bounds: [x0, y0, x1, y1],
            });
            let size = Vec2::new(w as f32, h as f32);
            packed.push(Rect {
                lo: Vec2::new(x0 as f32, y0 as f32) / size,
                span: Vec2::new((x1 - x0) as f32, (y1 - y0) as f32) / size,
            });
        }
        for uv in &mut self.packed {
            let p = Vec2::from_array(*uv);
            for ((_, old), new) in self.charts.iter().zip(&packed) {
                let t = old.local(p);
                if t.min_element() >= -EPS && t.max_element() <= 1. + EPS {
                    *uv = new.at(t.clamp(Vec2::ZERO, Vec2::ONE)).to_array();
                    break;
                }
            }
        }
        for ((_, r), new) in self.charts.iter_mut().zip(packed) {
            *r = new;
        }
        self.shelves = shelves;
    }

    pub(super) fn reduce(&self, budget: usize) -> Option<Vec<u32>> {
        let build = |n: usize| {
            let mut map = (0..self.packed.len() as u32).collect::<Vec<_>>();
            for cut in self.cuts[..n].iter().rev() {
                for &(i, j) in cut {
                    map[i as usize] = map[j as usize];
                }
            }
            let mut result = Vec::new();
            for tri in self.indices.chunks_exact(3) {
                let [a, b, c] = [tri[0], tri[1], tri[2]].map(|i| map[i as usize]);
                if a != b && b != c && a != c {
                    result.extend([a, b, c]);
                }
            }
            result
        };
        let (mut lo, mut hi) = (0, self.cuts.len());
        while lo < hi {
            let mid = (lo + hi) / 2;
            if build(mid).len() > 3 * budget {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        let result = build(lo);
        (!result.is_empty() && result.len() <= 3 * budget).then_some(result)
    }
}

pub(super) struct Shelf {
    pub lo: Vec2,
    pub hi: Vec2,
    pub bounds: [usize; 4],
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shelf_repacking_preserves_source_coordinates_and_separate_gutters() {
        for (w, h) in [(124, 76), (252, 156), (508, 316)] {
            let mut p = Plan::test_shelves();
            let before: Vec<_> = p.packed.iter().map(|&uv| p.source(uv)).collect();
            p.layout(w, h);
            assert_eq!(p.shelves.len(), 3);
            for (uv, src) in p.packed.iter().zip(before) {
                assert!(Vec2::from_array(p.source(*uv)).abs_diff_eq(Vec2::from_array(src), EPS));
            }
            assert_eq!(p.shelves[0].bounds[3] + 2, p.shelves[1].bounds[1]);
            assert_eq!(p.shelves[1].bounds[2] + 2, p.shelves[2].bounds[0]);
        }
    }

    #[test]
    fn grid_requires_complementary_halves_and_keeps_exact_eps_spacing() {
        let uv = [[0., 0.], [EPS, 0.], [1., 0.], [0., 1.], [EPS, 1.], [1., 1.]];
        let vertices = uv.map(|[x, y]| [x, y, 0., 0., 0., 1.]);
        let mut faces = [0, 1, 3, 3, 1, 4, 1, 2, 5, 1, 5, 4];
        let (charts, _) = grids(&faces, &vertices, &uv).unwrap();
        assert_eq!(charts[0].rows[0], [0, 1, 2]);
        for bad in [[0, 1, 3], [0, 1, 4], [0, 2, 4], [1, 1, 4]] {
            faces[3..6].copy_from_slice(&bad);
            assert!(grids(&faces, &vertices, &uv).is_none());
        }
    }

    #[test]
    fn validates_both_sides_before_sharing_a_chart() {
        let mut vertices = Vec::new();
        let mut uv = Vec::new();
        let mut indices = Vec::new();
        for side in [1.0, -1.0] {
            let start = vertices.len() as u32;
            for y in [0., 1.] {
                for x in [0., 0.25, 0.5, 0.75, 1.] {
                    vertices.push([x, y, side * 0.005, 0., 0., side]);
                    uv.push([if side > 0. { 0.4 * x } else { 1. - 0.4 * x }, y]);
                }
            }
            for i in start..start + 4 {
                let mut cell = [i, i + 1, i + 5, i + 5, i + 1, i + 6];
                if side < 0. {
                    cell.reverse();
                }
                indices.extend(cell);
            }
        }
        let plain = |_| ([127, 164, 255, 255], [0; 3]);
        let gradient = |x: f32| ([(x * 600.).round() as u8, 164, 255, 255], [0; 3]);
        let plan = Plan::new(&indices, &vertices, &uv, |[x, _]| gradient(x.min(1. - x))).unwrap();
        let lit_pair = |offset: [u8; 3], patterned: bool, mirrored: bool| {
            Plan::new(&indices, &vertices, &uv, |[x, _]| {
                let t = if x < 0.5 {
                    x
                } else if mirrored {
                    1. - x
                } else {
                    x - 0.6
                };
                let light = if patterned {
                    (t * 400.).round() as u8
                } else {
                    0
                };
                (
                    plain([x, 0.]).0,
                    offset.map(|v| light + if x > 0.5 { v } else { 0 }),
                )
            })
        };
        assert!(lit_pair([10; 3], true, true).is_some());
        assert!(lit_pair([10; 3], false, true).is_none());
        assert!(lit_pair([10; 3], true, false).is_none());
        assert!(lit_pair([32; 3], true, true).is_none());
        assert!(lit_pair([20, 8, 8], true, true).is_none());
        // Both charts have the same mean. Only mirrored gradients match.
        assert!(
            Plan::new(&indices, &vertices, &uv, |[x, _]| {
                gradient(if x > 0.5 { x - 0.6 } else { x })
            })
            .is_none()
        );
        // These planar sheets have equal area. The stable area sort takes
        // the last chart as the representative, with its original winding.
        assert_eq!(plan.outer_faces(&vertices, 8).unwrap(), &indices[24..]);
        assert!(plan.outer_faces(&vertices, 7).is_none());
        for (i, p) in uv.iter().enumerate().take(10) {
            assert_eq!(plan.packed(i), plan.packed(i + 10));
            let source = plan.source(plan.packed(i));
            assert!((source[0] - (1. - p[0])).abs() < EPS);
            assert!((source[1] - p[1]).abs() < EPS);
        }
        let reduced = plan.reduce(12).unwrap();
        assert_eq!(reduced.len(), 12 * 3);
        assert_eq!(reduced.iter().filter(|&&i| i < 10).count(), 18);
        assert!(plan.reduce(1).is_none());
        assert!(
            Plan::new(&indices, &vertices, &uv, |p| if p[0] > 0.5 {
                ([127, 164, 255, 0], [0; 3])
            } else {
                plain(p)
            })
            .is_none()
        );
        assert!(
            Plan::new(&indices, &vertices, &uv, |p| if p[0] > 0.5 {
                ([0, 0, 0, 255], [0; 3])
            } else {
                plain(p)
            })
            .is_none()
        );
        assert!(
            Plan::new(&indices, &vertices, &uv, |p| {
                (plain(p).0, if p[0] > 0.5 { [255, 0, 0] } else { [0; 3] })
            })
            .is_none()
        );
        vertices[10][5] = 1.;
        assert!(plan.outer_faces(&vertices, 8).is_none());
        assert!(Plan::new(&indices, &vertices, &uv, plain).is_none());
        vertices[10][5] = -1.;
        vertices[10][2] = -0.5;
        assert!(Plan::new(&indices, &vertices, &uv, plain).is_none());
    }
}

impl Plan {
    /// Collapse each matched sheet to its outer grid. Use the existing
    /// geometric correspondence, including split UVs. Never drop faces on
    /// a rim that has visible texture area, or on unoriented surfaces.
    pub(super) fn outer_faces(&self, bind: &[[f32; 6]], budget: usize) -> Option<Vec<u32>> {
        if bind.len() != self.packed.len() || budget == 0 || self.pairs.is_empty() {
            return None;
        }
        let mut sides = vec![0u8; bind.len()];
        for &(outer, inner) in &self.pairs {
            let (a, b) = (outer as usize, inner as usize);
            let x = bind.get(a)?;
            let y = bind.get(b)?;
            let gap = Vec3::from_slice(x) - Vec3::from_slice(y);
            if gap.dot(Vec3::from_slice(&x[3..])) <= 0. || gap.dot(Vec3::from_slice(&y[3..])) >= 0.
            {
                return None;
            }
            sides[a] = 1;
            sides[b] = 2;
        }
        let mut exterior = Vec::new();
        for tri in self.indices.chunks_exact(3) {
            let [a, b, c] = [tri[0], tri[1], tri[2]].map(|i| i as usize);
            match (sides[a], sides[b], sides[c]) {
                (1, 1, 1) => exterior.extend_from_slice(tri),
                (2, 2, 2) => {}
                (0, 0, 0) => {
                    let [u, v, w] = [a, b, c].map(|i| Vec2::from_array(self.packed[i]));
                    if (v - u).perp_dot(w - u).abs() > EPS {
                        return None;
                    }
                }
                _ => return None,
            }
        }
        if exterior.is_empty() || exterior.len() / 3 > budget {
            return None;
        }
        Some(exterior)
    }
}

/// A ray sees two equal opacity samples on the original shell. Preserve
/// their combined straight-alpha transmission on the surviving sheet.
/// Apply exactly once to encoded texels, including the atlas gutters.
pub(super) fn sheet_alpha(alpha: u8) -> u8 {
    let transmission = 255 - u32::from(alpha);
    (255 - (transmission * transmission + 127) / 255) as u8
}

#[test]
fn single_sheet_preserves_combined_transmission() {
    for alpha in 0..=255u8 {
        let t = 1. - f64::from(alpha) / 255.;
        assert_eq!(sheet_alpha(alpha), ((1. - t * t) * 255.).round() as u8);
    }
}
