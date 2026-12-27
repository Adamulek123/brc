//! Pack periodic opaque cloth in a small set of repeated tiles. Rebase a
//! whole triangle at once so the GPU interpolates through seams correctly.
use super::super::{Part, Stage};
use super::{Map, Material, Pixels, Sample, Scene, Vec2, Vec3};
use base64::prelude::*;
use serde_json::json;
use std::sync::Arc;

pub(super) fn byte(x: f32) -> u8 {
    (x * 255. + 0.5) as u8
}

pub(in crate::scene) use crate::srgb;

pub(super) fn packed_normal(sample: Option<Vec3>, strength: f32) -> Vec3 {
    sample.map_or(Vec3::new(0.5, 0.5, 1.), |rgb| {
        let v = (rgb * 2. - Vec3::ONE) * Vec3::new(strength, strength, 1.);
        v.normalize_or_zero() * 0.5 + Vec3::splat(0.5)
    })
}

pub(in crate::scene) struct Plan {
    scale: Vec2,
    samples: Arc<[Vec<[f32; 6]>]>,
    materials: Arc<[Material]>,
    images: Arc<[Option<Pixels>]>,
}
impl Plan {
    pub(in crate::scene) fn detect(scene: &Scene) -> Option<Self> {
        let [m] = scene.materials.as_ref() else {
            return None;
        };
        if scene.objects.len() != 1 {
            return None;
        }
        Some(Self {
            scale: Self::periodic_scale(m)?,
            samples: scene.samples.clone(),
            materials: scene.materials.clone(),
            images: scene.images.clone(),
        })
    }

    fn periodic_scale(m: &Material) -> Option<Vec2> {
        if m.tint.is_some()
            || m.layers.alpha_maps(m.color).any(|map| Some(map) == m.color)
            || m.layers.sheen == Vec3::ZERO
            || m.layers.transmission > 0.
            || m.layers.diffuse > 0.
            || m.layers.coat > 0.
            || m.emission != Vec3::ZERO
            || m.min.min_element() < 0.
            || m.max.max_element() > 1.
        {
            return None;
        }
        let color = m.color?;
        let matrix = color.transform?.matrix2;
        let scale = Vec2::new(matrix.x_axis.x, matrix.y_axis.y).abs();
        if matrix.x_axis.y != 0.
            || matrix.y_axis.x != 0.
            || scale.min_element() < 8.
            || scale.max_element() > 256.
            || [m.mr, m.normal]
                .into_iter()
                .flatten()
                .chain(m.layers.textures())
                .any(|map| map.transform != color.transform)
        {
            return None;
        }
        Some(scale)
    }

    pub(in crate::scene) fn apply(
        &self,
        stage: &mut Stage,
        parts: &mut [Part],
        atlas: &mut [u8],
        fit: bool,
    ) -> bool {
        let [part] = parts else { return false };
        let [tile] = stage.tiles.as_slice() else {
            return false;
        };
        let [indices] = part.levels.as_mut_slice() else {
            return false;
        };
        let [pose] = part.poses.as_mut_slice() else {
            return false;
        };
        let size = stage.size;
        if tile.strips.is_some()
            || tile.rect != [2, 2, size - 4]
            || size < 128
            || indices.len() > 600000
        {
            return false;
        }
        let Ok(bytes) = BASE64_STANDARD.decode(&*pose) else {
            return false;
        };
        let revised = if fit {
            refine(
                stage,
                &self.samples[0],
                &part.uv,
                indices,
                &bytes,
                self.scale,
            )
        } else {
            None
        };
        let adjusted = revised.is_some();
        let (uv, positions, new_indices, copies) = if let Some(result) = revised {
            stage.issues.push(json!({"code":"periodic_surface_fit"}));
            result
        } else {
            let coords: Vec<_> = part
                .uv
                .iter()
                .map(|&uv| {
                    let p = Vec2::from_array(uv);
                    let p = if fit {
                        p
                    } else {
                        (p * size as f32 - 2.) / (size - 4) as f32
                    };
                    p * self.scale
                })
                .collect();
            let Some((uv, ids, new_indices, copies)) = remap(&coords, indices) else {
                return false;
            };
            let mut positions = Vec::with_capacity(ids.len() * 12);
            for id in ids {
                positions.extend_from_slice(&bytes[id * 12..id * 12 + 12]);
            }
            (uv, positions, new_indices, copies)
        };
        part.uv = uv
            .into_iter()
            .map(|v| {
                if fit {
                    v
                } else {
                    super::super::rect_uv(v, tile.rect, tile.rect[2], size)
                }
            })
            .collect();
        *indices = new_indices;
        *pose = BASE64_STANDARD.encode(positions);
        self.repaint(atlas, size, copies, adjusted, &mut stage.issues);
        true
    }

