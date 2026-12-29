//! Render the packed, quantized scene, then attribute errors in a separate pass.
use super::*;
use glam::{Vec2, Vec3, Vec4};

pub(super) fn degenerate(v: &[[f32; 6]], ids: &[u32]) -> bool {
    let p = |i: usize| Vec3::from_slice(&v[ids[i] as usize]);
    (p(1) - p(0)).cross(p(2) - p(0)).length_squared() < 1e-22
}

pub(crate) fn decode_vertex(p: &[u8]) -> (Vec3, Vec3) {
    (packed_vector(p) / 16383., packed_vector(&p[6..]) / 32767.)
}

fn decode(data: &str) -> Result<Vec<(Vec3, Vec3)>> {
    let buf = BASE64_STANDARD.decode(data)?;
    Ok(buf.chunks_exact(12).map(decode_vertex).collect())
}

// The atlas points down in V, while the normal map points up in green.
// Bake and shade in the same orthonormal frame, including on mirrored UVs.
pub(super) struct TangentFrame {
    tangent: Vec3,
    orientation: Vec3,
}

impl TangentFrame {
    pub(super) fn new([a, b, c]: [Vec3; 3], [u, v, w]: [Vec2; 3]) -> Self {
        let sign = (v - u).perp_dot(w - u).signum();
        Self {
            tangent: ((b - a) * (w - u).y - (c - a) * (v - u).y) * sign,
            orientation: (b - a).cross(c - a) * sign,
        }
    }

    pub(super) fn axes(&self, n: Vec3) -> Option<(Vec3, Vec3)> {
        let t = (self.tangent - n * self.tangent.dot(n)).try_normalize()?;
        let b = if self.orientation.dot(n) < 0. {
            n.cross(t)
        } else {
            -n.cross(t)
        };
        Some((t, b))
    }

    pub(super) fn mapped_normal(&self, n: Vec3, normal_map: &[u8]) -> Vec3 {
        let bump = rgb(normal_map) / 127.5 - Vec3::ONE;
        let (t, b) = self.axes(n).unwrap_or_default();
        (t * bump.x + b * bump.y + n * bump.z).normalize_or_zero()
    }
}

fn rgb(tex: &[u8]) -> Vec3 {
    Vec3::new(tex[0] as f32, tex[1] as f32, tex[2] as f32)
}

fn color(tex: &[u8], n: Vec3, frame: &TangentFrame) -> (Vec3, Vec3) {
    let c = rgb(tex);
    let n = frame.mapped_normal(n, &tex[4..7]);
    let metal = tex[7] as f32 / 255.;
    let rough = tex[8] as f32 / 255.;
    let l = Vec3::new(-0.4, 0.65, 0.65).normalize();
    let h = (l + Vec3::Z).normalize();
    let spec = n.dot(h).max(0.).powf(2. + 96. * (1. - rough).powi(2));
    let diffuse = (0.45 + 0.55 * n.dot(l).max(0.)) * (1. - metal * 0.4);
    let shaded = c * diffuse + Vec3::splat(35.).lerp(c, metal) * spec;
    let lit = shaded.lerp(c, tex[9] as f32 / 255.);
    (c, lit)
}

const W: usize = 256;
const S: usize = W * 2;
const FILTER_HALO: f32 = 4.;

// Up to four million samples are sorted together. Keep the original atlas
// bytes until blending and use the same owner representation as Buffer.
// Only lighting and depth need floating point storage.
#[derive(Clone, Copy)]
struct Fragment {
    z: f32,
    sample: u32,
    rgba: [u8; 4],
    lit: Vec3,
    owner: (u32, u32),
}
const _: () = assert!(S * S <= u32::MAX as usize);

// The same independently calibrated Cycles screen-space camera as the original suite.
// Each 2x2 block holds four actual sample locations, including the filter halo.
fn location(x: usize, y: usize) -> Vec2 {
    const OFFSETS: &[u8; W * W * 8] = include_bytes!("../../camera/cycles4.bin");
    let k = (y / 2 * W + x / 2) * 8 + (y % 2 * 2 + x % 2) * 2;
    let axis = |v: usize, q: u8| (v / 2 * 2 + 1) as f32 + q as i8 as f32 / 42.;
    Vec2::new(axis(x, OFFSETS[k]), axis(y, OFFSETS[k + 1]))
}
// Four consecutive horizontal samples per vector. Keep original row-major
// traversal for transparent fragments and exact calibrated positions.
#[inline]
fn sample_quad(x: usize, y: usize) -> (Vec4, Vec4) {
    let points: [Vec2; 4] = std::array::from_fn(|j| location(x + j, y));
    (
        Vec4::from_array(points.map(|p| p.x)),
        Vec4::from_array(points.map(|p| p.y)),
    )
}

pub(super) fn camera() -> Vec<(Vec4, Vec4)> {
    (0..S * S / 4)
        .map(|i| sample_quad(i * 4 % S, i * 4 / S))
        .collect()
}

