//! Fit one opaque atlas from source-space radiance, independent of validation cameras.
use super::{Image, Stage, sample};
use anyhow::{Result, ensure};
use rayon::prelude::*;
use std::path::Path;

// Measured gray ramp in the neutral Studio profile. Invert monotonic response.
fn inverse(target: u8) -> u8 {
    const Y: [u8; 34] = [
        0, 0, 6, 16, 26, 36, 44, 53, 61, 68, 76, 84, 91, 99, 107, 114, 122, 130, 139, 147, 155,
        164, 172, 181, 189, 197, 206, 215, 223, 231, 239, 246, 254, 255,
    ];
    if target == 0 {
        return 0;
    }
    let i = Y.partition_point(|&y| y < target);
    let x = |j: usize| (j as f32 * 8. - 4.).clamp(0., 255.);
    (x(i - 1) + (x(i) - x(i - 1)) * f32::from(target - Y[i - 1]) / f32::from(Y[i] - Y[i - 1]))
        .round() as u8
}

// NDF peak normalized to 1. The half vector rotates by half the view
// angle. These are effective widths under finite lights and tone mapping.
const COUNT: usize = 32;
const WIDTHS: usize = 19;
const BINS: usize = 256;
const STEP: usize = BINS / COUNT;
type Table = [[u8; BINS]; WIDTHS];
type Lobes = [[u8; 5]; 3];

fn kernels() -> Table {
    std::array::from_fn(|w| {
        let alpha2 = (0.18 + 0.06 * w as f32).powi(4);
        std::array::from_fn(|i| {
            // A sharply reflected rectangular area light has a plateau.
            if w >= 12 {
                let half = 4. + (w - 12) as f32 * 2.;
                let d = i.min(BINS - i) as f32;
                return (255. * (0.5 + (half - d) / 5.).clamp(0., 1.)).round() as u8;
            }
            let sin2 = (std::f32::consts::PI * i as f32 / BINS as f32)
                .sin()
                .powi(2);
            (255. * (alpha2 / (alpha2 + (1. - alpha2) * sin2)).powi(2)).round() as u8
        })
    })
}

// Matching pursuit. Find the strongest correlation over the visible arc,
// then refine direction. Solve nonnegative RGB gains for each width.
fn solve(colors: [[u8; 3]; COUNT], visible: &[usize], table: &Table) -> ([u8; 3], Lobes) {
    let base = std::array::from_fn(|c| {
        let mut values = [0; COUNT];
        for (i, &j) in visible.iter().enumerate() {
            values[i] = colors[j][c];
        }
        *values[..visible.len()]
            .select_nth_unstable(visible.len() / 8)
            .1
    });
    let mut lobes = Lobes::default();
    let mut residual =
        colors.map(|rgb| std::array::from_fn::<_, 3, _>(|i| rgb[i] as f32 - base[i] as f32));
    // Refit once with the other lobes held fixed. Retain signed errors so
    // overlapping glints don't add excess energy to a broad reflection.
    for refine in [false, true] {
        for lobe in &mut lobes {
            let adjust =
                |residual: &mut [[f32; 3]; COUNT], [phase, w, r, g, b]: [u8; 5], sign: f32| {
                    for &j in visible {
                        let k = table[w as usize][(phase as usize + BINS - j * STEP) % BINS] as f32
                            * sign
                            / 255.;
                        for (x, gain) in residual[j].iter_mut().zip([r, g, b]) {
                            *x += k * gain as f32;
                        }
                    }
                };
            if refine {
                if lobe[2..] == [0; 3] {
                    continue;
                }
                adjust(&mut residual, *lobe, 1.);
            }
            let intensity = |j: usize| residual[j].iter().map(|&x| x.max(0.) as u32).sum::<u32>();
            if visible.iter().copied().map(intensity).max().unwrap() < 36 {
                if refine {
                    *lobe = [0; 5];
                    continue;
                }
                break;
            }
            let mut best = 0.;
            let trial = |phase: usize, best: &mut f32, lobe: &mut [u8; 5]| {
                for (w, kernel) in table.iter().enumerate() {
                    let mut norm = 0.;
                    let mut dot = [0.; 3];
                    for &j in visible {
                        let k = kernel[(phase - j * STEP) % BINS] as f32 / 255.;
                        norm += k * k;
                        for (d, x) in dot.iter_mut().zip(residual[j]) {
                            *d += k * x;
                        }
                    }
                    let gain = dot.map(|x| (x / norm.max(1e-6_f32)).clamp(0., 255.));
                    let score = dot
                        .iter()
                        .zip(gain)
                        .map(|(d, a)| a * (2. * d - a * norm))
                        .sum();
                    if score > *best {
                        *best = score;
                        let [r, g, b] = gain.map(|v| v.round() as u8);
                        *lobe = [phase as u8, w as u8, r, g, b];
                    }
                }
            };
            if !refine {
                for &j in visible {
                    trial(j * STEP + BINS, &mut best, lobe);
                }
            }
            let center = lobe[0] as usize + BINS;
            for phase in center - STEP / 2..=center + STEP / 2 {
                if phase != center || refine {
                    trial(phase, &mut best, lobe);
                }
            }
            adjust(&mut residual, *lobe, -1.);
        }
    }
    (base, lobes)
}

