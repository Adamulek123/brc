//! Render the packed, quantized scene, then attribute errors in a separate pass.
use super::*;
use glam::{Vec2, Vec3};

pub(super) fn degenerate(v: &[[f32; 6]], ids: &[u32]) -> bool {
    let p = |i: usize| Vec3::from_slice(&v[ids[i] as usize]);
    (p(1) - p(0)).cross(p(2) - p(0)).length_squared() < 1e-22
}

fn decode(data: &str) -> Result<Vec<(Vec3, Vec3)>> {
    let buf = BASE64_STANDARD.decode(data)?;
    Ok(buf
        .chunks_exact(12)
        .map(|p| {
            let v = |i| i16::from_le_bytes([p[i], p[i + 1]]) as f32;
            (
                Vec3::new(v(0), v(2), v(4)) / 16383.,
                Vec3::new(v(6), v(8), v(10)) / 32767.,
            )
        })
        .collect())
}

fn color(tex: &[u8], n: Vec3, t: Vec3, b: Vec3) -> (Vec3, Vec3, f32) {
    let c = Vec3::new(tex[0] as f32, tex[1] as f32, tex[2] as f32);
    let bump = Vec3::new(tex[4] as f32, tex[5] as f32, tex[6] as f32) / 127.5 - Vec3::ONE;
    let n = (t * bump.x + b * bump.y + n * bump.z).normalize_or_zero();
    let metal = tex[7] as f32 / 255.;
    let rough = tex[8] as f32 / 255.;
    let l = Vec3::new(-0.4, 0.65, 0.65).normalize();
    let h = (l + Vec3::Z).normalize();
    let spec = n.dot(h).max(0.).powf(2. + 96. * (1. - rough).powi(2));
    let diffuse = (0.45 + 0.55 * n.dot(l).max(0.)) * (1. - metal * 0.4);
    let shaded = c * diffuse + Vec3::splat(35.).lerp(c, metal) * spec;
    let lit = shaded.lerp(c, tex[9] as f32 / 255.);
    (c, lit, tex[3] as f32 / 255.)
}