#[derive(Default)]
struct Buffer {
    coverage: Vec<u8>,
    ready: Option<Image>,
    base: Vec<Vec3>,
    lit: Vec<Vec3>,
    z: Vec<f32>,
    owner: Vec<(u32, u32)>,
}
impl Buffer {
    fn new(unlit: bool, attribution: bool) -> Self {
        Self {
            coverage: vec![],
            ready: None,
            base: vec![Vec3::ZERO; if unlit { S * S } else { 0 }],
            lit: vec![Vec3::ZERO; S * S],
            z: vec![0.; S * S],
            owner: vec![(u32::MAX, 0); if attribution { S * S } else { 0 }],
        }
    }
    fn resolve(&self, data: &[Vec3]) -> Image {
        use rayon::prelude::*;
        let mut out = Image::new(W, W);
        out.data
            .par_chunks_mut(W * 16)
            .enumerate()
            .for_each(|(i, pixels)| {
                let offset = i * 32 * S;
                resolve_rows(&self.z[offset..], &data[offset..], pixels);
            });
        out
    }
    fn ensure_coverage(&mut self) {
        if self.coverage.is_empty() {
            self.coverage.resize(W * W, 0);
            coverage_rows(&self.z, &mut self.coverage);
        }
    }
}
// Count covered subpixels independently of foreground brightness. Transparent
// samples with nonzero alpha also set depth in the sorted blending pass.
fn coverage_rows(depth: &[f32], dst: &mut [u8]) {
    for (i, p) in dst.iter_mut().enumerate() {
        let j = i / W * 2 * S + i % W * 2;
        *p = [j, j + 1, j + S, j + S + 1]
            .into_iter()
            .filter(|&k| depth[k] > 0.)
            .count() as u8;
    }
}

#[derive(Serialize)]
struct CoverageMetrics {
    iou: f64,
    color: f64,
    union_samples: u32,
}

fn coverage_metrics(a: &[u8], b: &[u8], original: &Image, output: &Image) -> CoverageMetrics {
    let mut intersection = 0u32;
    let mut union = 0u32;
    let mut color = 0u64;
    for (i, (&x, &y)) in a.iter().zip(b).enumerate() {
        intersection += u32::from(x.min(y));
        union += u32::from(x.max(y));
        for j in 0..3 {
            color +=
                u64::from(original.data[i][j].abs_diff(output.data[i][j])) * u64::from(x.max(y));
        }
    }
    CoverageMetrics {
        iou: intersection as f64 / union.max(1) as f64,
        color: color as f64 / (765. * f64::from(union.max(1))),
        union_samples: union,
    }
}
fn resolve_rows(depth: &[f32], data: &[Vec3], pixels: &mut [[u8; 3]]) {
    pixels.iter_mut().enumerate().for_each(|(i, p)| {
        let j = i / W * 2 * S + i % W * 2;
        // Every color write also replaces the zero depth with a
        // strictly closer sample, including particles and alpha blends.
        if depth[j] == 0. && depth[j + 1] == 0. && depth[j + S] == 0. && depth[j + S + 1] == 0. {
            return;
        }
        let square = |v: Vec3| v * v;
        *p = ((square(data[j])
            + square(data[j + 1])
            + square(data[j + S])
            + square(data[j + S + 1]))
            * 0.25)
            .to_array()
            .map(|x| x.sqrt().round() as u8);
    });
}
fn project(p: Vec3) -> Vec3 {
    let z = 1. / (8. - p.z);
    let f = W as f32 / (18f32.to_radians().tan());
    Vec3::new(W as f32 + p.x * f * z, W as f32 - p.y * f * z, z)
}
#[derive(Debug)]
struct SerialPose;
impl std::fmt::Display for SerialPose {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("extra pose exceeds parallel fragment budget")
    }
}
#[derive(Clone, Copy)]
enum Pass {
    Preview,
    Lit,
    ScoreLit,
    Strip,
    StripOwners,
    Score,
    Extra,
}
use Pass::*;

