//! Converts an evaluated Blender snapshot to an indexed Roblox mesh.
//! This module never receives a reference image or case name.
use crate::pixels::Image;
use anyhow::{Result, ensure};
use base64::prelude::*;
use serde::{Deserialize, Serialize};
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
    #[serde(skip_serializing_if = "Option::is_none")]
    pub texture: Option<Texture<'a>>,
}
#[derive(Serialize)]
pub struct Texture<'a> {
    #[serde(skip)]
    pub image: &'a Image,
    width: usize,
    height: usize,
    rgba: String,
}
#[derive(Serialize)]
pub struct Face {
    pub ids: [usize; 3],
    pub rgb: [u8; 3],
    #[serde(skip_serializing_if = "Option::is_none")]
    pub uv: Option<[[f32; 2]; 3]>,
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

// Integrate a uniform disk facing the origin. Both incidence and emitter
// foreshortening vary across the disk, especially near the terminator.
fn illumination(lights: &[Light], [a, b, c]: [Point; 3], shadows: Option<&shadows::Tree>) -> Point {
    if lights.is_empty() {
        return [1.; 3];
    }
    let center: Point = std::array::from_fn(|i| (a[i] + b[i] + c[i]) / 3.);
    let n = unit(cross(sub(b, a), sub(c, a)));
    let mut total = [0.; 3];
    for l in lights {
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
        let mut flux = 0.;
        const COUNT: usize = 96;
        for i in 0..COUNT {
            let (s, c) = (i as f32 * 2.3999631).sin_cos();
            let r = l.size * 0.5 * ((i as f32 + 0.5) / COUNT as f32).sqrt();
            let d =
                std::array::from_fn(|j| l.position[j] + r * (c * side[j] + s * up[j]) - center[j]);
            let dist2 = dot(d, d).max(1e-8);
            let energy = dot(d, n).max(0.) * dot(d, axis).max(0.) / (dist2 * dist2);
            if energy > 0. && !shadows.is_some_and(|tree| tree.blocked(center, d)) {
                flux += energy;
            }
        }
        let power = l.energy * flux / (COUNT as f32 * std::f32::consts::PI.powi(2));
        let color = l.color.unwrap_or([1.; 3]);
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
        vertices: vec![],
        faces: vec![],
        fov: src.fov,
        distance: src.distance,
        texture: albedo.map(|image| Texture {
            image,
            width: image.w,
            height: image.h,
            rgba: BASE64_STANDARD.encode(
                image
                    .data
                    .iter()
                    .flat_map(|&[r, g, b]| [r, g, b, 255])
                    .collect::<Vec<_>>(),
            ),
        }),
    };
    let shadows = if src.lights.is_empty() {
        None
    } else {
        Some(shadows::Tree::new(&src.meshes)?)
    };
    for mesh in src.meshes {
        let start = packet.vertices.len();
        ensure!(
            mesh.uv.is_empty() || mesh.uv.len() == mesh.triangles.len(),
            "UV count mismatch"
        );
        for [x, y, z] in &mesh.vertices {
            ensure!(src.distance + y > 0.01, "crosses camera plane");
            packet.vertices.push([*x, *z, -y]);
        }
        for (index, [a, b, c, m]) in mesh.triangles.into_iter().enumerate() {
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
                let light =
                    illumination(&src.lights, ids.map(|i| mesh.vertices[i]), shadows.as_ref());
                std::array::from_fn(|i| srgb(mesh.colors[m][i] * light[i]))
            };
            packet.faces.push(Face {
                ids: ids.map(|i| start + i),
                rgb,
                uv,
            });
        }
    }
    ensure!(!packet.faces.is_empty(), "empty mesh");
    Ok(packet)
}