    fn repaint(
        &self,
        atlas: &mut [u8],
        size: usize,
        copies: Vec2,
        adjusted: bool,
        issues: &mut Vec<serde_json::Value>,
    ) {
        let m = &self.materials[0];
        let image = |id: Option<Map>| id.map(|map| Sample::new(map, &self.images, &[]));
        let color = image(m.color).unwrap();
        let mr = image(m.mr);
        let ao =
            image(m.ao.filter(|map| map.transform == m.color.unwrap().transform && !m.ignored_ao));
        let normal = image(m.normal);
        let decode = super::decode_table();
        for (i, p) in atlas.chunks_exact_mut(10).enumerate() {
            let q = (Vec2::new((i % size) as f32, (i / size) as f32) - 1.5) / (size - 4) as f32
                * copies
                / self.scale;
            let rgb = |at| color.rgb(at, Some(decode), None);
            let base = m.base
                * if adjusted {
                    let mut values = [Vec3::ZERO; 29];
                    let mut k = 0;
                    for y in -3i32..=3 {
                        for x in -3i32..=3 {
                            if x * x + y * y <= 9 {
                                let delta = Vec2::new(x as f32, y as f32) * 0.8 / 256. / self.scale;
                                values[k] = rgb(q + delta);
                                k += 1;
                            }
                        }
                    }
                    Vec3::from_array(std::array::from_fn(|i| {
                        *values
                            .map(|v| v[i])
                            .select_nth_unstable_by(14, f32::total_cmp)
                            .1
                    }))
                } else {
                    rgb(q)
                };
            let visible = ao.map_or(1., |t| {
                1. + m.occlusion_strength * (t.rgb(q, None, None).x - 1.)
            });
            let sheen = m.layers.sheen_color(q, None, decode, &image);
            let pigment_sheen = if adjusted { Vec3::ZERO } else { sheen };
            let base = m.layers.shade(base, pigment_sheen, q, None, decode, &image);
            let c = (base * visible).to_array().map(|x| byte(srgb(x)));
            let n = packed_normal(normal.map(|t| t.rgb(q, None, None)), m.strength);
            let r = mr.map_or(Vec3::ONE, |t| t.rgb(q, None, None));

            let metal = m.metal * r.z;
            let rough = m
                .layers
                .specular_width(m.rough * r.y, metal, q, None, &image, decode);
            let (rough, _, _) = m.layers.roughness(rough, None, sheen, q, None, &image);
            p.copy_from_slice(&[
                c[0],
                c[1],
                c[2],
                255,
                byte(n.x),
                byte(n.y),
                byte(n.z),
                byte(metal),
                byte(rough),
                0,
            ]);
        }
        // Restore edge contrast after the footprint median and the
        // inevitable runtime bilinear filter. Preserve all scalar maps.
        if adjusted {
            let color: Vec<_> = atlas.chunks_exact(10).map(|p| [p[0], p[1], p[2]]).collect();
            for y in 1..size - 1 {
                for x in 1..size - 1 {
                    let i = y * size + x;
                    for c in 0..3 {
                        let m = color[i][c] as i32;
                        let neighbors = [i - 1, i + 1, i - size, i + size]
                            .iter()
                            .map(|&j| color[j][c] as i32)
                            .sum::<i32>();
                        atlas[i * 10 + c] = ((20 * m - neighbors + 8) / 16).clamp(0, 255) as u8;
                    }
                }
            }
        }
        issues.push(json!({"code":"periodic_texture","copies":copies.to_array()}));
        // An independently tiled AO layer cannot be folded into one shared tile.
        // Preserve the woven pigment. Represent the sheen lobe in roughness only.
        if adjusted {
            issues.push(json!({"code":"sheen_roughness_only","material":m.name}));
        }
        if m.ao.is_some() && ao.is_none() && !m.ignored_ao {
            issues.push(json!({"code":"ignored_occlusion","material":m.name}));
        }
    }
}

