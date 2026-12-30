//! Conservative shape test for a single round, thin-walled vessel.
//! The caller checks material eligibility for clear mapped walls and
//! uniformly tinted volumes separately. Both require a dedicated tile.
//! Never classify a material purely from the shape of the object.
use super::Part;
use base64::prelude::*;
use glam::{Mat3, Vec3};
use std::collections::BTreeMap;

pub(super) enum Wall {
    Clear(f32),
    Tinted { alpha: u8, metal: u8 },
}

struct Vessel {
    center: Vec3,
    opening: Vec3,
    /// Axial distance from the open rim to the first hit on the central ray,
    /// divided by the full height including any foot.
    floor_depth: f32,
    /// Same order and length as Part::uv, including split seam vertices.
    vertices: Vec<Vertex>,
}

struct Vertex {
    position: Vec3,
    /// Full-height fraction, zero at the open rim and one at the foot.
    depth: f32,
    /// Normal dot the outward radial direction, or zero on the axis.
    radial: f32,
    /// Normal dot the direction from the middle of the vessel to this point.
    center_dot: f32,
    /// Inward-facing wall or upward-facing cavity floor.
    inner: bool,
    /// Signed axial clearance in full-height units. Negative below the floor.
    to_floor: f32,
}

const MAX_VERTICES: usize = 32768;
const SPOKES: usize = 24;
// Shared across the atlas. Charge one per ray/face or box pair, plus
// 32 for a close pair requiring detailed separating-axis tests.
const WALL_WORK: usize = 2_000_000;

impl Vertex {
    fn exterior(&self, floor: f32) -> bool {
        self.radial > 0.75 && self.center_dot > 0. && self.to_floor > floor * 0.125 - 0.05
    }
}

use super::packed_vector;
fn classify(part: &Part) -> Option<(Vessel, Vec<u8>)> {
    let [pose] = part.poses.as_slice() else {
        return None;
    };
    let [indices] = part.levels.as_slice() else {
        return None;
    };
    let count = part.uv.len();
    if part.double_sided
        || !(32..=MAX_VERTICES).contains(&count)
        || pose.len() != count * 16
        || indices.len() > 6 * count
        || !indices.len().is_multiple_of(3)
    {
        return None;
    }
    let bytes = BASE64_STANDARD.decode(pose).ok()?;
    if bytes.len() != count * 12 {
        return None;
    }
    let mut points = Vec::with_capacity(count);
    let mut normals = Vec::with_capacity(count);
    for b in bytes.chunks_exact(12) {
        points.push(packed_vector(b));
        normals.push(packed_vector(&b[6..]).try_normalize()?);
    }
    Some((detect(&points, &normals, indices)?, bytes))
}

// Weld exact packed positions only. Require a connected, consistently
// oriented closed shell of genus zero. This also rejects open pipes, multiple
// adjacent shells and coincident inverted sheets even if their silhouettes fit.
fn symmetry(points: &[Vec3], indices: &[u32]) -> Option<(Vec3, Vec3)> {
    let mut used = vec![false; points.len()];
    for &index in indices {
        *used.get_mut(index as usize)? = true;
    }
    if used.contains(&false) {
        return None;
    }
    let mut welded = BTreeMap::new();
    let mut unique = Vec::new();
    let mut ids = Vec::with_capacity(points.len());
    for &p in points {
        let id = *welded
            .entry(p.to_array().map(f32::to_bits))
            .or_insert_with(|| {
                unique.push(p);
                unique.len() - 1
            });
        ids.push(id);
    }
    let faces = indices.len() / 3;
    if unique.len() * 2 != faces + 4 {
        return None;
    }
    let mut edges = BTreeMap::new();
    let mut triangles = Vec::with_capacity(faces);
    for (i, t) in indices.chunks_exact(3).enumerate() {
        let a = ids[t[0] as usize];
        let b = ids[t[1] as usize];
        let c = ids[t[2] as usize];
        let ring = [(a, b), (b, c), (c, a)];
        for edge in ring {
            if edge.0 == edge.1 || edges.insert(edge, i).is_some() {
                return None;
            }
        }
        triangles.push(ring);
    }
    let mut seen = vec![false; faces];
    let mut pending = vec![0];
    seen[0] = true;
    while let Some(i) = pending.pop() {
        for &(a, b) in &triangles[i] {
            let &j = edges.get(&(b, a))?;
            if !seen[j] {
                seen[j] = true;
                pending.push(j);
            }
        }
    }
    if seen.contains(&false) {
        return None;
    }

    // Principal axis from distinct positions, avoiding UV seam bias.
    let center = unique.iter().copied().sum::<Vec3>() / unique.len() as f32;
    let mut cov = Mat3::ZERO;
    for p in unique {
        let v = p - center;
        cov += Mat3::from_cols(v * v.x, v * v.y, v * v.z);
    }
    let mut axis = [cov.x_axis, cov.y_axis, cov.z_axis]
        .into_iter()
        .max_by(|a, b| a.length_squared().total_cmp(&b.length_squared()))?
        .try_normalize()?;
    for _ in 0..12 {
        axis = (cov * axis).try_normalize()?;
    }
    let trace = cov.x_axis.x + cov.y_axis.y + cov.z_axis.z;
    (axis.dot(cov * axis) > 0.60 * trace).then_some((center, axis))
}

