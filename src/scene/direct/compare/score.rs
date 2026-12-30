use super::{Limits, Region};
use crate::scene::angles::{Target, W};
use anyhow::{Result, ensure};
use serde_json::{Value, json};

const STEP: usize = 8;
const SIDE: usize = W / STEP;
const TILE: usize = STEP * 2;
type Pixel = [u8; 4];

#[derive(Default)]
struct Counts {
    common: usize,
    missing: usize,
    added: usize,
    error: u64,
}

impl Counts {
    fn add(&mut self, a: Pixel, b: Pixel) -> f64 {
        match (a[3], b[3]) {
            (0, 0) => 0.,
            (0, _) => {
                self.added += 1;
                1.
            }
            (_, 0) => {
                self.missing += 1;
                1.
            }
            _ => {
                self.common += 1;
                let diff = (0..3).map(|k| u64::from(a[k].abs_diff(b[k]))).sum::<u64>();
                self.error += diff;
                diff as f64 / 765.
            }
        }
    }

    fn result(&self, limits: &Limits) -> Value {
        let iou = self.common as f64 / (self.common + self.missing + self.added).max(1) as f64;
        let color = if self.common == 0 {
            1.
        } else {
            self.error as f64 / (self.common as f64 * 765.)
        };
        let mut failed = vec![];
        if self.common == 0 {
            failed.push("no_overlap")
        }
        if iou < limits.min_iou {
            failed.push("iou")
        }
        if color > limits.max_color {
            failed.push("color")
        }
        json!({"iou":iou,"color":color,"common_pixels":self.common,"missing_pixels":self.missing,"added_pixels":self.added,"failed_checks":failed})
    }
}

// Compare signed horizontal and vertical contrast within a crop. Coverage is
// an independent channel so that dark geometry carries a silhouette too.
fn crop(region: &Region, a: &[Pixel], b: &[Pixel], limits: &Limits) -> Result<Value> {
    let [x, y, w, h] = region.xywh;
    let mut counts = Counts::default();
    let (mut original, mut output, mut retained) = (0u64, 0u64, 0u64);
    for j in y..y + h {
        for i in x..x + w {
            let at = j * W + i;
            counts.add(a[at], b[at]);
            for offset in [if i > x { 1 } else { 0 }, if j > y { W } else { 0 }] {
                if offset == 0 {
                    continue;
                }
                for c in 0..4 {
                    let delta = |pixels: &[Pixel]| {
                        let d = i32::from(pixels[at][c]) - i32::from(pixels[at - offset][c]);
                        if c == 3 {
                            d * 255
                        } else {
                            d.signum() * (d.abs() - 3).max(0)
                        }
                    };
                    let (p, q) = (delta(a), delta(b));
                    original += u64::from(p.unsigned_abs());
                    output += u64::from(q.unsigned_abs());
                    if p.signum() == q.signum() {
                        retained += u64::from(p.unsigned_abs().min(q.unsigned_abs()))
                    }
                }
            }
        }
    }
    ensure!(
        counts.common + counts.missing > 0,
        "empty source region {}",
        region.name
    );
    let mut result = counts.result(limits);
    let edge = (original > 0).then(|| 2. * retained as f64 / (original + output) as f64);
    if let Some(min) = limits.min_edge_f1 {
        let score =
            edge.ok_or_else(|| anyhow::anyhow!("no source edge contrast for {}", region.name))?;
        if score < min {
            fail(&mut result, "edge_f1")
        }
    }
    result["name"] = region.name.clone().into();
    result["xywh"] = json!(region.xywh);
    result["edge_f1"] = json!(edge);
    result["passed"] = json!(result["failed_checks"] == json!([]));
    Ok(result)
}

fn fail(result: &mut Value, code: &str) {
    result["failed_checks"]
        .as_array_mut()
        .unwrap()
        .push(code.into());
}

