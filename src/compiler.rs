//! Converts an evaluated Blender snapshot to an indexed Roblox mesh.
//! This module never receives a reference image or case name.
use crate::pixels::Image;
use anyhow::{Result, ensure};
use base64::prelude::*;
use serde::{Deserialize, Serialize};
use std::fmt;
mod shadows;

type Point = [f32; 3];
#[derive(Deserialize)]
pub struct Source {
    meshes: Vec<Mesh>,
    lights: Vec<Light>,
    fov: f32,
    distance: f32,
}
#[derive(Deserialize)]
struct Light {
    position: Point,
    energy: f32,
    size: f32,
    #[serde(default)]
    color: Option<Point>,
}
#[derive(Deserialize)]
struct Mesh {
    vertices: Vec<Point>,
    triangles: Vec<[usize; 4]>,
    colors: Vec<Point>,
    #[serde(default)]
    uv: Vec<[[f32; 2]; 3]>,
}
#[derive(Serialize)]
pub struct Packet<'a> {
    pub vertices: Vec<Point>,
    pub faces: Vec<Face>,
    pub fov: f32,
    pub distance: f32,
    #[serde(
        skip_serializing_if = "Option::is_none",
        serialize_with = "texture_json"
    )]
    pub texture: Option<&'a Image>,
}
#[derive(Serialize)]
pub struct Face {
    pub ids: [usize; 3],
    pub rgb: [u8; 3],
    #[serde(skip_serializing_if = "Option::is_none")]
    pub uv: Option<[[f32; 2]; 3]>,
}
fn texture_json<S: serde::Serializer>(
    texture: &Option<&Image>,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    use serde::ser::SerializeStruct;
    struct Rgba<'a>(&'a Image);
    impl Serialize for Rgba<'_> {
        fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
            serializer.collect_str(self)
        }
    }
    impl fmt::Display for Rgba<'_> {
        fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
            // Each full chunk contains a multiple of three bytes, so only
            // the final base64 chunk can be padded.
            let mut raw = [255u8; 12 * 1024];
            let mut buf = [0u8; 16 * 1024];
            for pixels in self.0.data.chunks(raw.len() / 4) {
                for (src, dst) in pixels.iter().zip(raw.chunks_exact_mut(4)) {
                    dst[..3].copy_from_slice(src);
                }
                let count = BASE64_STANDARD
                    .encode_slice(&raw[..pixels.len() * 4], &mut buf)
                    .map_err(|_| fmt::Error)?;
                out.write_str(std::str::from_utf8(&buf[..count]).map_err(|_| fmt::Error)?)?;
            }
            Ok(())
        }
    }
    let image = texture.unwrap();
    let mut fields = serializer.serialize_struct("Texture", 3)?;
    fields.serialize_field("width", &image.w)?;
    fields.serialize_field("height", &image.h)?;
    fields.serialize_field("rgba", &Rgba(image))?;
    fields.end()
}

fn sub(a: Point, b: Point) -> Point {
    std::array::from_fn(|i| a[i] - b[i])
}
fn dot(a: Point, b: Point) -> f32 {
    (0..3).map(|i| a[i] * b[i]).sum()
}
fn cross([a, b, c]: Point, [x, y, z]: Point) -> Point {
    [b * z - c * y, c * x - a * z, a * y - b * x]
}
fn srgb(x: f32) -> u8 {
    let v = if x <= 0.0031308 {
        12.92 * x
    } else {
        1.055 * x.powf(1. / 2.4) - 0.055
    };
    (v * 255.).round() as u8
}

fn unit(p: Point) -> Point {
    let len = dot(p, p).sqrt().max(1e-8);
    p.map(|x| x / len)
}

const COUNT: usize = 96;
struct Disk {
    axis: Point,
    positions: [Point; COUNT],
    color: Point,
    energy: f32,
}
impl Disk {
    fn new(l: &Light) -> Self {
        let axis = unit(l.position);
        let side = unit(cross(
            axis,
            if axis[2].abs() < 0.95 {
                [0., 0., 1.]
            } else {
                [1., 0., 0.]
            },
        ));
        let up = cross(axis, side);
        let positions = std::array::from_fn(|i| {
            let (s, c) = (i as f32 * 2.3999631).sin_cos();
            let r = l.size * 0.5 * ((i as f32 + 0.5) / COUNT as f32).sqrt();
            std::array::from_fn(|j| l.position[j] + r * (c * side[j] + s * up[j]))
        });
        Self {
            axis,
            positions,
            color: l.color.unwrap_or([1.; 3]),
            energy: l.energy,
        }
    }
}