fn render(
    stage: &Stage,
    parts: &[Part],
    atlas: &[u8],
    samples: &[(Vec4, Vec4)],
    frame: usize,
    level: usize,
    pass: Pass,
) -> Result<Buffer> {
    use rayon::prelude::*;
    let side = stage.size;
    let decoded = parts
        .iter()
        .map(|p| decode(&p.poses[p.keys[frame] - 1]))
        .collect::<Result<Vec<_>>>()?;
    // Each band owns its z buffer. Keep translucent scenes in one band to
    // preserve sorting at ties and enforce the global fragment limit.
    let height = if matches!(pass, Strip | StripOwners) {
        // Only paired, bounded, opaque static GLBs use this mode.
        ensure!(
            stage.particles[frame].is_empty() && atlas.chunks_exact(10).all(|p| p[3] == 255),
            "expected opaque static fit"
        );
        64
    } else if atlas.chunks_exact(10).all(|p| p[3] == 255)
        && parts.iter().map(|p| p.levels[level].len()).sum::<usize>() <= 90000
    {
        S / 4
    } else {
        S
    };
    let band = height * S;
    type Targets<'a> = (
        &'a mut [f32],
        &'a mut [Vec3],
        Option<&'a mut [Vec3]>,
        Option<&'a mut [(u32, u32)]>,
    );
    let draw =
        |(index, (depth, lights, mut bases, mut owners)): (usize, Targets<'_>)| -> Result<_> {
            // Avoid growing a second large allocation while the
            // primary pose is still live. Opaque bands need none.
            let mut translucent = if matches!(pass, Extra) && height == S {
                Vec::with_capacity(32768)
            } else {
                Vec::new()
            };
            let first = index * height;
            let last = first + height;
            for (id, (part, verts)) in parts.iter().zip(&decoded).enumerate() {
                for (face, tri) in part.levels[level].chunks_exact(3).enumerate() {
                    let [i, j, k] = [tri[0], tri[1], tri[2]].map(|x| x as usize);
                    let [(a, na), (b, nb), (c, nc)] = [i, j, k].map(|i| verts[i]);
                    let [u, v, w] = [i, j, k].map(|i| Vec2::from_array(part.uv[i]));
                    let tangent_frame = TangentFrame::new([a, b, c], [u, v, w]);
                    let [pa, pb, pc] = [a, b, c].map(project);
                    let e = (pb - pa).truncate();
                    let f = (pc - pa).truncate();
                    let area = e.perp_dot(f);
                    if area.abs() < 1e-7 || (!part.double_sided && area > 0.) {
                        continue;
                    }
                    let lo = pa.min(pb).min(pc) - Vec3::splat(FILTER_HALO);
                    let hi = pa.max(pb).max(pc) + Vec3::splat(FILTER_HALO);
                    let rows = (lo.y as usize).max(first)..(hi.y.ceil() as usize).min(last);
                    let left = lo.x as usize;
                    let right = (hi.x.ceil() as usize).min(S);
                    if rows.is_empty() || left >= right {
                        continue;
                    }
                    for y in rows {
                        for start in (left & !3..right).step_by(4) {
                            let (sx, sy) = if samples.is_empty() {
                                sample_quad(start, y)
                            } else {
                                samples[(y * S + start) / 4]
                            };
                            let dx = sx - pa.x;
                            let dy = sy - pa.y;
                            let q = (dx * f.y - dy * f.x) / area;
                            let r = (dy * e.x - dx * e.y) / area;
                            let outside = q.cmplt(Vec4::ZERO)
                                | r.cmplt(Vec4::ZERO)
                                | (q + r).cmpgt(Vec4::ONE);
                            let mut mask = !outside.bitmask()
                                & (15 << left.saturating_sub(start))
                                & (15 >> (start + 4).saturating_sub(right));
                            while mask != 0 {
                                let lane = mask.trailing_zeros() as usize;
                                mask &= mask - 1;
                                let x = start + lane;
                                let (q, r) = (q[lane], r[lane]);
                                let bary =
                                    Vec3::new(1. - q - r, q, r) * Vec3::new(pa.z, pb.z, pc.z);
                                let z = bary.element_sum();
                                let m = (y - first) * S + x;
                                if z <= depth[m] {
                                    continue;
                                }
                                let weights = bary / z;
                                let tex =
                                    (u * weights.x + v * weights.y + w * weights.z) * side as f32;
                                let p = ((tex.y as usize).min(side - 1) * side
                                    + (tex.x as usize).min(side - 1))
                                    * 10;
                                let texel = &atlas[p..p + 10];
                                if texel[3] == 0 {
                                    continue;
                                }
                                let normal = (na * weights.x + nb * weights.y + nc * weights.z)
                                    .normalize_or_zero();
                                let (base, lit) = color(texel, normal, &tangent_frame);
                                if texel[3] < 255 {
                                    // A second pose may use at most 32K extra
                                    // translucent fragments. Keep the original
                                    // four-million limit for serial rendering.
                                    if matches!(pass, Extra) && translucent.len() == 32768 {
                                        return Err(anyhow::Error::msg(SerialPose));
                                    }
                                    ensure!(
                                        translucent.len() < 4_000_000,
                                        "too many transparent fragments"
                                    );
                                    translucent.push(Fragment {
                                        z,
                                        sample: (first * S + m) as u32,
                                        rgba: texel[..4].try_into().unwrap(),
                                        lit,
                                        owner: (id as u32, face as u32),
                                    });
                                    continue;
                                }
                                depth[m] = z;
                                if let Some(owners) = &mut owners {
                                    owners[m] = (id as u32, face as u32);
                                }
                                if let Some(bases) = &mut bases {
                                    bases[m] = base;
                                }
                                lights[m] = lit;
                            }
                        }
                    }
                }
            }
            Ok(translucent)
        };
    if matches!(pass, Strip | StripOwners) {
        // Resolve independent pairs of sample rows while each strip is live.
        // For a miss, replay with attribution. Regions only need the first
        // covered sample of each pixel, in the same 2x2 traversal order.
        if matches!(pass, StripOwners) {
            let mut owner = vec![(u32::MAX, 0); W * W];
            let mut depth = vec![0.; band];
            let mut lights = vec![Vec3::ZERO; band];
            let mut ids = vec![(u32::MAX, 0); band];
            for (index, dst) in owner.chunks_mut(W * height / 2).enumerate() {
                depth.fill(0.);
                ids.fill((u32::MAX, 0));
                draw((index, (&mut depth, &mut lights, None, Some(&mut ids))))?;
                for (i, pixel) in dst.iter_mut().enumerate() {
                    let j = i / W * 2 * S + i % W * 2;
                    if let Some(id) = [j, j + 1, j + S, j + S + 1]
                        .into_iter()
                        .map(|k| ids[k])
                        .find(|r| r.0 != u32::MAX)
                    {
                        *pixel = id;
                    }
                }
            }
            return Ok(Buffer {
                owner,
                ..Default::default()
            });
        }
        let mut image = Image::new(W, W);
        let mut coverage = vec![0; W * W];
        image
            .data
            .par_chunks_mut(W * height / 2)
            .zip(coverage.par_chunks_mut(W * height / 2))
            .enumerate()
            .try_for_each(|(index, (dst, mask))| -> Result<()> {
                let mut depth = vec![0.; band];
                let mut lights = vec![Vec3::ZERO; band];
                let fragments = draw((index, (&mut depth, &mut lights, None, None)))?;
                debug_assert!(fragments.is_empty());
                resolve_rows(&depth, &lights, dst);
                coverage_rows(&depth, mask);
                Ok(())
            })?;
        return Ok(Buffer {
            ready: Some(image),
            coverage,
            ..Default::default()
        });
    }
    let mut out = Buffer::new(
        frame == 0 && level == 0 && !matches!(pass, Lit | ScoreLit),
        matches!(pass, Score | ScoreLit),
    );
    // The unlit image and attribution are optional. Only depth and lit
    // samples determine the number of bands.
    let mut bases = out.base.chunks_mut(band);
    let mut owners = out.owner.chunks_mut(band);
    let mut bands = out
        .z
        .chunks_mut(band)
        .zip(out.lit.chunks_mut(band))
        .map(|(depth, lights)| (depth, lights, bases.next(), owners.next()))
        .collect::<Vec<_>>()
        .into_par_iter()
        .enumerate()
        .map(draw)
        .collect::<Result<Vec<_>>>()?;
    let translucent = bands.pop().unwrap();
    for (_, x, y, z, r) in &stage.particles[frame] {
        let p = project(Vec3::new(*x, *y, *z));
        let radius = r * p.z * W as f32 / 18f32.to_radians().tan();
        let extent = radius + FILTER_HALO;
        for y in (p.y - extent) as usize..((p.y + extent).ceil() as usize).min(S) {
            for x in (p.x - extent) as usize..((p.x + extent).ceil() as usize).min(S) {
                let j = y * S + x;
                if p.z > out.z[j] && location(x, y).distance_squared(p.truncate()) < radius * radius
                {
                    out.lit[j] = Vec3::splat(255.);
                    if let Some(base) = out.base.get_mut(j) {
                        *base = out.lit[j];
                    }
                    if let Some(owner) = out.owner.get_mut(j) {
                        *owner = (u32::MAX, 1);
                    }
                    out.z[j] = p.z;
                }
            }
        }
    }
    blend_translucent(&mut out, translucent);
    Ok(out)
}

