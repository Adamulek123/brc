//! Offline review of two decoded GLBs, independent of fit and verification.
mod decode;
mod score;
use crate::{
    asset_report,
    scene::{FIT_COLOR, FIT_IOU, angles::W},
};
use anyhow::{Context, Result, ensure};
use decode::Model;
use serde::Serialize;
use serde_json::{Value, json};
use std::{fs, io::Write, path::Path};

const VIEWS: [(&str, [i32; 3], [i32; 3]); 5] = [
    ("front", [0, 0, 1], [1, -2, 3]),
    ("right", [1, 0, 0], [3, 1, 2]),
    ("top", [0, 1, 0], [-2, 3, 1]),
    ("rear", [-1, 1, -1], [-3, 1, 2]),
    ("underside", [1, -2, 1], [1, 3, -2]),
];

#[derive(Default, clap::Args)]
pub(crate) struct Options {
    /// Minimum silhouette intersection over union, per view and region (0.95).
    #[arg(long, requires = "out")]
    min_iou: Option<f64>,
    /// Maximum mean sRGB error on overlapping pixels (0.06).
    #[arg(long, requires = "out")]
    max_color: Option<f64>,
    /// Maximum 16px local coverage, depth and color error (0.15).
    #[arg(long, requires = "out")]
    max_detail: Option<f64>,
    /// Score a named rectangle in 512px image coordinates. Repeat up to 32 times.
    #[arg(long, requires="out", value_name="VIEW:NAME:X,Y,W,H", value_parser=parse_region)]
    region: Vec<Region>,
    /// Require retained edge contrast in each named region.
    #[arg(long, requires = "region")]
    min_edge_f1: Option<f64>,
}

#[derive(Clone)]
struct Region {
    name: String,
    view: String,
    xywh: [usize; 4],
}

fn parse_region(s: &str) -> Result<Region> {
    let mut fields = s.split(':');
    let view = fields.next().unwrap();
    ensure!(
        VIEWS.iter().any(|v| v.0 == view),
        "expected front, right, top, rear or underside"
    );
    let name = fields.next().context("missing region name")?;
    ensure!(
        (1..=64).contains(&name.len()) && !name.chars().any(char::is_control),
        "invalid region name"
    );
    let xywh = fields
        .next()
        .context("missing region coordinates")?
        .split(',')
        .map(str::parse::<usize>)
        .collect::<Result<Vec<_>, _>>()?;
    let [x, y, w, h]: [usize; 4] = xywh
        .try_into()
        .map_err(|_| anyhow::anyhow!("expected X,Y,W,H"))?;
    ensure!(
        fields.next().is_none()
            && w > 0
            && h > 0
            && x.saturating_add(w) <= W
            && y.saturating_add(h) <= W,
        "region outside 512px view"
    );
    Ok(Region {
        name: name.into(),
        view: view.into(),
        xywh: [x, y, w, h],
    })
}

#[derive(Serialize)]
struct Limits {
    min_iou: f64,
    max_color: f64,
    max_detail: f64,
    min_edge_f1: Option<f64>,
}

impl Options {
    fn limits(&self) -> Result<Limits> {
        ensure!(self.region.len() <= 32, "maximum 32 regions");
        for (i, r) in self.region.iter().enumerate() {
            ensure!(
                !self.region[..i]
                    .iter()
                    .any(|other| r.name == other.name && r.view == other.view),
                "duplicate region {}",
                r.name
            );
        }
        let limits = Limits {
            min_iou: self.min_iou.unwrap_or(FIT_IOU),
            max_color: self.max_color.unwrap_or(FIT_COLOR),
            max_detail: self.max_detail.unwrap_or(0.15),
            min_edge_f1: self.min_edge_f1,
        };
        ensure!(
            [
                limits.min_iou,
                limits.max_color,
                limits.max_detail,
                limits.min_edge_f1.unwrap_or(0.)
            ]
            .iter()
            .all(|v| (0.0..=1.0).contains(v)),
            "comparison thresholds must be finite values in [0,1]"
        );
        Ok(limits)
    }
}