fn illumination(lights: &[Disk], [a, b, c]: [Point; 3], shadows: &shadows::Tree) -> Point {
    let center: Point = std::array::from_fn(|i| (a[i] + b[i] + c[i]) / 3.);
    let n = unit(cross(sub(b, a), sub(c, a)));
    let mut total = [0.; 3];
    for l in lights {
        let mut flux = 0.;
        for &sample in &l.positions {
            let d = sub(sample, center);
            let dist2 = dot(d, d).max(1e-8);
            let energy = dot(d, n).max(0.) * dot(d, l.axis).max(0.) / (dist2 * dist2);
            if energy > 0. && !shadows.blocked(center, d) {
                flux += energy;
            }
        }
        let power = l.energy * flux / (COUNT as f32 * std::f32::consts::PI.powi(2));
        let color = l.color;
        for i in 0..3 {
            total[i] += power * color[i];
        }
    }
    total
}

pub fn compile(src: Source, albedo: Option<&Image>) -> Result<Packet<'_>> {
    ensure!(
        src.fov > 0. && src.fov < 120. && src.distance > 0.,
        "invalid camera"
    );
    let mut packet = Packet {
        vertices: Vec::with_capacity(src.meshes.iter().map(|m| m.vertices.len()).sum()),
        faces: Vec::with_capacity(src.meshes.iter().map(|m| m.triangles.len()).sum()),
        fov: src.fov,
        distance: src.distance,
        texture: albedo,
    };
    for mesh in &src.meshes {
        let start = packet.vertices.len();
        ensure!(
            mesh.uv.is_empty() || mesh.uv.len() == mesh.triangles.len(),
            "UV count mismatch"
        );
        for [x, y, z] in &mesh.vertices {
            ensure!(src.distance + y > 0.01, "crosses camera plane");
            packet.vertices.push([*x, *z, -y]);
        }
        let palette = mesh.colors.iter().map(|p| p.map(srgb)).collect::<Vec<_>>();
        for (index, &[a, b, c, m]) in mesh.triangles.iter().enumerate() {
            let ids = [a, b, c];
            ensure!(
                ids.iter().all(|i| *i < mesh.vertices.len()) && m < mesh.colors.len(),
                "invalid face"
            );
            let uv = mesh.uv.get(index).map(|uv| uv.map(|[u, v]| [u, 1. - v]));
            let rgb = if uv.is_some() {
                ensure!(albedo.is_some(), "missing albedo");
                [255; 3]
            } else {
                palette[m]
            };
            packet.faces.push(Face {
                ids: ids.map(|i| start + i),
                rgb,
                uv,
            });
        }
    }
    ensure!(!packet.faces.is_empty(), "empty mesh");
    if !src.lights.is_empty() {
        shade(&src, &mut packet.faces)?;
    }
    Ok(packet)
}

// Partition across meshes once per frame. Each worker writes disjoint faces,
// sharing the shadow tree and preserving the sample order within each face.
fn shade(src: &Source, faces: &mut [Face]) -> Result<()> {
    let tree = shadows::Tree::new(&src.meshes)?;
    let lamps = src.lights.iter().map(Disk::new).collect::<Vec<_>>();
    let workers = std::thread::available_parallelism().map_or(1, |n| (n.get() / 3).clamp(1, 4));
    let chunk = faces.len().div_ceil(workers).max(128);
    let render = |index: usize, output: &mut [Face]| {
        let mut triangles = src
            .meshes
            .iter()
            .flat_map(|mesh| mesh.triangles.iter().map(move |t| (mesh, t)))
            .skip(index * chunk);
        for face in output {
            let (mesh, &[a, b, c, m]) = triangles.next().unwrap();
            if face.uv.is_none() {
                let light = illumination(&lamps, [a, b, c].map(|i| mesh.vertices[i]), &tree);
                face.rgb = std::array::from_fn(|i| srgb(mesh.colors[m][i] * light[i]));
            }
        }
    };
    std::thread::scope(|scope| {
        let mut slices = faces.chunks_mut(chunk).enumerate();
        let (_, head) = slices.next().unwrap();
        for (index, slice) in slices {
            let render = &render;
            scope.spawn(move || render(index, slice));
        }
        render(0, head);
    });
    Ok(())
}