const W: usize = 256;
const S: usize = W * 2;
// The same independently calibrated Cycles screen-space camera as the original suite.
// Each 2x2 block holds four actual sample locations, including the filter halo.
fn location(x: usize, y: usize) -> Vec2 {
    const OFFSETS: &[u8; W * W * 8] = include_bytes!("../../camera/cycles4.bin");
    let k = (y / 2 * W + x / 2) * 8 + (y % 2 * 2 + x % 2) * 2;
    let axis = |v: usize, q: u8| (v / 2 * 2 + 1) as f32 + q as i8 as f32 / 42.;
    Vec2::new(axis(x, OFFSETS[k]), axis(y, OFFSETS[k + 1]))
}
struct Buffer {
    base: Vec<Vec3>,
    lit: Vec<Vec3>,
    z: Vec<f32>,
    owner: Vec<(u32, u32)>,
}
impl Buffer {
    fn new() -> Self {
        Self {
            base: vec![Vec3::ZERO; S * S],
            lit: vec![Vec3::ZERO; S * S],
            z: vec![0.; S * S],
            owner: vec![(u32::MAX, 0); S * S],
        }
    }
    fn resolve(&self, data: &[Vec3]) -> Image {
        let mut out = Image::new(W, W);
        for (i, p) in out.data.iter_mut().enumerate() {
            let j = i / W * 2 * S + i % W * 2;
            let square = |v: Vec3| v * v;
            *p = ((square(data[j])
                + square(data[j + 1])
                + square(data[j + S])
                + square(data[j + S + 1]))
                * 0.25)
                .to_array()
                .map(|x| x.sqrt().round() as u8);
        }
        out
    }
}
fn project(p: Vec3) -> Vec3 {
    let z = 1. / (8. - p.z);
    let f = W as f32 / (18f32.to_radians().tan());
    Vec3::new(W as f32 + p.x * f * z, W as f32 - p.y * f * z, z)
}
fn render(
    stage: &Stage,
    parts: &[Part],
    atlas: &[u8],
    frame: usize,
    level: usize,
) -> Result<Buffer> {
    let mut out = Buffer::new();
    use rayon::prelude::*;
    let side = stage.size;
    let decoded = parts
        .iter()
        .map(|p| decode(&p.poses[p.keys[frame] - 1]))
        .collect::<Result<Vec<_>>>()?;
    // Each band owns its z buffer. Keep translucent scenes in one band to
    // preserve sorting at ties and enforce the global fragment limit.
    let height = if atlas.chunks_exact(10).all(|p| p[3] == 255)
        && parts.iter().map(|p| p.levels[level].len()).sum::<usize>() <= 90000
    {
        S / 4
    } else {
        S
    };
    let band = height * S;
    let mut bands = out
        .z
        .par_chunks_mut(band)
        .zip(out.base.par_chunks_mut(band))
        .zip(out.lit.par_chunks_mut(band))
        .zip(out.owner.par_chunks_mut(band))
        .enumerate()
        .map(|(index, (((depth, bases), lights), owners))| -> Result<_> {
            let mut translucent = Vec::new();
            let first = index * height;
            let last = first + height;
            for (id, (part, verts)) in parts.iter().zip(&decoded).enumerate() {
                for (face, tri) in part.levels[level].chunks_exact(3).enumerate() {
                    let [i, j, k] = [tri[0], tri[1], tri[2]].map(|x| x as usize);
                    let [(a, na), (b, nb), (c, nc)] = [i, j, k].map(|i| verts[i]);
                    let [u, v, w] = [i, j, k].map(|i| Vec2::from_array(part.uv[i]));
                    let det = (v - u).perp_dot(w - u).signum();
                    let tangent =
                        (((b - a) * (w - u).y - (c - a) * (v - u).y) * det).normalize_or_zero();
                    let bitangent =
                        (((c - a) * (v - u).x - (b - a) * (w - u).x) * det).normalize_or_zero();
                    let [pa, pb, pc] = [a, b, c].map(project);
                    let e = (pb - pa).truncate();
                    let f = (pc - pa).truncate();
                    let area = e.perp_dot(f);
                    if area.abs() < 1e-7 || (!part.double_sided && area > 0.) {
                        continue;
                    }
                    let lo = pa.min(pb).min(pc) - Vec3::splat(4.);
                    let hi = pa.max(pb).max(pc) + Vec3::splat(4.);
                    let rows = (lo.y as usize).max(first)..(hi.y.ceil() as usize).min(last);
                    if rows.is_empty() {
                        continue;
                    }
                    for y in rows {
                        for x in lo.x as usize..(hi.x.ceil() as usize).min(S) {
                            let d = location(x, y) - pa.truncate();
                            let q = d.perp_dot(f) / area;
                            let r = e.perp_dot(d) / area;
                            if q < 0. || r < 0. || q + r > 1. {
                                continue;
                            }
                            let bary = Vec3::new(1. - q - r, q, r) * Vec3::new(pa.z, pb.z, pc.z);
                            let z = bary.element_sum();
                            let m = (y - first) * S + x;
                            if z <= depth[m] {
                                continue;
                            }
                            let weights = bary / z;
                            let tex = (u * weights.x + v * weights.y + w * weights.z) * side as f32;
                            let p = ((tex.y as usize).min(side - 1) * side
                                + (tex.x as usize).min(side - 1))
                                * 10;
                            let normal = (na * weights.x + nb * weights.y + nc * weights.z)
                                .normalize_or_zero();
                            let (base, lit, alpha) =
                                color(&atlas[p..p + 10], normal, tangent, bitangent);
                            if alpha == 0. {
                                continue;
                            }
                            if alpha < 1. {
                                ensure!(
                                    translucent.len() < 4_000_000,
                                    "too many transparent fragments"
                                );
                                translucent.push((z, first * S + m, base, lit, alpha, id, face));
                                continue;
                            }
                            depth[m] = z;
                            owners[m] = (id as u32, face as u32);
                            bases[m] = base;
                            lights[m] = lit;
                        }
                    }
                }
            }
            Ok(translucent)
        })
        .collect::<Result<Vec<_>>>()?;
    let mut translucent = bands.pop().unwrap();
    for (_, x, y, z, r) in &stage.particles[frame] {
        let p = project(Vec3::new(*x, *y, *z));
        let radius = r * p.z * W as f32 / 18f32.to_radians().tan();
        for y in (p.y - radius) as usize..((p.y + radius).ceil() as usize).min(S) {
            for x in (p.x - radius) as usize..((p.x + radius).ceil() as usize).min(S) {
                let j = y * S + x;
                if p.z > out.z[j]
                    && (Vec2::new(x as f32 + 0.5, y as f32 + 0.5) - p.truncate()).length_squared()
                        < radius * radius
                {
                    out.base[j] = Vec3::splat(255.);
                    out.lit[j] = out.base[j];
                    out.owner[j] = (u32::MAX, 1);
                    out.z[j] = p.z;
                }
            }
        }
    }
    translucent.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
    for (z, m, base, lit, alpha, id, face) in translucent {
        if z > out.z[m] {
            let blend = |a: Vec3, b: Vec3| (a.powf(2.2).lerp(b.powf(2.2), alpha)).powf(1. / 2.2);
            out.base[m] = blend(out.base[m], base);
            out.lit[m] = blend(out.lit[m], lit);
            out.owner[m] = (id as u32, face as u32);
            out.z[m] = z;
        }
    }
    Ok(out)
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
        let target=[j,j+1,j+S,j+S+1].into_iter().find_map(|k|{
            let (part,face)=owners[k];
            parts.get(part as usize).map(|p|json!({"object":p.name,"material":stage.tiles[p.material].name,"triangle":face,"part":part}))
        });
        json!({"xywh":[i%16*16,i/16*16,16,16],"absolute_rgb_error":err,"peak":[peak%W,peak/W],"target":target})
    }).collect()
}