type Remap = (Vec<[f32; 2]>, Vec<usize>, Vec<u32>, Vec2);
fn remap(coords: &[Vec2], indices: &[u32]) -> Option<Remap> {
    let mut keys = std::collections::HashMap::new();
    let mut uv = vec![];
    let mut ids = vec![];
    let mut out = Vec::with_capacity(indices.len());
    let mut copies = Vec2::ONE;
    for face in indices.chunks_exact(3) {
        let offset = face
            .iter()
            .fold(Vec2::splat(f32::INFINITY), |v, &i| {
                v.min(coords[i as usize])
            })
            .floor();
        for &i in face {
            let key = (i, offset.x as i32, offset.y as i32);
            out.push(*keys.entry(key).or_insert_with(|| {
                let p = coords[i as usize] - offset;
                copies = copies.max(p.ceil());
                ids.push(i as usize);
                uv.push(p.to_array());
                (ids.len() - 1) as u32
            }));
        }
        if copies.max_element() > 4. {
            return None;
        }
    }
    for p in &mut uv {
        *p = (Vec2::from_array(*p) / copies).to_array()
    }
    Some((uv, ids, out, copies))
}

use glam::{Mat2, Mat3};
fn rebase_corrected(points: [Vec2; 3]) -> [Vec2; 3] {
    // A fitted corner can cross an integer tile boundary. Shift all three
    // by the same whole repeats after correction to preserve interpolation.
    let base = points[0].min(points[1]).min(points[2]).floor();
    points.map(|q| q - base)
}