struct Face {
    a: Vec3,
    ab: Vec3,
    ac: Vec3,
    normal: Vec3,
    low: f32,
    high: f32,
}

impl Face {
    fn new([a, b, c]: [Vec3; 3]) -> Option<Self> {
        let ab = b - a;
        let ac = c - a;
        Some(Self {
            a,
            ab,
            ac,
            normal: ab.cross(ac).try_normalize()?,
            low: a.z.min(b.z).min(c.z),
            high: a.z.max(b.z).max(c.z),
        })
    }

    // Signed intersection with a line. Include shared edges and reconcile
    // coincident hits below, so rays through a seam cannot open a hole.
    fn hit(&self, origin: Vec3, dir: Vec3) -> Option<f32> {
        if self.normal.dot(dir).abs() < 1e-6 {
            return None;
        }
        let p = dir.cross(self.ac);
        let inv = self.ab.dot(p).recip();
        let delta = origin - self.a;
        let u = delta.dot(p) * inv;
        let q = delta.cross(self.ab);
        let v = dir.dot(q) * inv;
        (u >= -1e-5 && v >= -1e-5 && u + v <= 1.00001).then(|| self.ac.dot(q) * inv)
    }
}

// Probe a horizontal cross section. Every spoke must enter and leave through
// one pair of nearby concentric boundaries with opposing normals. Separate
// checks on both radii reject ellipses, rectangles and offset cavities.
fn paired(faces: &[Face], z: f32, dirs: &[Vec3; SPOKES], height: f32) -> bool {
    let mut hits = [[None::<(f32, Vec3)>; 2]; SPOKES];
    for face in faces {
        if z < face.low || z > face.high {
            continue;
        }
        for (&dir, row) in dirs.iter().zip(&mut hits) {
            let Some(r) = face.hit(Vec3::Z * z, dir) else {
                continue;
            };
            if r <= 0. {
                continue;
            }
            let facing = dir.dot(face.normal);
            if facing.abs() < 0.85 {
                return false;
            }
            let slot = &mut row[usize::from(facing > 0.)];
            if slot.is_some_and(|(s, _)| (s - r).abs() > 1e-4 * height) {
                return false;
            }
            *slot = Some((r, face.normal));
        }
    }
    let mut low = [f32::INFINITY; 2];
    let mut high = [0.0_f32; 2];
    for row in hits {
        let [Some((inside, n)), Some((outside, m))] = row else {
            return false;
        };
        if !(0.85..=0.997).contains(&(inside / outside))
            || !(0.1..=0.5).contains(&(outside / height))
            || n.dot(m) > -0.95
        {
            return false;
        }
        for (k, r) in [inside, outside].into_iter().enumerate() {
            low[k] = low[k].min(r);
            high[k] = high[k].max(r);
        }
    }
    (0..2).all(|k| high[k] <= low[k] * 1.07)
}

fn detect(points: &[Vec3], normals: &[Vec3], indices: &[u32]) -> Option<Vessel> {
    let (center, axis) = symmetry(points, indices)?;
    let (x, y) = axis.any_orthonormal_pair();
    let frame = Mat3::from_cols(x, y, axis).transpose();
    let local: Vec<_> = points.iter().map(|&p| frame * (p - center)).collect();
    let low = local.iter().map(|p| p.z).fold(f32::INFINITY, f32::min);
    let high = local.iter().map(|p| p.z).fold(f32::NEG_INFINITY, f32::max);
    let height = high - low;
    if !height.is_finite() || height <= 0. {
        return None;
    }
    let mut faces = Vec::with_capacity(indices.len() / 3);
    let mut first = f32::INFINITY;
    let mut last = f32::NEG_INFINITY;
    for t in indices.chunks_exact(3) {
        let f = Face::new([
            local[t[0] as usize],
            local[t[1] as usize],
            local[t[2] as usize],
        ])?;
        if let Some(z) = f.hit(Vec3::ZERO, Vec3::Z) {
            first = first.min(z);
            last = last.max(z);
        }
        faces.push(f);
    }
    if first >= last || first < low - height * 1e-4 || last > high + height * 1e-4 {
        return None;
    }
    // One deep opening and a closed base. Infer the mouth independently of
    // model orientation and of how densely the foot was tessellated.
    let upper = (high - last) / height;
    let lower = (first - low) / height;
    let floor_depth = upper.max(lower);
    if !(0.35..0.995).contains(&floor_depth) || upper.min(lower) > 0.15 {
        return None;
    }
    let direction = if upper > lower { 1. } else { -1. };
    let rim = if upper > lower { high } else { low };
    let dirs = std::array::from_fn(|i| {
        let angle = (i as f32 + 0.5) * std::f32::consts::TAU / SPOKES as f32;
        Vec3::new(angle.cos(), angle.sin(), 0.)
    });
    // Stop before the curved transition to the floor.
    for i in 1..=7 {
        let level = rim - direction * height * floor_depth * (i as f32 / 10.);
        if !paired(&faces, level, &dirs, height) {
            return None;
        }
    }
    let vertices = local
        .into_iter()
        .zip(normals)
        .zip(points)
        .map(|((p, &n), &position)| {
            let n = frame * n;
            let depth = (rim - p.z) * direction / height;
            let to_floor = floor_depth - depth;
            let radial = Vec3::new(p.x, p.y, 0.).normalize_or_zero().dot(n);
            let center_dot = (p - Vec3::Z * (0.5 * (low + high)))
                .normalize_or_zero()
                .dot(n);
            let inner =
                to_floor >= -0.01 && (radial < -0.15 || (radial <= 0.15 && n.z * direction > 0.8));
            Vertex {
                position,
                depth,
                radial,
                center_dot,
                inner,
                to_floor,
            }
        })
        .collect();
    Some(Vessel {
        center,
        opening: axis * direction,
        floor_depth,
        vertices,
    })
}