pub(super) fn inspect(
    dir: &Path,
    stage: &Stage,
    parts: &[Part],
    atlas: &[u8],
    reference: Option<&Path>,
) -> Result<Value> {
    let buf = render(stage, parts, atlas, 0, 0)?;
    let base = buf.resolve(&buf.base);
    fs::write(dir.join("unlit.png"), base.encode()?)?;
    let mut previous = buf.resolve(&buf.lit).encode()?;
    fs::write(dir.join("1.png"), &previous)?;
    let attribution = buf.owner;
    drop((buf.base, buf.lit, buf.z));
    for level in 1..parts[0].levels.len() {
        if parts.iter().any(|p| p.levels[level] != p.levels[level - 1]) {
            let lod = render(stage, parts, atlas, 0, level)?;
            previous = lod.resolve(&lod.lit).encode()?;
        }
        fs::write(dir.join(format!("lod{level}.png")), &previous)?;
    }
    for i in 1..stage.times.len() {
        let pose = render(stage, parts, atlas, i, 0)?;
        fs::write(
            dir.join(format!("{}.png", i + 1)),
            pose.resolve(&pose.lit).encode()?,
        )?;
    }
    let Some(path) = reference else {
        return Ok(Value::Null);
    };
    let original = Image::read(path)?;
    let (metrics, panel) = crate::pixels::compare::<true>(&original, &base, None)?;
    fs::write(dir.join("difference.png"), panel.encode()?)?;
    Ok(
        json!({"metrics":metrics,"passed":metrics.iou>=0.95 && metrics.color<=0.06,
       "regions":regions(&original,&base,&attribution,stage,parts)}),
    )
}