type Chart = (Vec<[f32; 2]>, Vec<u8>, Vec<u32>, Vec2);
fn refine(
    stage: &Stage,
    samples: &[[f32; 6]],
    uv: &[[f32; 2]],
    indices: &[u32],
    bytes: &[u8],
    scale: Vec2,
) -> Option<Chart> {
    let obj = &stage.objects[0];
    if samples.len() > 100_000
        || samples.len() < uv.len() * 4
        || uv.len() > 5000
        || samples.len() != obj.uv.len()
        || indices.len() > 18000
        || indices.len() < 96
        || bytes.len() != uv.len() * 12
    {
        return None;
    }
    let source = samples
        .iter()
        .zip(&obj.uv)
        .map(|(p, &t)| {
            Vertex(
                (Vec3::from_slice(p) - Vec3::from_array(stage.center)) * stage.scale,
                Vec2::from_array(t),
            )
        })
        .collect::<Vec<_>>();
    let [group] = obj.groups.as_slice() else {
        return None;
    };
    if !single_sheet(&source, &group.indices) {
        return None;
    }
    let mut v = bytes
        .chunks_exact(12)
        .zip(uv)
        .map(|(p, &q)| {
            let at = |i: usize| i16::from_le_bytes([p[i], p[i + 1]]) as f32 / 16383.;
            Vertex(Vec3::new(at(0), at(2), at(4)), Vec2::from_array(q))
        })
        .collect::<Vec<_>>();
    let mut f = indices
        .chunks_exact(3)
        .map(|x| [x[0] as usize, x[1] as usize, x[2] as usize])
        .collect::<Vec<_>>();
    let mut bins = vec![vec![]; WIDTH * WIDTH];
    fit(&source, &mut v, &mut f, &mut bins, scale)?;
    let mut locked = vec![false; v.len()];
    for _ in 0..7 {
        lock_boundary(&f, &mut locked);
        let n = distribute(&mut v, &mut f, &bins, &locked, scale, true);
        f.retain(|p| p[0] != p[1]);
        if n == 0 {
            break;
        }
    }
    for p in &mut v {
        if !p.0.is_finite() || p.0.abs().max_element() > 1.999 || !p.1.is_finite() {
            return None;
        }
        p.0 = (p.0 * 16383.).round() / 16383.;
    }
    let mut normals = vec![Vec3::ZERO; v.len()];
    let mut coords = Vec::with_capacity(indices.len());
    let mut copies = Vec2::ONE;
    for &face in &f {
        let [a, b, c] = face.map(|i| v[i].0);
        let n = (b - a).cross(c - a);
        if n.length_squared() < 1e-14 {
            return None;
        }
        for i in face {
            normals[i] += n
        }
        let mut gram = Mat3::IDENTITY * 0.03;
        let mut ru = Vec3::ZERO;
        let mut rv = Vec3::ZERO;
        footprint(&v, face, &bins, |e, w, jx, jy| {
            let mult = Vec3::new(1.5, 1.5, 1.);
            let x = jx * mult;
            let y = jy * mult;
            let matrix = Mat2::from_cols_array(&[x.dot(jx), x.dot(jy), x.dot(jy), y.dot(jy)]);
            if matrix.determinant().abs() > 1e-6 {
                let shift = matrix.inverse() * Vec2::new(x.dot(e), y.dot(e));
                let r = w.element_sum().max(0.01);
                let t = w / r;
                gram += Mat3::from_cols(t * t.x, t * t.y, t * t.z);
                ru -= t * (shift.x / r);
                rv -= t * (shift.y / r);
            }
        })?;
        let inverse = gram.inverse();
        let u = inverse * ru;
        let w = inverse * rv;
        let points: [Vec2; 3] = std::array::from_fn(|k| {
            (v[face[k]].1 + Vec2::new(u[k], w[k]).clamp(Vec2::splat(-0.0008), Vec2::splat(0.0008)))
                * scale
        });
        for q in rebase_corrected(points) {
            copies = copies.max(q);
            coords.push(q);
        }
    }
    if copies.max_element() > 4. {
        return None;
    }
    let mut poses = Vec::with_capacity(indices.len() * 12);
    for &i in f.iter().flatten() {
        let p = v[i].0 * 16383.;
        let n = normals[i].try_normalize()? * 32767.;
        for x in [p.x, p.y, p.z, n.x, n.y, n.z] {
            poses.extend_from_slice(&(x.round() as i16).to_le_bytes());
        }
    }
    let uv = coords
        .into_iter()
        .map(|q| (q / copies).to_array())
        .collect();
    Some((uv, poses, (0..(f.len() * 3) as u32).collect(), copies))
}
type Face = [usize; 3];
#[derive(Clone, Copy, Debug)]
struct Vertex(Vec3, Vec2);
#[derive(Default, Clone, Copy)]
struct System {
    total: f32,
    jx: Vec3,
    jy: Vec3,
    err: Vec3,
    norm: Vec3,
    rhs: Vec2,
}
impl System {
    fn add(&mut self, w: f32, e: Vec3, jx: Vec3, jy: Vec3) {
        self.total += w * w;
        self.jx += w * w * jx;
        self.jy += w * w * jy;
        self.err += w * e;
        self.norm += w * w * Vec3::new(jx.dot(jx), jy.dot(jy), jx.dot(jy));
        self.rhs += w * Vec2::new(e.dot(jx), e.dot(jy));
    }
    fn solve(self, lock: bool) -> (Vec3, Vec2) {
        let t = self.total + 0.0001;
        let e = self.err / t;
        let norm = self.norm
            - Vec3::new(
                self.jx.dot(self.jx),
                self.jy.dot(self.jy),
                self.jx.dot(self.jy),
            ) / t;
        let rhs = Vec2::new(self.jx.dot(e), self.jy.dot(e)) - self.rhs;
        let matrix = Mat2::from_cols_array(&[norm.x + 0.001, norm.z, norm.z, norm.y + 0.001]);
        let d = if lock {
            Vec2::ZERO
        } else {
            (matrix.inverse() * rhs).clamp_length_max(0.003)
        };
        (e + (self.jx * d.x + self.jy * d.y) / t, d)
    }
}
const WIDTH: usize = 80;
const MIN_FOOTPRINT_AREA: f32 = 1e-12;
fn cell(p: Vec2) -> [usize; 2] {
    p.to_array()
        .map(|x| ((x * WIDTH as f32) as usize).min(WIDTH - 1))
}
fn footprint(
    v: &[Vertex],
    keys: Face,
    bins: &[Vec<(Vertex, f32)>],
    mut f: impl FnMut(Vec3, Vec3, Vec3, Vec3),
) -> Option<()> {
    let [Vertex(pa, a), Vertex(pb, b), Vertex(pc, c)] = keys.map(|i| v[i]);
    let d = b - a;
    let e = c - a;
    let area = d.perp_dot(e);
    if area.abs() < MIN_FOOTPRINT_AREA {
        return None;
    }
    let jx = ((pb - pa) * e.y - (pc - pa) * d.y) / area;
    let jy = ((pc - pa) * d.x - (pb - pa) * e.x) / area;
    let [x0, y0] = cell(a.min(b).min(c));
    let [x1, y1] = cell(a.max(b).max(c));
    if (y1 - y0 + 1) * (x1 - x0 + 1) > 128 {
        return None;
    }
    for y in y0..=y1 {
        for x in x0..=x1 {
            for &(Vertex(pos, q), load) in &bins[y * WIDTH + x] {
                let pt = q - a;
                let u = pt.perp_dot(e) / area;
                let w = d.perp_dot(pt) / area;
                if u >= -1e-5 && w >= -1e-5 && u + w <= 1.00001 {
                    let coeff = Vec3::new(1. - u - w, u, w);
                    f(
                        (pos - pa - (pb - pa) * u - (pc - pa) * w) * load,
                        coeff * load,
                        jx,
                        jy,
                    )
                }
            }
        }
    }
    Some(())
}
fn area(v: &[Vertex], face: Face) -> f32 {
    let [a, b, c] = face.map(|i| v[i].1);
    (b - a).perp_dot(c - a)
}
fn cost(v: &[Vertex], face: Face, bins: &[Vec<(Vertex, f32)>]) -> Option<f32> {
    let mut sum = 0.;
    footprint(v, face, bins, |e, _, _, _| sum += e.length_squared())?;
    Some(sum)
}
fn adjust(v: &[Vertex], f: &mut [Face], bins: &[Vec<(Vertex, f32)>]) {
    let mut sedges = std::collections::HashMap::new();

    for i in 0..f.len() {
        for k in 0..3 {
            let mut q = f[i];
            q.rotate_left(k);
            let [a, b, c] = q;
            if let Some(&(j, d)) = sedges.get(&(b, a)) {
                let check: Face = f[j];
                if !check.contains(&b) || !check.contains(&a) || !check.contains(&d) {
                    continue;
                }
                let left = [c, a, d];
                let right = [d, b, c];
                let l = area(v, left);
                let r = area(v, right);
                let old = area(v, q);
                if l * old <= 0. || r * old <= 0. || l.abs() < 1e-6 || r.abs() < 1e-6 {
                    continue;
                }
                let pair = |a, b| Some(cost(v, a, bins)? + cost(v, b, bins)?);
                let Some(new) = pair(left, right) else {
                    continue;
                };
                let Some(old) = pair(q, check) else { continue };
                if new < 0.98 * old {
                    f[i] = left;
                    f[j] = right;
                    break;
                }
            }
            sedges.insert((a, b), (i, c));
        }
    }
}
fn lock_boundary(f: &[Face], locked: &mut [bool]) {
    let mut boundary = std::collections::HashSet::new();
    for &[a, b, c] in f {
        for (x, y) in [(a, b), (b, c), (c, a)] {
            if !boundary.remove(&(y, x)) {
                boundary.insert((x, y));
            }
        }
    }
    for (a, b) in boundary {
        locked[a] = true;
        locked[b] = true;
    }
}