pub(super) fn measure(
    name: &str,
    a: &Target,
    b: &Target,
    limits: &Limits,
    regions: &[Region],
) -> Result<(Value, Vec<Pixel>)> {
    let mut counts = Counts::default();
    let mut heat = Vec::with_capacity(W * W);
    let mut cells = vec![0.; SIDE * SIDE];
    let mut depth_pixels = 0;
    for (i, (&p, &q)) in a.pixels.iter().zip(&b.pixels).enumerate() {
        let color = counts.add(p, q);
        let depth = if p[3] & q[3] != 0 {
            let dz = (a.depth[i] - b.depth[i]).abs();
            if dz > 0.005 {
                depth_pixels += 1
            }
            f64::from(((dz - 0.005) / 0.045).clamp(0., 1.))
        } else {
            0.
        };
        let severity = color.max(depth);
        cells[(i / W / STEP) * SIDE + (i % W / STEP)] += severity;
        heat.push(match (p[3], q[3]) {
            (0, 0) => [0; 4],
            (0, _) => [61, 222, 238, 255],
            (_, 0) => [251, 67, 103, 255],
            _ => {
                let t = severity.sqrt();
                [
                    (35. + 220. * t) as u8,
                    (46. + 154. * t) as u8,
                    (66. - 11. * t) as u8,
                    255,
                ]
            }
        });
    }
    // A fixed denominator keeps a single subpixel boundary shift from
    // dominating a mostly empty window. Include all windows, even sparse ones.
    let mut tiles = vec![];
    for y in 0..SIDE - 1 {
        for x in 0..SIDE - 1 {
            let i = y * SIDE + x;
            let mean = (cells[i] + cells[i + 1] + cells[i + SIDE] + cells[i + SIDE + 1])
                / (TILE * TILE) as f64;
            if mean > 0. {
                tiles.push((mean, x * STEP, y * STEP))
            }
        }
    }
    tiles.sort_by(|a, b| b.0.total_cmp(&a.0));
    let detail = tiles.first().map_or(0., |t| t.0);
    let mut hotspots = vec![];
    let mut selected = vec![];
    for (score, x, y) in tiles {
        if selected
            .iter()
            .any(|&(i, j)| x.abs_diff(i) < TILE && y.abs_diff(j) < TILE)
        {
            continue;
        }
        selected.push((x, y));
        hotspots.push(json!({"xywh":[x,y,TILE,TILE],"detail":score}));
        if hotspots.len() == 3 {
            break;
        }
    }
    let mut result = counts.result(limits);
    result["detail"] = detail.into();
    result["hotspots"] = hotspots.into();
    result["depth_changed_pixels"] = depth_pixels.into();
    if detail > limits.max_detail {
        fail(&mut result, "detail")
    }
    let crops = regions
        .iter()
        .filter(|r| r.view == name)
        .map(|r| crop(r, &a.pixels, &b.pixels, limits))
        .collect::<Result<Vec<_>>>()?;
    if crops.iter().any(|c| c["passed"] == false) {
        fail(&mut result, "regions")
    }
    result["regions"] = crops.into();
    result["passed"] = json!(result["failed_checks"] == json!([]));
    Ok((result, heat))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::scene::compare::Options;

    #[test]
    fn a_recess_in_a_black_surface_changes_only_local_depth() -> Result<()> {
        let mut a = Target::review([0, 0, 1]);
        let mut b = Target::review([0, 0, 1]);
        for target in [&mut a, &mut b] {
            target.pixels.fill([0, 0, 0, 1]);
            target.depth.fill(0.);
        }
        for y in 496..512 {
            b.depth[y * W + 496..y * W + 512].fill(-0.06);
        }
        let (view, heat) = measure("front", &a, &b, &Options::default().limits()?, &[])?;
        assert_eq!(view["failed_checks"], json!(["detail"]));
        assert_eq!(view["hotspots"][0]["xywh"], json!([496, 496, 16, 16]));
        assert_eq!(view["depth_changed_pixels"], 256);
        assert_ne!(heat[0], heat[W * W - 1]);
        Ok(())
    }

    #[test]
    fn no_overlap_is_never_a_pass_even_with_loose_thresholds() {
        let limits = Limits {
            min_iou: 0.,
            max_color: 1.,
            max_detail: 1.,
            min_edge_f1: None,
        };
        let mut counts = Counts::default();
        counts.add([0, 0, 0, 1], [0; 4]);
        assert_eq!(
            counts.result(&limits)["failed_checks"],
            json!(["no_overlap"])
        );
    }
}