pub(crate) fn capabilities() -> Value {
    json!({"cli":"compare SOURCE.glb OUTPUT.glb --out DIR --json","views":VIEWS.map(|v|v.0),"size":W,
        "backend":"cpu_opaque_base_color","thresholds":Options::default().limits().unwrap()})
}

#[derive(Serialize)]
struct Page<'a> {
    result: &'a Value,
    images: Vec<[String; 3]>,
}

fn picture(mut pixels: Vec<[u8; 4]>) -> Result<String> {
    for pixel in &mut pixels {
        pixel[3] *= 255;
    }
    asset_report::png_data(pixels.as_flattened(), true)
}

pub(crate) fn run(source: &Path, output: &Path, out: &Path, options: &Options) -> Result<Value> {
    let limits = options.limits()?;
    ensure!(
        !out.try_exists()?,
        "--out requires a new comparison directory"
    );
    let a = Model::load(source).with_context(|| format!("source {}", source.display()))?;
    let b = Model::load(output).with_context(|| format!("output {}", output.display()))?;
    let diagonal = (a.hi - a.lo).length();
    let center = a.lo + (a.hi - a.lo) * 0.5;
    let mut failed = vec![];
    // Even geometry entirely outside the viewport must not disappear unnoticed.
    let overflow = (a.lo - b.lo).max(b.hi - a.hi).max_element().max(0.) / diagonal;
    ensure!(
        overflow.is_finite() && overflow < 1e6,
        "output outside numeric comparison range"
    );
    if overflow > 0.05 {
        failed.push("outside_source_bounds")
    }
    let original = &a.info["textures"];
    let candidate = &b.info["textures"];
    if original["varying_base"] == true && candidate["varying_base"] == false {
        failed.push("lost_base_texture");
    }
    let missing_maps: Vec<_> = ["base_color", "normal", "metallic_roughness", "occlusion"]
        .into_iter()
        .filter(|&key| original[key] != 0 && candidate[key] == 0)
        .collect();
    let mut views = vec![];
    let mut images = vec![];
    for (name, primary, backup) in VIEWS {
        // Only a geometrically edge-on or back-facing source can choose
        // another direction. A blank sample of a facing surface is invalid.
        let mut direction = primary;
        let mut before = a.render(direction, center, diagonal)?;
        if !before.face_on {
            direction = backup;
            before = a.render(direction, center, diagonal)?;
            if !before.face_on {
                direction = backup.map(|v| -v);
                before = a.render(direction, center, diagonal)?;
            }
        }
        ensure!(
            before.face_on && before.pixels.iter().any(|p| p[3] != 0),
            "empty source view {name} {direction:?}"
        );
        let after = b.render(direction, center, diagonal)?;
        let (mut view, heat) = score::measure(name, &before, &after, &limits, &options.region)?;
        view["name"] = name.into();
        view["direction"] = json!(direction);
        view["fallback"] = (direction != primary).into();
        if view["passed"] == false {
            failed.push(name)
        }
        views.push(view);
        let (pair, heat) = rayon::join(
            || rayon::join(|| picture(before.pixels), || picture(after.pixels)),
            || asset_report::png_data(heat.as_flattened(), true),
        );
        images.push([pair.0?, pair.1?, heat?]);
    }
    let report = out.join("report.json");
    let html = out.join("index.html");
    let result = json!({"op":"compare","format":"glb","version":1,"backend":"cpu_opaque_base_color",
        "source":a.info,"output":b.info,"size":W,"center":center.to_array(),"diagonal":diagonal,
        "bounds_overflow":overflow,"missing_maps":missing_maps,"views":views,"thresholds":limits,
        "gate_passed":failed.is_empty(),"failed_checks":failed,"report":report,"html":html});
    let page = asset_report::page(
        "BRC · GLB comparison",
        &Page {
            result: &result,
            images,
        },
        include_str!("../../../scripts/asset_report/compare.js"),
        include_str!("../../../scripts/asset_report/compare.css"),
    )?;
    if let Some(parent) = out.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::create_dir(out).context("--out requires a new comparison directory")?;
    // The machine-readable result is published last. Never replace prior evidence.
    fs::File::create_new(&html)?.write_all(page.as_bytes())?;
    fs::File::create_new(&report)?.write_all(&serde_json::to_vec_pretty(&result)?)?;
    Ok(result)
}