fn blend_translucent(out: &mut Buffer, mut translucent: Vec<Fragment>) {
    translucent.sort_unstable_by(|a, b| a.z.total_cmp(&b.z));
    for fragment in translucent {
        let m = fragment.sample as usize;
        if fragment.z > out.z[m] {
            let alpha = fragment.rgba[3] as f32 / 255.;
            let blend = |a: Vec3, b: Vec3| (a.powf(2.2).lerp(b.powf(2.2), alpha)).powf(1. / 2.2);
            if let Some(pixel) = out.base.get_mut(m) {
                *pixel = blend(*pixel, rgb(&fragment.rgba));
            }
            out.lit[m] = blend(out.lit[m], fragment.lit);
            if let Some(owner) = out.owner.get_mut(m) {
                *owner = fragment.owner;
            }
            out.z[m] = fragment.z;
        }
    }
}

#[test]
fn compact_fragments_match_full_precision_blending_and_depth_ties() {
    assert_eq!(size_of::<Fragment>(), 32);
    // Equal-depth samples can differ in color and owner. Compare with the
    // original record type because unstable sorting can depend on its size.
    let mut full = Vec::new();
    let mut compact = Vec::new();
    for i in 0..4096usize {
        let m = S * S - 1 - i % 31;
        let z = ((i * 13) % 17 + 1) as f32 / 32.;
        let rgba = [i as u8, (i / 9) as u8, 255, (i % 254 + 1) as u8];
        let base = Vec3::new(rgba[0] as f32, rgba[1] as f32, 255.);
        let lit = base * 0.75;
        full.push((z, m, base, lit, rgba[3] as f32 / 255., i, i + 1));
        compact.push(Fragment {
            z,
            sample: m as u32,
            rgba,
            lit,
            owner: (i as u32, i as u32 + 1),
        });
    }
    let mut expected = Buffer::new(true, true);
    full.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
    for (z, m, base, lit, alpha, id, face) in full {
        if z > expected.z[m] {
            let blend = |a: Vec3, b: Vec3| (a.powf(2.2).lerp(b.powf(2.2), alpha)).powf(1. / 2.2);
            expected.base[m] = blend(expected.base[m], base);
            expected.lit[m] = blend(expected.lit[m], lit);
            expected.owner[m] = (id as u32, face as u32);
            expected.z[m] = z;
        }
    }
    let mut actual = Buffer::new(true, true);
    blend_translucent(&mut actual, compact);
    for i in S * S - 31..S * S {
        assert_eq!(actual.z[i], expected.z[i]);
        assert_eq!(actual.base[i], expected.base[i]);
        assert_eq!(actual.lit[i], expected.lit[i]);
        assert_eq!(actual.owner[i], expected.owner[i]);
    }
}