// Prove separation by a face, an in-plane edge normal or a pair of edges.
// Only shared corners on that plane may touch. A missed separating axis
// conservatively rejects the edit. Use doubles on the packed integer points.
fn separated(a: [Vec3; 3], b: [Vec3; 3]) -> bool {
    let a = a.map(|p| p.as_dvec3());
    let b = b.map(|p| p.as_dvec3());
    let n = (a[1] - a[0]).cross(a[2] - a[0]);
    let outside = |axis: glam::DVec3, plane: &[glam::DVec3]| {
        let margin = 1e-4 * axis.length();
        b.iter()
            .all(|&p| plane.contains(&p) || axis.dot(p - plane[0]) > margin)
    };
    outside(n, &a)
        || outside(-n, &a)
        || (0..3).any(|i| {
            let edge = [a[i], a[(i + 1) % 3]];
            let tangent = edge[1] - edge[0];
            outside(tangent.cross(n), &edge)
                || (0..3).any(|j| {
                    let axis = tangent.cross(b[(j + 1) % 3] - b[j]);
                    let margin = 1e-4 * axis.length();
                    let upper = axis.dot(a[(i + 2) % 3] - edge[0]);
                    let projections = b.map(|p| axis.dot(p - edge[0]));
                    projections.iter().all(|&d| d > upper.max(0.) + margin)
                        || projections.iter().all(|&d| d < upper.min(0.) - margin)
                })
        })
}

fn safe_wall(vessel: &Vessel, points: &[Vec3], indices: &[u32], work: &mut usize) -> Option<()> {
    // Both directions matter: do not split an existing UV seam or weld two
    // formerly distinct points together after packing.
    let mut forward = BTreeMap::new();
    let mut reverse = BTreeMap::new();
    for (v, &q) in vessel.vertices.iter().zip(points) {
        let p = v.position.as_ivec3().to_array();
        let q = q.as_ivec3().to_array();
        if forward.insert(p, q).is_some_and(|r| r != q)
            || reverse.insert(q, p).is_some_and(|r| r != p)
        {
            return None;
        }
    }
    let mut faces = Vec::new();
    for t in indices.chunks_exact(3) {
        let ids = [t[0], t[1], t[2]].map(|i| i as usize);
        let old = ids.map(|i| vessel.vertices[i].position);
        let new = ids.map(|i| points[i]);
        let normal = |[a, b, c]: [Vec3; 3]| (b - a).as_dvec3().cross((c - a).as_dvec3());
        if old != new && normal(old).dot(normal(new)) <= 0. {
            return None;
        }
        let [a, b, c] = new;
        faces.push((new, a.min(b).min(c), a.max(b).max(c), old != new));
    }
    for (i, &(a, lo, hi, moved)) in faces.iter().enumerate() {
        if !moved {
            continue;
        }
        *work = work.checked_sub(faces.len())?;
        for (j, &(b, low, high, changed)) in faces.iter().enumerate() {
            if (changed && j <= i) || lo.cmpgt(high).any() || low.cmpgt(hi).any() {
                continue;
            }
            *work = work.checked_sub(32)?;
            if !separated(a, b) && !separated(b, a) {
                return None;
            }
        }
    }
    Some(())
}

// Keep the exterior reflection in place. Move the darker second interface
// closer to it to reduce the clear fringe at grazing angles. Measure each
// gap independently and leave more of the original thickness at the lip.
fn wall_positions(vessel: &Vessel, indices: &[u32], work: &mut usize) -> Option<Vec<Vec3>> {
    let floor = vessel.floor_depth;
    let vertices = &vessel.vertices;
    if floor > 0.9
        || !vertices
            .iter()
            .any(|v| v.inner && v.depth > 0.1 && v.depth < 0.7 * floor)
    {
        return None;
    }
    let mut exterior = Vec::new();
    for t in indices.chunks_exact(3) {
        let corners = [t[0], t[1], t[2]].map(|i| &vertices[i as usize]);
        if corners.iter().all(|v| v.exterior(floor)) {
            exterior.push(Face::new(corners.map(|v| v.position))?);
        }
    }
    let mut points = Vec::with_capacity(vertices.len());
    for v in vertices {
        let p = v.position;
        if !v.inner || v.depth >= 0.7 * floor {
            points.push(p);
            continue;
        }
        if v.radial > -0.75 {
            return None;
        }
        *work = work.checked_sub(exterior.len())?;
        let offset = p - vessel.center;
        let radial = offset - vessel.opening * offset.dot(vessel.opening);
        let dir = radial.try_normalize()?;
        // Bias only the probe slightly below the rim to avoid edge misses.
        let probe = (dir - vessel.opening * 0.01).normalize();
        let mut gap = None::<f32>;
        for face in &exterior {
            let Some(d) = face.hit(p, probe) else {
                continue;
            };
            if d <= 0. {
                continue;
            }
            if face.normal.dot(dir) < 0.75 || gap.is_some_and(|g| (g - d).abs() > 0.5) {
                return None;
            }
            gap = Some(d);
        }
        let gap = gap?;
        // Retain at least two packed units before rounding, even where
        // the second boundary moves by the full 80 percent.
        if gap < 10. || gap > radial.length() * 0.125 {
            return None;
        }
        let shift = gap * 0.8 * (0.5 + 0.5 * (v.depth / 0.1).clamp(0., 1.));
        let q = (p + dir * shift).round();
        if !q.is_finite() || q.abs().max_element() > i16::MAX as f32 {
            return None;
        }
        points.push(q);
    }
    safe_wall(vessel, &points, indices, work)?;
    Some(points)
}

