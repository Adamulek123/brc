//! Source-only orthographic checks for static fits. These never read benchmark
//! references. Keep five compact controls, one depth buffer and one trial live.
use super::{BASE64_STANDARD, Part, Result, Value, decode_vertex, ensure, json, raster};
use base64::Engine as _;
use glam::{Vec2, Vec3};

pub(super) const W: usize = 512;
const VIEWS: [([i32; 3], [i32; 3]); 5] = [
    ([1, 0, 0], [1, -2, 3]),
    ([0, 1, 0], [3, 1, -2]),
    ([0, 0, 1], [-2, 3, 1]),
    ([1, 1, 1], [2, 1, 3]),
    ([-2, 1, 1], [1, 3, 2]),
];

pub(crate) fn policy() -> Value {
    json!({"method":"opaque_base_color","color_space":"srgb8","size":W,"directions":VIEWS.map(|x|x.0),
    "edge_on_fallback":VIEWS.map(|x|x.1),"iou_min":raster::IOU,"color_max":raster::COLOR})
}

// Alpha is a coverage bit. A black surface counts fully. Interpolate in linear light
// and compare displayed sRGB, matching the independent base-color check.
type Pixel = [u8; 4];
fn pixel(rgb: Vec3) -> Pixel {
    let [r, g, b] = rgb
        .clamp(Vec3::ZERO, Vec3::ONE)
        .to_array()
        .map(|c| (255. * crate::srgb(c) + 0.5) as u8);
    [r, g, b, 1]
}
pub(super) struct Target {
    axes: glam::Mat3,
    direction: [i32; 3],
    pub(super) depth: Vec<f32>,
    pub(super) pixels: Vec<Pixel>,
    pub(super) cull: bool,
    nondegenerate: bool,
    pub(super) face_on: bool,
    remaining: usize,
}
impl Target {
    fn new(direction: [i32; 3]) -> Self {
        let n = Vec3::from_array(direction.map(|x| x as f32)).normalize();
        let right = n
            .cross(if direction[2] == 0 { Vec3::Z } else { Vec3::Y })
            .normalize();
        let scale = W as f32 / 7.;
        Self {
            direction,
            cull: false,
            axes: glam::Mat3::from_cols(right * scale, n.cross(right) * scale, n).transpose(),
            depth: vec![f32::NEG_INFINITY; W * W],
            pixels: vec![[0; 4]; W * W],
            nondegenerate: false,
            face_on: false,
            remaining: 256 * 1024 * 1024,
        }
    }
    // Review uses glTF world axes, Y up, with depth in source diagonals.
    pub(super) fn review(direction: [i32; 3]) -> Self {
        let n = Vec3::from_array(direction.map(|x| x as f32)).normalize();
        let up = if n.y.abs() == 1. {
            Vec3::NEG_Z
        } else {
            Vec3::Y
        };
        let right = up.cross(n).normalize();
        let scale = W as f32 * 0.9;
        Self {
            axes: glam::Mat3::from_cols(right * scale, right.cross(n) * scale, n).transpose(),
            ..Self::new(direction)
        }
    }
    pub(super) fn draw(
        &mut self,
        indices: &[u32],
        uv: &[[f32; 2]],
        point: impl Fn(usize) -> Vec3,
        sample: impl Fn(Vec2, [usize; 3], Vec3) -> Vec3,
    ) -> Result<()> {
        for tri in indices.chunks_exact(3) {
            let ids = [tri[0] as usize, tri[1] as usize, tri[2] as usize];
            let points = ids.map(&point);
            // Match the independent renderer's angular test. Tiny floating
            // point rotations can make an edge-on plane project to a sliver.
            if !self.face_on {
                let [a, b, c] = points.map(|v| v.as_dvec3());
                let normal = (b - a).cross(c - a);
                let dir = glam::DVec3::from_array(self.direction.map(f64::from));
                let length = normal.length();
                self.nondegenerate |= length > 0.;
                let facing = normal.dot(dir);
                self.face_on =
                    (!self.cull || facing > 0.) && facing.abs() > 1e-6 * dir.length() * length;
            }
            let [a, b, c] = points.map(|p| self.axes * p);
            let (u, v) = ((b - a).truncate(), (c - a).truncate());
            let det = u.perp_dot(v);
            if det.abs() <= 1e-8 || (self.cull && det > 0.) {
                continue;
            }
            let center = Vec2::splat((W - 1) as f32 * 0.5);
            let origin = a.truncate() + center;
            let lo = (a.min(b).min(c).truncate() + center).ceil().max(Vec2::ZERO);
            let hi = (a.max(b).max(c).truncate() + center)
                .floor()
                .min(Vec2::splat((W - 1) as f32));
            if lo.x > hi.x || lo.y > hi.y {
                continue;
            }
            let [x0, y0] = lo.to_array().map(|x| x as usize);
            let [x1, y1] = hi.to_array().map(|x| x as usize);
            let cost = (1 + x1 - x0) * (1 + y1 - y0);
            ensure!(
                cost <= self.remaining,
                "multi-angle raster work limit exceeded"
            );
            self.remaining -= cost;
            let [s, t, r] = ids.map(|i| Vec2::from_array(uv[i]));
            for y in y0..=y1 {
                for x in x0..=x1 {
                    let delta = Vec2::new(x as f32, y as f32) - origin;
                    let j = delta.perp_dot(v) / det;
                    let k = u.perp_dot(delta) / det;
                    if j < 0. || k < 0. || j + k > 1. {
                        continue;
                    }
                    let at = y * W + x;
                    let z = a.z + j * (b.z - a.z) + k * (c.z - a.z);
                    if z > self.depth[at] {
                        self.depth[at] = z;
                        self.pixels[at] = pixel(sample(
                            s + j * (t - s) + k * (r - s),
                            ids,
                            Vec3::new(1. - j - k, j, k),
                        ));
                    }
                }
            }
        }
        Ok(())
    }
    fn packed(&mut self, parts: &[Part], atlas: &[u8], size: usize) -> Result<()> {
        let lut = super::direct::decode_table();
        let texel = |x: usize, y: usize| {
            let i = (x + y * size) * 10;
            Vec3::new(
                lut[atlas[i] as usize],
                lut[atlas[i + 1] as usize],
                lut[atlas[i + 2] as usize],
            )
        };
        let sample = |uv: Vec2, _, _| {
            let at = (uv * size as f32 - Vec2::splat(0.5))
                .clamp(Vec2::ZERO, Vec2::splat((size - 1) as f32));
            let (x, y) = (at.x as usize, at.y as usize);
            let row = |j| texel(x, j).lerp(texel((x + 1).min(size - 1), j), at.x - x as f32);
            row(y).lerp(row((y + 1).min(size - 1)), at.y - y as f32)
        };
        for part in parts {
            let bytes = BASE64_STANDARD.decode(&part.poses[part.keys[0] - 1])?;
            self.draw(
                &part.levels[0],
                &part.uv,
                |i| decode_vertex(&bytes[12 * i..]).0,
                sample,
            )?;
        }
        Ok(())
    }
}
pub(super) struct Controls {
    images: Vec<([i32; 3], Vec<Pixel>)>,
    source: &'static str,
}