fn regions(
    a: &Image,
    b: &Image,
    owners: &[(u32, u32)],
    stage: &Stage,
    parts: &[Part],
) -> Vec<Value> {
    let mut cells = [(0u32, 0u32, 0usize); 256];
    for (i, (x, y)) in a.data.iter().zip(&b.data).enumerate() {
        let delta: u32 = (0..3).map(|j| x[j].abs_diff(y[j]) as u32).sum();
        let entry = &mut cells[i / W / 16 * 16 + i % W / 16];
        entry.0 += delta;
        if delta > entry.1 {
            entry.1 = delta;
            entry.2 = i;
        }
    }
    let mut list: Vec<_> = cells
        .into_iter()
        .enumerate()
        .filter(|(_, e)| e.0 > 0)
        .collect();
    list.sort_by_key(|(_, e)| std::cmp::Reverse(e.0));
    list.iter().take(12).map(|(i,(err,_,peak))|{
        let j=peak/W*2*S+peak%W*2;
        let target = |(part,face):(u32,u32)| {
            parts.get(part as usize).map(|p|{
                let (material,object)=p.ranges.iter().find(|r| (face as usize)<r.0)
                    .map_or((p.material,&p.name), |r| (r.1,&r.2));
                json!({"object":object,"material":stage.tiles[material].name,"triangle":face,"part":part})
            })
        };
        let target=if owners.len()==W*W {
            target(owners[*peak])
        } else {
            [j,j+1,j+S,j+S+1].into_iter().find_map(|k|target(owners[k]))
        };
        json!({"xywh":[i%16*16,i/16*16,16,16],"absolute_rgb_error":err,"peak":[peak%W,peak/W],"target":target})
    }).collect()
}

pub(super) const IOU: f64 = 0.95;
pub(super) const COLOR: f64 = 0.06;

pub(super) fn lit(
    stage: &Stage,
    parts: &[Part],
    atlas: &[u8],
    samples: &[(Vec4, Vec4)],
    strip: bool,
) -> Result<(Image, Vec<u8>)> {
    let pass = if strip { Strip } else { Lit };
    let mut buf = render(stage, parts, atlas, samples, 0, 0, pass)?;
    let image = buf.ready.take().unwrap_or_else(|| buf.resolve(&buf.lit));
    buf.ensure_coverage();
    Ok((image, buf.coverage))
}