// The outer surface carries the interface reflection. The inner surface
// approximates the darker return after crossing both walls. This is a
// view-independent tint and coverage gradient, not ray-traced refraction.
fn response(u: f32, depth: f32, floor: f32, throughput: f32) -> [u8; 10] {
    let loss = 1. - throughput;
    let f0 = loss / (1. + throughput);
    let tint = 1.055 * loss.powf(1. / 2.4) - 0.055;
    let side = floor * 0.875;
    let ramp = |x: f32, start: f32, end: f32| ((x - start) / (end - start)).clamp(0., 1.);
    let fade = ramp(depth / side, 0.04, 1. / 3.);
    let rim = loss.sqrt() + f0;
    let (wall, coverage) = if u < 0.3 {
        (1. - fade * (1. - tint), rim + fade * (1. - rim))
    } else if u > 0.7 {
        // A ray crossing a hollow shell encounters four interfaces.
        // Spread the specular coverage across those surfaces.
        (1., f0 * 0.25)
    } else {
        (1., rim)
    };
    // Blend the curved floor into the stem, then feather out at the foot.
    let stem = ramp(depth, floor - 0.02, floor + 0.02);
    let end = ramp(depth, floor + (1. - floor) * 0.65, 1.);
    // At the stem the return still crosses both interfaces and the
    // surrounding wall. The thin edge of the foot sees almost no loss.
    let solid = 1. - loss * (2. - 0.5 * stem - 1.5 * end);
    let foot = ramp(depth, side - 0.02, side + 0.06);
    let byte = |x: f32| (255. * x).round() as u8;
    let mut return_light = wall + (solid - wall) * foot;
    let mut alpha = coverage + (1. - stem * loss - coverage) * foot;
    let mut roughness = 0.;
    // For a deep solid base, distinguish the upward cavity floor from
    // the exterior shoulder. Light returning from below crosses more glass
    // than light from the inner floor. The flared end has a thinner edge.
    if floor <= 0.9 {
        let shoulder =
            ramp(depth, side - 0.02, side + 0.03) * (1. - ramp(depth, floor - 0.04, floor + 0.01));
        let disk = ramp((depth - floor) / (1. - floor), 0.60, 0.80);
        let adjustment = if u < 0.3 { 2. } else { -5. };
        return_light += loss * (adjustment * shoulder + 0.5 * disk);

        if u < 0.3 {
            // Keep the extra return inside the cavity. Brightening the
            // solid base also lights the underside through the glass.
            let cavity = depth / floor;
            let bounce = loss.min(0.08);
            // Near the opening more light escapes instead of returning
            // through the wall. Keep the specular interface intact while
            // reducing coverage and broadening the reflection at the lip.
            let aperture = (1. - depth / (floor * 0.30)).clamp(0., 1.);
            alpha -= loss * 2. * aperture;
            alpha += (1. - alpha) * ramp(depth / side, 0.04, 0.28) * 0.5;
            roughness = loss.sqrt() * aperture;

            // Deeper inside, opposing walls contribute a second return.
            // Cross-fade it into the bowl and then the solid shoulder.
            let escape = 1. - ramp(cavity, 0.12, 0.30);
            let opposite = ramp(cavity, 0.26, 0.34) * (1. - ramp(cavity, 0.45, 0.60));
            let bowl = ramp(cavity, 0.47, 0.62);
            let wall_weight = 1. - ramp(depth, side - 0.05, side);
            return_light += bounce * wall_weight * (1.5 * opposite + bowl - 2.25 * escape);
        }
    }
    let c = byte(return_light);
    [c, c, c, byte(alpha), 128, 128, 255, 255, byte(roughness), 0]
}