fn metrics(original: &[Pixel], output: &[Pixel]) -> (f64, f64) {
    let (mut union, mut common, mut error) = (0, 0, 0u64);
    for (a, b) in original.iter().zip(output) {
        if a[3] | b[3] == 0 {
            continue;
        }
        union += 1;
        if a[3] & b[3] != 0 {
            common += 1;
            for k in 0..3 {
                error += u64::from(a[k].abs_diff(b[k]));
            }
        }
    }
    if common == 0 {
        return (0., 1.);
    }
    (
        common as f64 / union as f64,
        error as f64 / (common as f64 * 3. * 255.),
    )
}
impl Controls {
    pub(super) fn build(
        source: &'static str,
        draw: impl Fn(&mut Target) -> Result<()>,
    ) -> Result<Self> {
        let mut images = Vec::new();
        for (dir, backup) in VIEWS {
            let mut view = Target::new(dir);
            draw(&mut view)?;
            if view.nondegenerate && !view.face_on && !view.pixels.iter().any(|p| p[3] != 0) {
                view = Target::new(backup);
                draw(&mut view)?;
            }
            ensure!(
                view.pixels.iter().any(|p| p[3] != 0),
                "empty multi-angle source view {:?}",
                view.direction
            );
            images.push((view.direction, view.pixels));
        }
        Ok(Self { images, source })
    }
    pub(super) fn check(&self, parts: &[Part], atlas: &[u8], size: usize) -> Result<Value> {
        let mut views = Vec::new();
        let mut passed = true;
        for (direction, reference) in &self.images {
            let mut view = Target::new(*direction);
            view.packed(parts, atlas, size)?;
            crate::asset_report::angle(*direction, reference, &view.pixels);
            let (iou, color) = metrics(reference, &view.pixels);
            passed = iou >= raster::IOU && color <= raster::COLOR;
            views.push(json!({"direction":direction,"iou":iou,"color":color,"passed":passed}));
            if !passed {
                break;
            }
        }
        Ok(json!({"source":self.source,"passed":passed,"views":views}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn coverage_includes_black_and_rejects_empty_or_changed_surfaces() {
        let black = pixel(Vec3::ZERO);
        let empty = [0; 4];
        assert_eq!(metrics(&[black, black], &[black, empty]), (0.5, 0.));
        assert_eq!(metrics(&[black], &[empty]), (0., 1.));
        assert_eq!(metrics(&[black], &[pixel(Vec3::ONE)]), (1., 1.));
        assert!(metrics(&[black], &[pixel(Vec3::splat(0.04))]).1 > 0.21);
    }
    #[test]
    fn work_limit_stops_before_sampling() {
        let mut target = Target::new([0, 0, 1]);
        target.remaining = 1;
        let result = target.draw(
            &[0, 1, 2],
            &[[0.; 2]; 3],
            |i| [Vec3::ZERO, Vec3::X, Vec3::Y][i],
            |_, _, _| panic!("over-budget triangle sampled"),
        );
        assert!(result.unwrap_err().to_string().contains("work limit"));
    }
    #[test]
    fn edge_on_plane_uses_source_only_fallback() -> Result<()> {
        let c = Controls::build("test", |t| {
            t.draw(
                &[0, 1, 2],
                &[[0.; 2]; 3],
                |i| [Vec3::ZERO, Vec3::X, Vec3::Y][i],
                |_, _, _| Vec3::ONE,
            )
        })?;
        assert_eq!(c.images[0].0, VIEWS[0].1);
        assert_eq!(c.images[2].0, VIEWS[2].0);
        assert!(Controls::build("test", |_| Ok(())).is_err());
        let sliver = |tilt: f32| {
            Controls::build("test", |t| {
                t.draw(
                    &[0, 1, 2],
                    &[[0.; 2]; 3],
                    |i| [Vec3::ZERO, Vec3::Y, Vec3::new(1., 0., tilt)][i],
                    |_, _, _| Vec3::ONE,
                )
            })
        };
        assert_eq!(sliver(1e-7)?.images[0].0, VIEWS[0].1);
        // An empty but genuinely facing surface must never get a better angle.
        assert!(sliver(1e-4).is_err());
        Ok(())
    }
}