pub(super) fn score(
    views: &Views,
    stage: &Stage,
    parts: &[Part],
    atlas: &[u8],
    samples: &[(Vec4, Vec4)],
    control: Option<(&Image, &[u8], bool)>,
    strip: bool,
) -> Result<(Value, bool)> {
    use views::View;
    views.validate(Some(stage.times.len()), parts[0].levels.len())?;
    let mut results = json!({});
    let mut passed = true;
    // Unlit and pose 1 share geometry, coverage and attribution. Keep only
    // one raster live and read reference pixels strictly after rendering.
    let mut selectors = views.0.iter().peekable();
    while let Some((&view, path)) = selectors.next() {
        let (frame, level) = match view {
            View::Unlit => (0, 0),
            View::Pose(i) => (i, 0),
            View::Lod(i) => (0, i),
        };
        let pass = if view == View::Unlit {
            Score
        } else if strip {
            Strip
        } else {
            ScoreLit
        };
        let mut buf = render(stage, parts, atlas, samples, frame, level, pass)?;
        let mut score = |view: View, path: &Path| -> Result<()> {
            let image = buf.ready.take().unwrap_or_else(|| {
                buf.resolve(if view == View::Unlit {
                    &buf.base
                } else {
                    &buf.lit
                })
            });
            let loaded;
            let original = if let Some((original, _, _)) = control {
                original
            } else {
                loaded = crate::agent::reference(path)
                    .with_context(|| format!("scene view {}", view.key()))?;
                &loaded
            };
            // Only a generated, geometry-backed control can be entirely dark.
            // External references still need visible pixels.
            let dark = control.is_some_and(|(_, _, coverage)| coverage)
                && !original.data.iter().flatten().any(|&x| x >= 48);
            let mut metrics = if dark {
                None
            } else {
                Some(crate::pixels::compare_motion::<false>(original, &image, None)?.0)
            };
            let passes = |m: crate::pixels::Metrics| m.iou >= IOU && m.color <= COLOR;
            let mut row = json!({"reference":path,"rgb_sha256":hash(image.data.as_flattened())});
            if let Some((_, mask, by_coverage)) = control {
                buf.ensure_coverage();
                let coverage = coverage_metrics(mask, &buf.coverage, original, &image);
                if by_coverage {
                    row["brightness"] = json!({"passed":metrics.map(passes),"metrics":metrics});
                    metrics = Some(crate::pixels::Metrics {
                        iou: coverage.iou,
                        color: coverage.color,
                        motion: 0.,
                    });
                    row["method"] = json!("coverage_control");
                }
                row["coverage"] = json!(coverage);
            }
            crate::asset_report::lit(&original.data, &image.data);
            let ok = metrics.is_some_and(passes);
            row["passed"] = ok.into();
            row["metrics"] = json!(metrics);
            if !ok {
                if strip {
                    buf = render(stage, parts, atlas, samples, frame, level, StripOwners)?;
                }
                row["regions"] = json!(regions(original, &image, &buf.owner, stage, parts));
            }
            results[view.key()] = row;
            passed &= ok;
            Ok(())
        };
        score(view, path)?;
        if view == View::Unlit
            && let Some((&pose, path)) = selectors.next_if(|&(&v, _)| v == View::Pose(0))
        {
            score(pose, path)?;
        }
    }
    Ok((results, passed))
}

pub(super) fn inspect(
    dir: &Path,
    stage: &Stage,
    parts: &[Part],
    atlas: &[u8],
    reference: Option<&Path>,
) -> Result<Value> {
    let samples = camera();
    let buf = render(
        stage,
        parts,
        atlas,
        &samples,
        0,
        0,
        if reference.is_some() { Score } else { Preview },
    )?;
    let base = buf.resolve(&buf.base);
    fs::write(dir.join("unlit.png"), base.encode()?)?;
    let scoring = reference.map(|path| (path, base));
    let mut previous = buf.resolve(&buf.lit).encode()?;
    fs::write(dir.join("1.png"), &previous)?;
    let attribution = buf.owner;
    drop((buf.base, buf.lit, buf.z));
    for level in 1..parts[0].levels.len() {
        if parts.iter().any(|p| p.levels[level] != p.levels[level - 1]) {
            let lod = render(stage, parts, atlas, &samples, 0, level, Preview)?;
            previous = lod.resolve(&lod.lit).encode()?;
        }
        fs::write(dir.join(format!("lod{level}.png")), &previous)?;
    }
    // Two depth + lit buffers are 1 MiB larger than the first pass.
    // Limit extra vertices and reclaim 2 MiB of expanded camera coordinates.
    // Decode the original offsets in the same lane order.
    let mut parallel = stage.times.len() >= 3
        && rayon::current_num_threads() > 1
        && parts.iter().map(|p| p.uv.len()).sum::<usize>() <= 16384;
    drop(previous);
    let samples = if parallel {
        drop(samples);
        Vec::new()
    } else {
        samples
    };
    let encode = |i, pass| -> Result<Vec<u8>> {
        let pose = render(stage, parts, atlas, &samples, i, 0, pass)?;
        let image = pose.resolve(&pose.lit);
        drop(pose);
        image.encode()
    };
    let save = |i: usize, image: Vec<u8>| fs::write(dir.join(format!("{}.png", i + 1)), image);
    let mut i = 1;
    while i < stage.times.len() {
        if parallel && i + 1 < stage.times.len() {
            // Publish in frame order even when rendering or writing fails.
            let (left, right) = rayon::join(|| encode(i, Preview), || encode(i + 1, Extra));
            save(i, left?)?;
            let image = match right {
                Err(e) if e.is::<SerialPose>() => {
                    parallel = false;
                    encode(i + 1, Preview)?
                }
                other => other?,
            };
            save(i + 1, image)?;
            i += 2;
        } else {
            save(i, encode(i, Preview)?)?;
            i += 1;
        }
    }
    let Some((path, base)) = scoring else {
        return Ok(Value::Null);
    };
    let original = Image::reference(path)?;
    let (metrics, panel, _) = crate::pixels::compare_motion::<true>(&original, &base, None)?;
    fs::write(dir.join("difference.png"), panel.encode()?)?;
    Ok(
        json!({"metrics":metrics,"passed":metrics.iou>=IOU && metrics.color<=COLOR,
       "regions":regions(&original,&base,&attribution,stage,parts)}),
    )
}