pub(super) fn apply(stage: &mut super::Stage, parts: &mut [Part], atlas: &mut [u8]) -> bool {
    let size = stage.size;
    if !(128..=512).contains(&size)
        || stage.tiles.len() > 16
        || parts.len() > 64
        || atlas.len() != size * size * 10
    {
        return false;
    }
    let mut changed = false;
    let mut wall_work = WALL_WORK;
    for (id, tile) in stage.tiles.iter().enumerate() {
        let Some(wall) = &tile.wall else {
            continue;
        };
        let [x, y, w] = tile.rect;
        let h = tile.fit_height.unwrap_or(w);
        if w < 24 || h < 24 || x < 2 || y < 2 || x + w + 2 > size || y + h + 2 > size {
            continue;
        }
        // Atlas deduplication can give several materials a single rectangle.
        if stage.tiles.iter().enumerate().any(|(i, t)| {
            let [a, b, width] = t.rect;
            let height = t.fit_height.unwrap_or(width);
            id != i && a < x + w + 4 && x < a + width + 4 && b < y + h + 4 && y < b + height + 4
        }) {
            continue;
        }
        let mut users = parts.iter_mut().filter(|p| p.material == id);
        let Some(part) = users.next() else {
            continue;
        };
        if users.next().is_some() {
            continue;
        }
        let Some((vessel, mut bytes)) = classify(part) else {
            continue;
        };
        let floor = vessel.floor_depth;
        let throughput = match *wall {
            Wall::Clear(throughput) => throughput,
            Wall::Tinted { alpha, metal } => {
                // A deep solid foot would dominate a uniform coverage change.
                // Leave geometry, normals and UVs intact.
                if floor < 0.75 {
                    continue;
                }
                // The two lobes share one tint. Reduce the neutral return
                // where both lobes contribute, keeping the channel differences
                // and either pure endpoint intact.
                let start = (y * size + x) * 10;
                let decode = super::direct::decode_table();
                let tint =
                    Vec3::from_array(std::array::from_fn(|k| decode[atlas[start + k] as usize]));
                let m = f32::from(metal) / 255.;
                let neutral = tint.min_element() * m * (1. - m);
                let rgb = tint
                    .to_array()
                    .map(|c| (crate::srgb(c - neutral) * 255.).round() as u8);
                for j in y - 2..y + h + 2 {
                    for i in x - 2..x + w + 2 {
                        let offset = (j * size + i) * 10;
                        atlas[offset..offset + 3].copy_from_slice(&rgb);
                        atlas[offset + 3] = alpha;
                        atlas[offset + 7] = metal;
                    }
                }
                stage.issues.push(serde_json::json!({
                    "code":"hollow_glass_proxy","material":tile.name,
                    "thickness":"uniform","interface_alpha":alpha,
                    "interface_metalness":metal
                }));
                changed = true;
                continue;
            }
        };
        let mut issue = serde_json::json!({"code":"hollow_glass_proxy","material":tile.name,"thickness":"geometry"});
        if floor <= 0.9 {
            if let Some(points) = wall_positions(&vessel, &part.levels[0], &mut wall_work) {
                issue["inner_wall_shift"] = true.into();
                for (record, point) in bytes.chunks_exact_mut(12).zip(points) {
                    for (dst, channel) in record[..6].chunks_exact_mut(2).zip(point.to_array()) {
                        dst.copy_from_slice(&(channel as i16).to_le_bytes());
                    }
                }
            }
            for (record, v) in bytes.chunks_exact_mut(12).zip(&vessel.vertices) {
                let bias = if v.inner && v.depth < 0.5 * floor {
                    // Bias the inward reflection toward the visible opening,
                    // fading to the authored normal halfway down the wall.
                    0.2 * (1. - v.depth / (0.5 * floor))
                } else if v.depth > floor {
                    // The second reflection off the base faces away from the opening.
                    -0.8 * ((v.depth - floor) / (0.75 * (1. - floor))).clamp(0., 1.)
                } else {
                    continue;
                };
                let packed = packed_vector(&record[6..]);
                let n = if bias > 0. {
                    packed.normalize()
                } else {
                    packed / 32767.
                };
                let Some(bent) = (n + vessel.opening * bias).try_normalize() else {
                    continue;
                };
                for (bytes, channel) in record[6..].chunks_exact_mut(2).zip(bent.to_array()) {
                    bytes.copy_from_slice(&((channel * 32767.).round() as i16).to_le_bytes());
                }
            }
            part.poses[0] = BASE64_STANDARD.encode(bytes);
        }
        for (uv, v) in part.uv.iter_mut().zip(vessel.vertices) {
            let t = if v.inner {
                0.08
            } else if v.exterior(floor) {
                0.92
            } else {
                0.55
            };
            // Retain tangential UV variation within each constant-width strip.
            let t = t + ((uv[0] * size as f32 - x as f32) / w as f32 - 0.5).clamp(-0.5, 0.5) * 0.06;
            *uv = [
                (x as f32 + t * w as f32) / size as f32,
                (y as f32 + v.depth * h as f32) / size as f32,
            ];
        }
        for j in y - 2..y + h + 2 {
            let depth = (j as f32 + 0.5 - y as f32) / h as f32;
            for i in x - 2..x + w + 2 {
                let u = (i as f32 + 0.5 - x as f32) / w as f32;
                let start = (j * size + i) * 10;
                atlas[start..start + 10].copy_from_slice(&response(u, depth, floor, throughput));
            }
        }
        stage.issues.push(issue);
        changed = true;
    }
    changed
}

#[cfg(test)]
mod tests {
    use super::*;
    const SIDES: usize = 32;
    const FLOOR: f32 = -0.875;
    type Row = [f32; 6];

    // Sweep an actual closed profile. The caps share the boundary rings,
    // just as welded geometry will after deduplicating chart seams.
    fn sweep(inner: Option<f32>) -> (Vec<Row>, Vec<u32>) {
        profile(inner, FLOOR, false)
    }