fn fit(
    source: &[Vertex],
    v: &mut [Vertex],
    f: &mut [Face],
    bins: &mut [Vec<(Vertex, f32)>],
    scale: Vec2,
) -> Option<()> {
    let mut load = vec![0f32; source.len()];
    let mut depth = vec![-10f32; 256 * 256];
    for z in 0..40 {
        let zeta = 1. - 2. * (z as f32 + 0.5) / 40.;
        let angle = z as f32 * 2.4;
        let lat = (1. - zeta * zeta).sqrt();
        let dir = Vec3::new(angle.sin() * lat, angle.cos() * lat, zeta);
        let u = dir.cross(Vec3::Z).normalize();
        let w = dir.cross(u);
        depth.fill(-10.);
        let pixel =
            |p: Vec3| (128. + p.dot(u) * 36.) as usize + (128. + p.dot(w) * 36.) as usize * 256;
        for &Vertex(p, _) in source {
            let i = pixel(p);
            depth[i] = depth[i].max(p.dot(dir));
        }
        for (&Vertex(p, _), l) in source.iter().zip(load.iter_mut()) {
            let i = pixel(p);
            if depth[i] - 0.04 <= p.dot(dir) {
                *l += 1. + 6. * zeta.max(0.).powi(3)
            }
        }
    }
    drop(depth);
    for (&q, l) in source.iter().zip(load) {
        let [x, y] = cell(q.1);
        if bins[y * WIDTH + x].len() > 32 {
            return None;
        }
        bins[y * WIDTH + x].push((q, (l + 1.) / 30.))
    }

    let mut lock = vec![false; v.len()];
    lock_boundary(f, &mut lock);
    let mut sys = vec![System::default(); v.len()];
    let mut next = v.to_vec();
    for k in 0..64 {
        if k % 4 == 3 {
            adjust(v, f, bins)
        }
        if k % 5 == 4 && k < 58 {
            distribute(v, f, bins, &lock, scale, false);
        }
        sys.fill(System::default());
        let mut maxerr = 0f32;
        for &keys in f.iter() {
            footprint(v, keys, bins, |e, w, jx, jy| {
                let length = e.length();
                maxerr = maxerr.max(length);
                let r = if k > 15 {
                    (0.002 / (0.0001 + length)).sqrt()
                } else {
                    1.
                };
                for i in 0..3 {
                    sys[keys[i]].add(r * w[i], e * r, jx, jy)
                }
            })?;
        }
        for (i, &s) in sys.iter().enumerate() {
            let (dp, dq) = s.solve(lock[i] || k < 3);
            let r = 0.49f32.min(0.008 / dp.length());
            next[i] = Vertex(v[i].0 + dp * r, v[i].1 + dq * r);
        }
        for _ in 0..6 {
            for &keys in f.iter() {
                let next_area = area(&next, keys);
                if next_area / area(v, keys) < 0.75 || next_area.abs() < 2e-6 {
                    for j in keys {
                        next[j].0 = next[j].0.lerp(v[j].0, 0.5);
                        next[j].1 = next[j].1.lerp(v[j].1, 0.5)
                    }
                }
            }
        }
        v.copy_from_slice(&next);
        if maxerr > 0.1 {
            return None;
        }
    }
    Some(())
}
fn distribute(
    v: &mut [Vertex],
    f: &mut [Face],
    bins: &[Vec<(Vertex, f32)>],
    lock: &[bool],
    scale: Vec2,
    pack: bool,
) -> usize {
    let mut changes = 0;
    let mut rings = vec![Vec::<(usize, usize, usize)>::new(); v.len()];
    let costs: Vec<_> = f.iter().map(|&face| cost(v, face, bins)).collect();
    for (i, &face) in f.iter().enumerate() {
        for k in 0..3 {
            rings[face[k]].push((i, face[(k + 1) % 3], face[(k + 2) % 3]));
        }
    }
    let extent = |i: usize, j: usize| {
        (v[i].1.max(v[j].1) * scale - (v[i].1.min(v[j].1) * scale).floor()).max_element()
    };
    let mut targets = vec![];
    let mut cuts = vec![];
    for (i, ring) in rings.iter().enumerate() {
        if ring.is_empty() || ring.len() > 18 {
            continue;
        }
        let Some(old) = ring.iter().map(|&(q, _, _)| costs[q]).sum::<Option<f32>>() else {
            continue;
        };
        for &(q, j, c) in ring {
            let other = rings[j].iter().find(|p| p.1 == i);
            let (r, _, d) = other.copied().unwrap_or((q, j, c));
            if (i < j && other.is_some()) || (pack && other.is_none()) {
                let uv = 0.5 * (v[i].1 + v[j].1);
                let pos = 0.5 * (v[i].0 + v[j].0);
                let mut weighted = Vec3::ZERO;
                let mut total = 0.;
                let valid = [[i, j, c], [j, i, d]].into_iter().try_for_each(|face| {
                    // The midpoint cannot enlarge the bin box, but it can
                    // collapse either half of a nearly degenerate triangle.
                    let [a, b, c] = face.map(|id| v[id].1);
                    if (uv - a).perp_dot(c - a).abs() < MIN_FOOTPRINT_AREA
                        || (b - uv).perp_dot(c - uv).abs() < MIN_FOOTPRINT_AREA
                    {
                        return None;
                    }
                    footprint(v, face, bins, |err, w, _, _| {
                        let m = w.x.min(w.y) * 2.;
                        weighted += m * err;
                        total += m * m;
                    })
                });
                if valid.is_none() {
                    continue;
                }
                let pos = pos + (weighted / (total + 1e-6)).clamp_length_max(0.02);
                let span = extent(i, j);
                let gain = if pack {
                    (span - 2.16).max(0.)
                } else {
                    weighted.length_squared() / (total + 1e-6) + (span - 2.24).max(0.) * 0.02
                };
                if gain > 0. {
                    targets.push((gain, i, j, q, c, r, d, Vertex(pos, uv)))
                }
            }
            if lock[i] || other.is_none() {
                continue;
            }
            let mut new = 0.;
            let mut ok = true;
            for &(id, b, a) in ring {
                if b == j || a == j {
                    continue;
                }
                let face = [j, b, a];
                if [a, b]
                    .iter()
                    .any(|&u| extent(u, j) > if pack { 2.16 } else { 2.2 })
                {
                    ok = false;
                    break;
                }
                if area(v, face) / area(v, f[id]) < 0.24
                    || (v[j].1 - v[a].1).abs().max_element() > 0.065
                    || (v[j].1 - v[b].1).abs().max_element() > 0.065
                {
                    ok = false;
                    break;
                }
                let Some(score) = cost(v, face, bins) else {
                    ok = false;
                    break;
                };
                new += score;
            }
            if ok {
                cuts.push((new - old, i, j, q, r))
            }
        }
    }
    targets.sort_unstable_by(|a, b| b.0.total_cmp(&a.0));
    cuts.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
    let mut marked = vec![false; v.len()];
    let mut cuts = cuts.into_iter();
    for (gain, x, y, u, c, w, d, vert) in targets {
        if marked[x] || marked[y] || marked[c] || marked[d] {
            continue;
        }
        let Some((loss, i, j, q, r)) = cuts.find(|&(_, i, _, _, _)| {
            !marked[i]
                && !rings[i]
                    .iter()
                    .any(|&(_, a, _)| marked[a] || [x, y, c, d].contains(&a))
        }) else {
            break;
        };
        if gain < 0.16 * loss || loss > 0.005 {
            break;
        }
        for &(idx, a, b) in &rings[i] {
            if idx != q && idx != r {
                f[idx] = [j, a, b]
            }
            marked[a] = true;
        }
        v[i] = vert;
        f[q] = [x, i, c];
        if w == u {
            f[u] = [i, y, c];
            f[r] = [i, i, i]
        } else {
            f[r] = [i, y, c];
            f[u] = [y, i, d];
            f[w] = [i, x, d];
        }
        changes += 1;
        for l in [x, y, c, d, i] {
            marked[l] = true
        }
    }
    changes
}