#[test]
fn camera_vectors_preserve_all_calibrated_samples() {
    let table = camera();
    for y in 0..S {
        for x in (0..S).step_by(4) {
            let (sx, sy) = sample_quad(x, y);
            assert_eq!(table[(y * S + x) / 4], (sx, sy));
            for lane in 0..4 {
                assert_eq!(Vec2::new(sx[lane], sy[lane]), location(x + lane, y));
            }
        }
    }
}

#[test]
fn particles_cover_calibrated_samples_including_the_filter_halo() {
    let mut stage: Stage = serde_json::from_value(json!({
        "size":1,"tiles":[],"objects":[],"issues":[],
        "center":[0.,0.,0.],"scale":1.,"times":[1],
        "fps":24.,"bones":{},"particles":[[]],"clips":[]
    }))
    .unwrap();
    // Center a tiny disk on a sample outside its nominal grid cell.
    let center = location(255, 253);
    let scale = 8. * 18f32.to_radians().tan() / W as f32;
    let offset = (center - Vec2::splat(W as f32)) * scale;
    stage.particles[0].push(("dot".into(), offset.x, -offset.y, 0., 0.1 * scale));
    let buf = render(&stage, &[], &[], &[], 0, 0, Score).unwrap();
    assert_eq!(buf.owner[253 * S + 255], (u32::MAX, 1));
    for (i, &depth) in buf.z.iter().enumerate() {
        let inside = location(i % S, i / S).distance(center) < 0.1;
        assert_eq!(depth > 0., inside, "sample {i}");
    }
}

#[cfg(test)]
fn triangle_pose(raw: [[i16; 3]; 3]) -> String {
    let bytes: Vec<_> = raw
        .into_iter()
        .flat_map(|[x, y, z]| {
            [x, y, z, 0, 0, i16::MAX]
                .into_iter()
                .flat_map(i16::to_le_bytes)
        })
        .collect();
    BASE64_STANDARD.encode(bytes)
}