fn estimate(
    images: &[Image],
    probes: &[[f32; 3]],
    pixel: usize,
    vertex: [f32; 6],
    table: &Table,
) -> ([u8; 3], Lobes) {
    let mut visible = [0; COUNT];
    let mut colors = [[0; 3]; COUNT];
    let mut len = 0;
    for (j, p) in probes.iter().enumerate() {
        let facing: f32 = (0..3).map(|i| (p[i] - vertex[i]) * vertex[i + 3]).sum();
        if facing > 0. {
            visible[len] = j;
            colors[j] = images[j].data[pixel].map(inverse);
            len += 1;
        }
    }
    if len == 0 {
        return (images[0].data[pixel].map(inverse), Lobes::default());
    }
    solve(colors, &visible[..len], table)
}

pub(super) fn fit(stage: &Stage, root: &Path) -> Result<(Vec<u8>, Option<serde_json::Value>)> {
    let n = stage.size;
    ensure!(
        stage.times.len() == 1 && stage.probes.len() == COUNT && n <= 512,
        "lighting fit requires one frame, 32 probes and a maximum atlas size of 512"
    );
    let mut images = vec![];
    for i in 0..stage.probes.len() {
        let img = Image::read(&root.join(format!("probe-{i}.png")))?;
        ensure!(img.w == n && img.h == n, "invalid probe resolution");
        images.push(img);
    }
    let mut atlas = vec![0; n * n * 10];
    let table = kernels();
    let mut lobes = vec![Lobes::default(); n * n];
    let mut surface = vec![[0.; 6]; n * n];
    let mut frontier = vec![];
    for obj in stage.objects.iter() {
        let vertices = sample(
            root,
            obj.samples[0],
            obj.uv.len(),
            stage.center,
            stage.scale,
        )?;
        for g in &obj.groups {
            for ids in g.indices.chunks_exact(3) {
                let [a, b, c] = [ids[0], ids[1], ids[2]].map(|i| i as usize);
                let [[x, y], [bx, by], [cx, cy]] =
                    [a, b, c].map(|i| obj.uv[i].map(|t| t * n as f32 - 0.5));
                let (u, v, s, t) = (bx - x, by - y, cx - x, cy - y);
                let det = u * t - v * s;
                if det.abs() < 1e-7 {
                    continue;
                }
                for j in y.min(by).min(cy).ceil() as usize..=y.max(by).max(cy) as usize {
                    for i in x.min(bx).min(cx).ceil() as usize..=x.max(bx).max(cx) as usize {
                        let dx = i as f32 - x;
                        let dy = j as f32 - y;
                        let l = (dx * t - dy * s) / det;
                        let m = (dy * u - dx * v) / det;
                        if l < 0. || m < 0. || l + m > 1. {
                            continue;
                        }
                        let k = j * n + i;
                        surface[k] = std::array::from_fn(|q| {
                            vertices[a][q] * (1. - l - m) + vertices[b][q] * l + vertices[c][q] * m
                        });
                        if atlas[10 * k + 3] == 0 {
                            atlas[10 * k + 3] = 255;
                            frontier.push(k);
                        }
                    }
                }
            }
        }
    }
    ensure!(!frontier.is_empty(), "no rasterizable UV triangles");
    atlas
        .par_chunks_exact_mut(10)
        .zip(lobes.par_iter_mut())
        .enumerate()
        .for_each(|(k, (pixel, spec))| {
            if pixel[3] != 0 {
                let (rgb, fit) = estimate(&images, &stage.probes, k, surface[k], &table);
                pixel[..3].copy_from_slice(&rgb);
                *spec = fit;
            }
        });
    drop(images);
    drop(surface);
    // Extend into gutters before Studio creates mipmaps.
    let mut start = 0;
    for _ in 0..6 {
        let end = frontier.len();
        for i in start..end {
            let k = frontier[i];
            for j in [k.wrapping_sub(n), k + n, k.wrapping_sub(1), k + 1] {
                if j >= n * n || k.abs_diff(j) == 1 && j / n != k / n || atlas[10 * j + 3] != 0 {
                    continue;
                }
                atlas.copy_within(10 * k..10 * k + 10, 10 * j);
                lobes[j] = lobes[k];
                frontier.push(j);
            }
        }
        start = end;
    }
    for p in atlas.chunks_exact_mut(10) {
        p[3..].copy_from_slice(&[255, 128, 128, 255, 0, 255, 0]);
    }
    use base64::prelude::*;
    let mut data = vec![];
    for (i, layers) in lobes.iter().enumerate() {
        for l in layers {
            if l[2..] == [0; 3] {
                continue;
            }
            data.extend((i as u32 * 4).to_le_bytes());
            data.extend(l);
        }
    }
    let axis = |j: usize| -> [f32; 3] {
        std::array::from_fn(|i| (stage.probes[j][i] - stage.probes[j + COUNT / 2][i]) * 0.5)
    };
    let origin: [f32; 3] =
        std::array::from_fn(|i| (stage.probes[0][i] + stage.probes[COUNT / 2][i]) * 0.5);
    Ok((
        atlas,
        Some(
            serde_json::json!({"origin":origin, "x":axis(0),"y":axis(COUNT/4),"kernels":BASE64_STANDARD.encode(table.as_flattened()),"lobes":BASE64_STANDARD.encode(data)}),
        ),
    ))
}

#[test]
fn response_is_monotone() {
    assert_eq!(inverse(0), 0);
    assert_eq!(inverse(255), 255);
    assert!((1..=255).all(|x| inverse(x) >= inverse(x - 1)));
}

#[test]
fn constant_color_needs_no_lobes() {
    let c = [64, 80, 40];
    assert_eq!(
        solve([c; COUNT], &[0, 2, 5, 9], &kernels()),
        (c, Lobes::default())
    );
}

#[test]
fn recover_glossy_reflection_across_orbit_seam() {
    let table = kernels();
    let samples = std::array::from_fn(|j| {
        let k = table[4][(255 + 256 - j * 8) % 256];
        [k, k / 2, 0]
    });
    let visible: Vec<_> = (0..COUNT).collect();
    let (base, lobes) = solve(samples, &visible, &table);
    assert_eq!(base, [0; 3]);
    let [angle, width, r, g, b] = lobes[0];
    assert_eq!((angle, width), (255, 4));
    assert!(r >= 253 && (125..=129).contains(&g) && b == 0);
    assert_eq!(lobes[1..], [[0; 5]; 2]);
}