    fn profile(inner: Option<f32>, floor: f32, segmented: bool) -> (Vec<Row>, Vec<u32>) {
        let mut rows = Vec::new();
        let mut faces = Vec::new();
        let mut rings = vec![(0.5, -1., 1.), (0.5, 1., 1.)];
        if segmented {
            // Give the probes a complete exterior band above the foot.
            // A single face spanning the base is deliberately ineligible.
            rings.insert(1, (0.5, 0., 1.));
        }
        if let Some(r) = inner {
            rings.push((r, 1., -1.));
            if segmented {
                rings.push((r, 0.25, -1.));
            }
            rings.push((r, floor, -1.));
        }
        let count = rings.len();
        for (r, h, side) in rings {
            for i in 0..SIDES {
                let angle = std::f32::consts::TAU * i as f32 / SIDES as f32;
                let (s, c) = angle.sin_cos();
                rows.push([r * c, r * s, h, c * side, s * side, 0.]);
            }
        }
        let bottom = rows.len() as u32;
        rows.push([0., 0., -1., 0., 0., -1.]);
        rows.push([0., 0., if inner.is_some() { floor } else { 1. }, 0., 0., 1.]);
        for i in 0..SIDES {
            let j = (i + 1) % SIDES;
            let at = |ring: usize, k: usize| (ring * SIDES + k) as u32;
            for k in 1..count {
                let (a, b, c, d) = (at(k - 1, i), at(k - 1, j), at(k, j), at(k, i));
                faces.extend([a, b, c, a, c, d]);
            }
            faces.extend([
                bottom,
                at(0, j),
                at(0, i),
                bottom + 1,
                at(count - 1, i),
                at(count - 1, j),
            ]);
        }
        (rows, faces)
    }

    fn packed(rows: &[Row], indices: Vec<u32>) -> Part {
        Part {
            mesh_collider: false,
            self_distance: None,
            skin: None,
            cloth: None,
            name: String::new(),
            double_sided: false,
            material: 0,
            ranges: vec![],
            uv: vec![[0.; 2]; rows.len()],
            levels: vec![indices],
            poses: vec![super::super::pack_rows(rows.iter())],
            keys: vec![1],
        }
    }

    #[test]
    fn wall_shift_respects_rim_seams_and_work_limit() {
        let (mut rows, mut indices) = profile(Some(0.475), -0.5, true);
        let rim = 3 * SIDES;
        let mid = 4 * SIDES;
        let seam = rows.len();
        *indices.iter_mut().find(|i| **i == mid as u32).unwrap() = seam as u32;
        rows.push(rows[mid]);
        let (vessel, _) = classify(&packed(&rows, indices.clone())).unwrap();
        let mut work = WALL_WORK;
        let shifted = wall_positions(&vessel, &indices, &mut work).unwrap();
        let original = |i: usize| vessel.vertices[i].position;
        let gap = original(2 * SIDES).x - original(rim).x;
        assert!((shifted[rim].x - original(rim).x - gap * 0.4).abs() <= 1.);
        assert!((shifted[mid].x - original(mid).x - gap * 0.8).abs() <= 1.);
        assert_eq!(shifted[mid], shifted[seam]);
        for i in [0, SIDES, 2 * SIDES, 5 * SIDES, 6 * SIDES] {
            assert_eq!(shifted[i], original(i));
        }
        assert!(work < WALL_WORK);
        let mut limited = WALL_WORK - work - 1;
        assert!(wall_positions(&vessel, &indices, &mut limited).is_none());
    }

    #[test]
    fn wall_edit_rejects_merges_inversions_and_crossings() {
        let (rows, indices) = profile(Some(0.475), -0.5, true);
        let (vessel, _) = classify(&packed(&rows, indices.clone())).unwrap();
        let mut work = WALL_WORK;
        let mut points: Vec<_> = vessel.vertices.iter().map(|v| v.position).collect();
        points[3 * SIDES] = points[2 * SIDES];
        assert!(safe_wall(&vessel, &points, &indices, &mut work).is_none());
        points[3 * SIDES] = vessel.vertices[3 * SIDES].position;
        points.swap(3 * SIDES, 3 * SIDES + 1);
        assert!(safe_wall(&vessel, &points, &indices, &mut work).is_none());
        points.swap(3 * SIDES, 3 * SIDES + 1);
        // The middle ring can pierce the outside without flipping its faces.
        points[4 * SIDES].x = points[SIDES].x + 4.;
        assert!(safe_wall(&vessel, &points, &indices, &mut work).is_none());
    }

    #[test]
    fn wall_edit_requires_a_deep_segmented_narrow_wall() {
        for (r, floor, segmented) in [
            (0.475, FLOOR, true),
            (0.475, -0.5, false),
            (0.43, -0.5, true),
        ] {
            let (rows, indices) = profile(Some(r), floor, segmented);
            let (vessel, _) = classify(&packed(&rows, indices.clone())).unwrap();
            let mut work = WALL_WORK;
            assert!(wall_positions(&vessel, &indices, &mut work).is_none());
        }
    }

    fn stage() -> super::super::Stage {
        serde_json::from_value(serde_json::json!({
            "size":128, "tiles":[{"name":"clear","rect":[2,2,60],"double_sided":false}],
            "objects":[], "issues":[], "center":[0,0,0], "scale":1,
            "times":[0], "fps":24, "bones":null, "particles":[], "clips":[]
        }))
        .unwrap()
    }