#[test]
fn pose_writes_are_ordered_with_and_without_fragment_fallback() {
    let stage: Stage = serde_json::from_value(json!({
        "size":1,"tiles":[],"objects":[],"issues":[],
        "center":[0.,0.,0.],"scale":1.,"times":[1,2,3,4],
        "fps":24.,"bones":{},"particles":[[],[],[],[]],"clips":[]
    }))
    .unwrap();
    // Two coincident, screen-filling translucent triangles require the
    // normal fragment limit. Overlapping transparencies exercise ties.
    let poses = [-12000i16, -6000, 0, 6000]
        .into_iter()
        .map(|tip| triangle_pose([[-32767, -32767, 0], [32767, -32767, 0], [tip, 32767, 0]]))
        .collect();
    let parts = [Part {
        ranges: vec![],
        mesh_collider: false,
        self_distance: None,
        cloth: None,
        skin: None,
        name: "glass".into(),
        double_sided: true,
        material: 0,
        uv: vec![[0.; 2]; 3],
        levels: vec![vec![0, 1, 2, 2, 1, 0]],
        poses,
        keys: vec![1, 2, 3, 4],
    }];
    let camera = camera();
    let dir = std::env::current_exe()
        .unwrap()
        .parent()
        .unwrap()
        .join(format!("test-poses-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let pool = rayon::ThreadPoolBuilder::new()
        .num_threads(2)
        .build()
        .unwrap();
    for alpha in [255, 127] {
        let map = [220, 160, 40, alpha, 128, 128, 255, 0, 255, 0];
        let extra = render(&stage, &parts, &map, &[], 2, 0, Extra);
        if alpha == 255 {
            assert!(extra.is_ok());
        } else {
            assert!(matches!(extra, Err(e) if e.is::<SerialPose>()));
        }
        fs::create_dir(dir.join("2.png")).unwrap();
        assert!(
            pool.install(|| inspect(&dir, &stage, &parts, &map, None))
                .is_err()
        );
        assert!(!dir.join("3.png").exists());
        fs::remove_dir(dir.join("2.png")).unwrap();
        pool.install(|| inspect(&dir, &stage, &parts, &map, None))
            .unwrap();
        let mut previous = fs::read(dir.join("1.png")).unwrap();
        for i in 2..=4 {
            let serial = render(&stage, &parts, &map, &camera, i - 1, 0, Preview).unwrap();
            let expected = serial.resolve(&serial.lit).encode().unwrap();
            assert!(expected != previous);
            assert!(fs::read(dir.join(format!("{i}.png"))).unwrap() == expected);
            previous = expected;
        }
        for name in ["unlit", "1", "2", "3", "4"] {
            fs::remove_file(dir.join(format!("{name}.png"))).unwrap();
        }
    }
    fs::remove_dir(dir).unwrap();
}

#[test]
fn coverage_is_independent_of_light_and_counts_partial_pixels() {
    let black = Image::new(2, 1);
    let white = Image {
        w: 2,
        h: 1,
        data: vec![[255, 255, 255]; 2],
    };
    let all = coverage_metrics(&[4, 2], &[4, 2], &black, &white);
    assert_eq!(all.iou, 1.);
    assert_eq!(all.color, 1.);
    let partial = coverage_metrics(&[4, 0], &[3, 2], &black, &black);
    assert_eq!(partial.iou, 0.5);
    assert_eq!(partial.union_samples, 6);
    assert_eq!(partial.color, 0.);
}

#[test]
fn calibrated_coverage_matches_scalar_at_edges_and_band_boundaries() {
    let stage: Stage = serde_json::from_value(json!({
        "size": 1, "tiles": [{"name":"test","rect":[0,0,1],"double_sided":true}], "objects": [], "issues": [],
        "center": [0., 0., 0.], "scale": 1., "times": [1, 2],
        "fps": 24., "bones": {}, "particles": [[], []], "clips": []
    }))
    .unwrap();
    let raw = [[-16211i16, -27831, 0], [20543, -912, 0], [77, 29100, 0]];
    let parts = [Part {
        ranges: vec![],
        mesh_collider: false,
        self_distance: None,
        cloth: None,
        skin: None,
        name: "edge".into(),
        double_sided: true,
        material: 0,
        uv: vec![[0.; 2]; 3],
        levels: vec![vec![0, 1, 2], vec![2, 1, 0]],
        poses: vec![triangle_pose(raw)],
        keys: vec![1, 1],
    }];
    let camera = camera();
    for alpha in [255, 127] {
        let map = [220, 160, 40, alpha, 128, 128, 255, 0, 255, 0];
        let mut first = render(&stage, &parts, &map, &camera, 0, 0, Score).unwrap();
        let strip = render(&stage, &parts, &map, &camera, 0, 0, Strip);
        if alpha == 255 {
            let strip = strip.unwrap();
            first.ensure_coverage();
            assert_eq!(strip.coverage, first.coverage);
            assert_eq!(strip.ready.unwrap().data, first.resolve(&first.lit).data);
            // Force a miss and compare the attributed face for every region.
            let mut reference = Image::new(W, W);
            reference.data[128 * W + 128] = [0, 0, 255];
            let views = Views([(views::View::Pose(0), Path::new("unused").to_owned())].into());
            let check = |reference: &Image, strip, coverage| {
                score(
                    &views,
                    &stage,
                    &parts,
                    &map,
                    &camera,
                    Some((reference, &first.coverage, coverage)),
                    strip,
                )
                .unwrap()
            };
            let regular = check(&reference, false, false);
            assert!(!regular.1);
            assert_eq!(regular, check(&reference, true, false));
            let peak = &regular.0["1"]["regions"][0];
            assert_eq!(peak["peak"], json!([128, 128]));
            assert_eq!(
                peak["target"],
                json!({"object":"edge","material":"test","triangle":0,"part":0})
            );
            reference.data.fill([255; 3]);
            let white = check(&reference, false, false);
            assert!(!white.1);
            assert_eq!(white, check(&reference, true, false));
            reference.data.fill([0; 3]);
            let dark = check(&reference, true, true);
            assert_eq!(
                dark.0["1"]["brightness"],
                json!({"passed":null,"metrics":null})
            );
            assert_eq!(dark.0["1"]["metrics"]["iou"], 1.);
            assert_eq!(dark, check(&reference, false, true));
            let small = render(&stage, &parts, &map, &camera, 0, 0, StripOwners).unwrap();
            assert_eq!(small.owner.len(), W * W);
            for (i, p) in small.owner.into_iter().enumerate() {
                let j = i / W * 2 * S + i % W * 2;
                let id = [j, j + 1, j + S, j + S + 1]
                    .into_iter()
                    .map(|k| first.owner[k])
                    .find(|r| r.0 != u32::MAX);
                assert_eq!(p, id.unwrap_or((u32::MAX, 0)));
            }
        } else {
            assert!(strip.is_err());
        }
        let later = render(&stage, &parts, &map, &[], 1, 0, Preview).unwrap();
        assert!(later.owner.is_empty() && later.base.is_empty());
        assert_eq!(
            first.resolve(&first.lit).data,
            later.resolve(&later.lit).data
        );
        for level in 0..2 {
            let buf = render(&stage, &parts, &map, &camera, 0, level, Preview).unwrap();
            let [a, b, c] = if level == 0 {
                raw
            } else {
                [raw[2], raw[1], raw[0]]
            };
            let [a, b, c] =
                [a, b, c].map(|p| project(Vec3::from_array(p.map(f32::from)) / 16383.).truncate());
            let (e, f) = (b - a, c - a);
            let area = e.perp_dot(f);
            for (i, &z) in buf.z.iter().enumerate() {
                let d = location(i % S, i / S) - a;
                let q = d.perp_dot(f) / area;
                let r = e.perp_dot(d) / area;
                assert_eq!(
                    z > 0.,
                    q >= 0. && r >= 0. && q + r <= 1.,
                    "sample {i}, level {level}"
                );
                if level == 0 {
                    assert_eq!(first.owner[i].0 == 0, z > 0.);
                }
            }
        }
    }
}
