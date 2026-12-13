//! Converts a Blender snapshot to an indexed, flat-colored Roblox mesh.
//! This module never receives a reference image or case name.
use crate::pixels::Image;
use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};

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
pub struct Packet {
    pub vertices: Vec<Point>,
    pub faces: Vec<Face>,
    pub fov: f32,
    pub distance: f32,
}
#[derive(Serialize)]
pub struct Face {
    pub ids: [usize; 3],
    pub rgb: [u8; 3],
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

// First-order diffuse approximation at triangle centers. Area shadows are still missing.
fn illumination(lights: &[Light], [a, b, c]: [Point; 3]) -> f32 {
    if lights.is_empty() {
        return 1.;
    }
    let center = std::array::from_fn(|i| (a[i] + b[i] + c[i]) / 3.);
    let n = cross(sub(b, a), sub(c, a));
    lights
        .iter()
        .map(|l| {
            let d = sub(l.position, center);
            let dist2 = dot(d, d).max(1e-8);
            let cosine = dot(d, n) / (dist2 * dot(n, n)).sqrt().max(1e-8);
            l.energy * cosine.max(0.)
                / ((dist2 + l.size * l.size / 4.) * std::f32::consts::PI.powi(2))
        })
        .sum()
}

pub fn compile(src: Source, albedo: Option<&Image>) -> Result<Packet> {
    ensure!(
        src.fov > 0. && src.fov < 120. && src.distance > 0.,
        "invalid camera"
    );
    let mut packet = Packet {
        vertices: vec![],
        faces: vec![],
        fov: src.fov,
        distance: src.distance,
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
            let rgb = if let Some(uv) = mesh.uv.get(index) {
                let img = albedo.ok_or_else(|| anyhow::anyhow!("missing albedo"))?;
                let [u, v]: [f32; 2] =
                    std::array::from_fn(|i| (uv[0][i] + uv[1][i] + uv[2][i]) / 3.);
                img.sample(u, 1. - v)
            } else {
                let light = illumination(&src.lights, ids.map(|i| mesh.vertices[i]));
                mesh.colors[m].map(|x| srgb(x * light))
            };
            packet.faces.push(Face {
                ids: ids.map(|i| start + i),
                rgb,
            });
        }
    }
    ensure!(!packet.faces.is_empty(), "empty mesh");
    Ok(packet)
}