    #[test]
    fn deep_base_balances_the_inner_return_by_cavity_depth() {
        let throughput = 12. / 13.;
        for floor in [0.5, 0.75, 0.9] {
            let inner = |fraction: f32| response(0.08, fraction * floor, floor, throughput);
            let lip = inner(0.);
            assert!((209..=212).contains(&lip[0]));
            assert_eq!(lip[7], 255);
            assert_eq!(lip[8], 71);
            assert_eq!(lip[3], 42);
            assert_eq!(response(0.92, 0., floor, throughput)[0], 255);
            let middle = inner(0.4);
            let bowl = inner(0.7);
            assert!(middle[0] > bowl[0]);
            assert!(bowl[0] > response(0.08, 0.5, 0.95, throughput)[0]);
            assert_eq!(&middle[3..], &bowl[3..]);
            // The solid stem keeps its own interface response.
            let stem = response(0.55, floor + 0.04, floor, throughput);
            assert!((224..=227).contains(&stem[0]));
        }
        assert_eq!(response(0.08, 0., 0.95, throughput)[0], 255);
    }

    #[test]
    fn tinted_wall_requires_a_dedicated_deep_cavity_and_preserves_geometry() {
        let mut stage = stage();
        stage.tiles[0].wall = Some(Wall::Tinted {
            alpha: 31,
            metal: 77,
        });
        let mut pixels = vec![17; 128 * 128 * 10];
        let mut try_shape = |inner, floor, open| {
            let (rows, mut indices) = profile(inner, floor, false);
            if open {
                indices.truncate(indices.len() - 3);
            }
            let mut part = packed(&rows, indices);
            let original = part.poses.clone();
            let changed = apply(&mut stage, std::slice::from_mut(&mut part), &mut pixels);
            assert!(!part.double_sided);
            assert_eq!(original, part.poses);
            assert!(part.uv.iter().all(|&uv| uv == [0., 0.]));
            changed
        };
        assert!(!try_shape(None, FLOOR, false));
        assert!(!try_shape(Some(0.475), FLOOR, true));
        assert!(!try_shape(Some(0.475), 0., false));
        assert!(try_shape(Some(0.475), FLOOR, false));
        assert_eq!(stage.issues.len(), 1);
        assert_eq!(stage.issues[0]["interface_alpha"], 31);
        assert_eq!(stage.issues[0]["interface_metalness"], 77);
        for (i, p) in pixels.chunks_exact(10).enumerate() {
            let mut expected = [17; 10];
            if i % 128 < 64 && i / 128 < 64 {
                expected[..3].fill(14);
                expected[3] = 31;
                expected[7] = 77;
            }
            assert_eq!(p, expected);
        }
    }

    #[test]
    fn remap_needs_an_exclusive_tile_and_one_static_user() {
        let (rows, indices) = sweep(Some(0.475));
        let neighbor = stage().tiles.remove(0);
        let mut stage = stage();
        let mut parts = vec![packed(&rows, indices.clone()), packed(&rows, indices)];
        let mut pixels = vec![17; 128 * 128 * 10];
        assert!(!apply(&mut stage, &mut parts[..1], &mut pixels));
        stage.tiles[0].wall = Some(Wall::Clear(12. / 13.));
        assert!(!apply(&mut stage, &mut parts, &mut pixels));
        stage.tiles.push(neighbor);
        assert!(!apply(&mut stage, &mut parts[..1], &mut pixels));
        assert!(pixels.iter().all(|&b| b == 17));
        assert!(stage.issues.is_empty());
        assert!(parts[0].uv.iter().all(|&uv| uv == [0., 0.]));
        stage.tiles[1].rect[0] += 64;
        assert!(apply(&mut stage, &mut parts[..1], &mut pixels));
        assert_eq!(stage.issues[0]["code"], "hollow_glass_proxy");
        assert_eq!(parts[0].poses, parts[1].poses);
        assert_eq!(parts[0].levels, parts[1].levels);
        assert!(
            parts[0]
                .uv
                .iter()
                .flatten()
                .all(|&c| (2. / 128. - 1e-6..=62. / 128. + 1e-6).contains(&c))
        );
        // Zero input shifts each strip left by 0.03. Check the two rims,
        // cavity floor and solid foot in tile-local coordinates.
        for (i, u, depth) in [
            (SIDES, 0.89, 0.),
            (2 * SIDES, 0.05, 0.),
            (4 * SIDES + 1, 0.05, (1. - FLOOR) / 2.),
            (4 * SIDES, 0.52, 1.),
        ] {
            let [x, y] = parts[0].uv[i].map(|c| (c * 128. - 2.) / 60.);
            assert!((x - u).abs() < 1e-5 && (y - depth).abs() < 1e-4);
        }
        for (i, p) in pixels.chunks_exact(10).enumerate() {
            assert_eq!(p == [17; 10], i % 128 >= 64 || i / 128 >= 64);
        }
    }

    #[test]
    fn deep_base_turns_only_upper_inner_wall_toward_the_opening() {
        let (mut rows, indices) = profile(Some(0.475), -0.5, false);
        // Rotate the aperture to -X. The unsegmented wall cannot shift.
        for row in &mut rows {
            let [x, y, z, nx, ny, nz] = *row;
            *row = [-z, y, x, -nz, ny, nx];
        }
        let mut part = packed(&rows, indices);
        let before = BASE64_STANDARD.decode(&part.poses[0]).unwrap();
        let mut stage = stage();
        stage.tiles[0].wall = Some(Wall::Clear(12. / 13.));
        let mut pixels = vec![17; 128 * 128 * 10];
        assert!(apply(
            &mut stage,
            std::slice::from_mut(&mut part),
            &mut pixels
        ));
        let after = BASE64_STANDARD.decode(&part.poses[0]).unwrap();
        for (i, (orig, bent)) in before
            .chunks_exact(12)
            .zip(after.chunks_exact(12))
            .enumerate()
        {
            assert_eq!(orig[..6], bent[..6]);
            let n = |i: usize| i16::from_le_bytes([bent[i], bent[i + 1]]) as f32 / 32767.;
            assert!((Vec3::new(n(6), n(8), n(10)).length() - 1.).abs() < 0.0001);
            match i / SIDES {
                0 => assert!((n(6) - 0.8 / 1.64_f32.sqrt()).abs() < 0.0001),
                2 => assert!((n(6) + 0.2 / 1.04_f32.sqrt()).abs() < 0.0001),
                _ => assert_eq!(orig, bent),
            }
        }
    }