// The inverse UV fit is only defined on one oriented disk. A continuous
// consistently oriented triangulation with a simple boundary has winding
// number one in its interior. Also reject split positions at UV seams.
fn single_sheet(vertices: &[Vertex], indices: &[u32]) -> bool {
    use std::collections::{HashMap, HashSet};
    let mut coords = HashSet::new();
    let mut points = HashSet::new();
    let canonical = |v: f32| if v == 0. { 0 } else { v.to_bits() };
    for &Vertex(p, q) in vertices {
        if !coords.insert(q.to_array().map(canonical))
            || !points.insert(p.to_array().map(canonical))
        {
            return false;
        }
    }
    debug_assert!(indices.len().is_multiple_of(3));
    if indices.len() > vertices.len() * 6 {
        return false;
    }
    let mut edges = HashSet::new();
    let mut sign = 0.;
    for face in indices.chunks_exact(3) {
        let [a, b, c] = [face[0], face[1], face[2]].map(|x| x as usize);
        debug_assert!(a.max(b).max(c) < vertices.len());
        let det = area(vertices, [a, b, c]);
        if det.abs() < 1e-10 || det * sign < 0. {
            return false;
        }
        sign = det;
        for edge in [(a, b), (b, c), (c, a)] {
            if !edges.insert(edge) {
                return false;
            }
        }
    }
    let mut next = HashMap::new();
    for &(a, b) in &edges {
        if !edges.contains(&(b, a)) && next.insert(a, b).is_some() {
            return false;
        }
    }
    if !(3..=2048).contains(&next.len()) || indices.len() / 3 + next.len() + 2 != vertices.len() * 2
    {
        return false;
    }
    let mut loop_uv = Vec::with_capacity(next.len());
    let start = *next.keys().next().unwrap();
    let mut i = start;
    while let Some(j) = next.remove(&i) {
        loop_uv.push(vertices[i].1);
        i = j;
    }
    if i != start || !next.is_empty() {
        return false;
    }
    let n = loop_uv.len();
    for i in 0..n {
        let a = loop_uv[i];
        let b = loop_uv[(i + 1) % n];
        for j in i + 2..n {
            if (j + 1) % n == i {
                continue;
            }
            let c = loop_uv[j];
            let d = loop_uv[(j + 1) % n];
            if a.max(b).cmplt(c.min(d)).any() || c.max(d).cmplt(a.min(b)).any() {
                continue;
            }
            if (c - a).perp_dot(b - a) * (d - a).perp_dot(b - a) <= 0.
                && (a - c).perp_dot(d - c) * (b - c).perp_dot(d - c) <= 0.
            {
                return false;
            }
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn periodic_repaint_keeps_volume_and_specular_response() {
        let mut m = super::super::optics_tests::material(json!({
            "emissiveTexture":{"index":0},
            "pbrMetallicRoughness":{"metallicFactor":0,"roughnessFactor":0.5,
                "baseColorTexture":{"index":0,"extensions":{"KHR_texture_transform":{"scale":[8,8]}}}},
            "extensions":{
                "KHR_materials_sheen":{"sheenColorFactor":[0,1,0]},
                "KHR_materials_specular":{"specularFactor":0},
                "KHR_materials_volume":{"thicknessFactor":1,"attenuationDistance":1,"attenuationColor":[0.5,1,1]}
            }
        })).unwrap();
        m.min = Vec2::ZERO;
        m.max = Vec2::ONE;
        // An unscaled emission map matters only if it can contribute.
        m.emission = Vec3::ONE;
        assert!(Plan::periodic_scale(&m).is_none());
        m.emission = Vec3::ZERO;
        let scale = Plan::periodic_scale(&m).unwrap();
        assert_eq!(scale, Vec2::splat(8.));
        let plan = Plan {
            scale,
            samples: Arc::from([]),
            materials: Arc::from([m]),
            images: Arc::from([Some(Pixels {
                width: 1,
                height: 1,
                data: vec![255; 3],
                alpha: vec![],
            })]),
        };
        for adjusted in [false, true] {
            let mut atlas = [0; 8 * 8 * 10];
            plan.repaint(&mut atlas, 8, Vec2::ONE, adjusted, &mut vec![]);
            let pixel = &atlas[270..280];
            assert_eq!(pixel[8], 217); // full width, then 15% smooth sheen
            assert_eq!(
                pixel[..3],
                if adjusted {
                    [188, 255, 255]
                } else {
                    [174, 255, 237]
                }
            );
        }
    }

    #[test]
    fn oversized_flip_does_not_win_with_zero_error() {
        let vertex = |x, y| Vertex(Vec3::ZERO, (Vec2::new(x, y) + 0.5) / WIDTH as f32);
        let v = [
            vertex(40., 36.),
            vertex(40., 44.),
            vertex(32., 36.),
            vertex(48., 44.),
        ];
        let mut bins = vec![vec![]; WIDTH * WIDTH];
        let old = [[0, 1, 2], [1, 0, 3]];
        assert_eq!(cost(&v, old[0], &bins), Some(0.));
        bins[36 * WIDTH + 40].push((Vertex(Vec3::Z, v[0].1), 1.));
        assert_eq!(cost(&v, old[0], &bins), Some(1.));
        assert_eq!(cost(&v, [3, 1, 2], &bins), None);
        let mut faces = old;
        adjust(&v, &mut faces, &bins);
        assert_eq!(faces, old);
    }

    #[test]
    fn corrected_corners_crossing_a_seam_keep_their_phase() {
        let points = [
            Vec2::new(0.9997, -0.0002),
            Vec2::new(1.002, 0.001),
            Vec2::new(1.01, 0.03),
        ];
        let mapped = super::rebase_corrected(points);
        for (q, p) in mapped.into_iter().zip(points) {
            assert!(q.min_element() >= 0.);
            assert!(q.abs_diff_eq(p + Vec2::Y, 1e-6));
        }
    }

    #[test]
    fn rebase_preserves_whole_face_phase() {
        let uv = [
            Vec2::new(0.9, 7.8),
            Vec2::new(1.2, 8.2),
            Vec2::new(1.3, 8.3),
            Vec2::new(1.8, 8.1),
        ];
        let f = [0, 1, 2, 2, 1, 3];
        let (mapped, ids, indices, copies) = remap(&uv, &f).unwrap();
        assert_eq!(copies, Vec2::splat(2.));
        assert_eq!(ids.len(), 6);
        for (old, new) in f.chunks_exact(3).zip(indices.chunks_exact(3)) {
            let mut shift = None;
            for (&i, &j) in old.iter().zip(new) {
                let p = Vec2::from_array(mapped[j as usize]);
                assert_eq!(ids[j as usize], i as usize);
                assert!(p.min_element() >= 0. && p.max_element() <= 1.);
                let t = uv[i as usize] - p * copies;
                assert!(t.abs_diff_eq(t.round(), 1e-6));
                if let Some(first) = shift {
                    assert!(t.abs_diff_eq(first, 1e-6))
                }
                shift = Some(t);
            }
        }
        assert!(remap(&[Vec2::ZERO, Vec2::X, Vec2::new(5., 1.)], &[0, 1, 2]).is_none());
    }
    #[test]
    fn reject_stacked_or_split_source_charts() {
        let p = [Vec2::ZERO, Vec2::X, Vec2::ONE, Vec2::Y].map(|q| Vertex(q.extend(0.), q));
        let indices = [0, 1, 2, 0, 2, 3];
        assert!(single_sheet(&p, &indices));
        assert!(single_sheet(&p, &[0, 2, 1, 0, 3, 2]));
        assert!(!single_sheet(&p, &[0, 1, 2, 0, 3, 2]));
        let mut folded = p;
        folded[3].1 = Vec2::new(0.6, 0.3);
        assert!(!single_sheet(&folded, &indices));
        let mut overlap = p;
        overlap[3].1 = overlap[1].1;
        assert!(!single_sheet(&overlap, &indices));
        let mut seams = p;
        seams[2].0 = seams[1].0;
        assert!(!single_sheet(&seams, &indices));
        let mut both = p.to_vec();
        both.extend(p.map(|Vertex(p, q)| Vertex(p + Vec3::Z, q + Vec2::splat(0.1))));
        assert!(!single_sheet(&both, &[0, 1, 2, 0, 2, 3, 4, 5, 6, 4, 6, 7]));
    }
}