    #[test]
    fn tilted_vessel_with_split_chart() {
        let (mut rows, mut indices) = sweep(Some(0.475));
        // Rotate the opening to -X and translate off the origin.
        for r in &mut rows {
            let [x, y, z, nx, ny, nz] = *r;
            *r = [0.25 - z, y - 0.125, x + 0.125, -nz, ny, nx];
        }
        indices[0] = rows.len() as u32;
        rows.push(rows[0]);
        let (vessel, _) = classify(&packed(&rows, indices)).unwrap();
        assert_eq!(vessel.vertices.len(), rows.len());
        assert!((vessel.floor_depth - (1. - FLOOR) * 0.5).abs() < 0.001);
        let outer = &vessel.vertices[SIDES];
        assert!(
            !outer.inner && outer.depth < 0.001 && outer.radial > 0.99 && outer.center_dot > 0.
        );
        let inner = &vessel.vertices[2 * SIDES];
        assert!(inner.inner && inner.radial < -0.99 && inner.to_floor > 0.9);
        let floor = &vessel.vertices[4 * SIDES + 1];
        assert!(floor.inner && floor.to_floor.abs() < 0.001);
        assert!(vessel.vertices[4 * SIDES].to_floor < 0.);
        assert_eq!(
            vessel.vertices.last().unwrap().depth,
            vessel.vertices[0].depth
        );
    }

    #[test]
    fn rejects_solid_thick_oval_offset_flat_and_flared() {
        for radius in [None, Some(0.28)] {
            let (rows, indices) = sweep(radius);
            assert!(classify(&packed(&rows, indices)).is_none());
        }
        let (rows, indices) = sweep(Some(0.45));
        for mode in 0..4 {
            let mut altered = rows.clone();
            for (i, p) in altered.iter_mut().enumerate() {
                match mode {
                    0 => p[0] *= 0.65,
                    1 if (2 * SIDES..4 * SIDES).contains(&i) => p[0] += 0.043,
                    2 => p[2] *= 0.1,
                    3 if (3 * SIDES..4 * SIDES).contains(&i) => {
                        p[0] *= 0.3;
                        p[1] *= 0.3;
                    }
                    _ => {}
                }
            }
            assert!(
                classify(&packed(&altered, indices.clone())).is_none(),
                "mode {mode}"
            );
        }
    }

    #[test]
    fn rejects_disconnected_shells_even_when_euler_characteristic_is_two() {
        let (rows, mut faces) = sweep(None);
        let mut points: Vec<_> = rows.iter().map(|p| Vec3::from_slice(p)).collect();
        assert!(symmetry(&points, &faces).is_some());
        // A separate closed torus adds zero to the Euler characteristic.
        // Keep it on the same axis so the axial variance still dominates.
        let start = points.len();
        let id = |ring: usize, i: usize| (start + ring % 4 * SIDES + i % SIDES) as u32;
        for (ring, (r, z)) in [(0.5, 3.), (0.5, 4.), (0.4, 4.), (0.4, 3.)]
            .into_iter()
            .enumerate()
        {
            for i in 0..SIDES {
                let (s, c) = (std::f32::consts::TAU * i as f32 / SIDES as f32).sin_cos();
                points.push(Vec3::new(r * c, r * s, z));
                let [a, b, c, d] = [
                    id(ring, i),
                    id(ring, i + 1),
                    id(ring + 1, i + 1),
                    id(ring + 1, i),
                ];
                faces.extend([a, b, c, a, c, d]);
            }
        }
        assert_eq!(points.len() * 2, faces.len() / 3 + 4);
        assert!(symmetry(&points, &faces).is_none());
    }

    #[test]
    fn rejects_disconnected_open_and_corrupt() {
        let (mut rows, mut indices) = sweep(Some(0.475));
        let mut p = packed(&rows, indices.clone());
        p.levels[0][0] = u32::MAX;
        assert!(classify(&p).is_none());
        p.levels[0] = indices[3..].to_vec();
        assert!(classify(&p).is_none());
        p.levels[0] = indices.clone();
        p.levels[0].swap(1, 2);
        assert!(classify(&p).is_none());
        let mut flipped = indices.clone();
        for tri in flipped.chunks_exact_mut(3) {
            tri.swap(0, 1)
        }
        assert!(classify(&packed(&rows, flipped)).is_none());
        let count = rows.len() as u32;
        let (other, more) = sweep(None);
        rows.extend(other.into_iter().map(|mut p| {
            p[0] = p[0] * 0.1 + 1.;
            p
        }));
        indices.extend(more.into_iter().map(|i| i + count));
        assert!(classify(&packed(&rows, indices)).is_none());
    }
}
