//! Converts an evaluated Blender snapshot to an indexed Roblox mesh.
//! This module never receives a reference image or case name.
use crate::pixels::Image;
use anyhow::{Result, ensure};
use base64_simd::{AsOut, STANDARD};
use serde::{Deserialize, Serialize};
use std::fmt;
pub(crate) mod binary;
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
struct Rgba<'a>(&'a Image);
impl Serialize for Rgba<'_> {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_str(self)
    }
}
impl fmt::Display for Rgba<'_> {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        // Full chunks contain a multiple of three RGBA bytes, so padding
        // is possible only at the end of the last chunk.
        const PIXELS: usize = 3 * 1024;
        let mut raw = [[0u8; 4]; PIXELS];
        let mut buf = [0u8; STANDARD.encoded_length(PIXELS * 4)];
        for pixels in self.0.data.chunks(PIXELS) {
            let rgba = &mut raw[..pixels.len()];
            for (&[r, g, b], dst) in pixels.iter().zip(rgba.iter_mut()) {
                *dst = [r, g, b, 255];
            }
            out.write_str(
                STANDARD.encode_as_str(rgba.as_flattened(), buf.as_mut_slice().as_out()),
            )?;
        }
        Ok(())
    }
}

/// Compact JSON in the same field order as Packet. Only standard Base64
/// bypasses string escaping. Serde still formats all floating-point values.
pub(super) fn write_packet_json(
    mut writer: impl std::io::Write,
    packet: &Packet<'_>,
) -> Result<()> {
    let Packet {
        vertices,
        faces,
        fov,
        distance,
        texture: Some(image),
    } = packet
    else {
        serde_json::to_writer(writer, packet)?;
        return Ok(());
    };

    writer.write_all(br#"{"vertices":"#)?;
    serde_json::to_writer(&mut writer, vertices)?;
    writer.write_all(br#","faces":"#)?;
    serde_json::to_writer(&mut writer, faces)?;
    writer.write_all(br#","fov":"#)?;
    serde_json::to_writer(&mut writer, fov)?;
    writer.write_all(br#","distance":"#)?;
    serde_json::to_writer(&mut writer, distance)?;
    write!(
        writer,
        r#","texture":{{"width":{},"height":{},"rgba":"{}"}}}}"#,
        image.w,
        image.h,
        Rgba(image)
    )?;
    Ok(())
}

fn texture_json<S: serde::Serializer>(
    texture: &Option<&Image>,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    use serde::ser::SerializeStruct;
    let image = texture.unwrap();
    let mut fields = serializer.serialize_struct("Texture", 3)?;
    fields.serialize_field("width", &image.w)?;
    fields.serialize_field("height", &image.h)?;
    fields.serialize_field("rgba", &Rgba(image))?;
    fields.end()
}

#[test]
fn snapshot_writer_matches_standard_json_and_base64_at_chunk_edges() {
    use base64::Engine;
    for (w, h) in [1, 2, 3, 3071, 3072, 3073, 4096]
        .map(|w| (w, 1))
        .into_iter()
        .chain([(97, 32)])
    {
        let mut img = Image::new(w, h);
        for (i, p) in img.data.iter_mut().enumerate() {
            *p = [i as u8, (i >> 8) as u8, 41];
        }
        let packet = Packet {
            vertices: vec![[0.25, -0.0, 1.0e-8]],
            faces: vec![Face {
                ids: [0; 3],
                rgb: [8, 17, 42],
                uv: Some([[0., 1.]; 3]),
            }],
            fov: 36.0,
            distance: 8.0,
            texture: Some(&img),
        };
        let mut data = Vec::new();
        write_packet_json(&mut data, &packet).unwrap();
        assert_eq!(data, serde_json::to_vec(&packet).unwrap());
        let raw: Vec<_> = (0..w * h)
            .flat_map(|i| [i as u8, (i >> 8) as u8, 41, 255])
            .collect();
        let value: serde_json::Value = serde_json::from_slice(&data).unwrap();
        assert_eq!(
            value["texture"]["rgba"],
            base64::prelude::BASE64_STANDARD.encode(raw)
        );
        assert!(write_packet_json(&mut [0u8; 32][..], &packet).is_err());
        // Stop one byte before the end of the Base64 payload.
        let mut short = vec![0; data.len() - 4];
        assert!(write_packet_json(&mut short[..], &packet).is_err());
    }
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
    let v = crate::srgb(x);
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
    lo: Point,
    hi: Point,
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
            lo: std::array::from_fn(|i| {
                positions.iter().map(|p| p[i]).fold(f32::INFINITY, f32::min)
            }),
            hi: std::array::from_fn(|i| {
                positions
                    .iter()
                    .map(|p| p[i])
                    .fold(f32::NEG_INFINITY, f32::max)
            }),
            color: l.color.unwrap_or([1.; 3]),
            energy: l.energy,
        }
    }
}

fn illumination(
    lights: &[Disk],
    [a, b, c]: [Point; 3],
    shadows: &shadows::Tree,
    candidates: &mut Vec<shadows::Occluder>,
) -> Point {
    let center: Point = std::array::from_fn(|i| (a[i] + b[i] + c[i]) / 3.);
    let n = unit(cross(sub(b, a), sub(c, a)));
    let mut total = [0.; 3];
    for l in lights {
        let toward = std::array::from_fn(|i| if n[i] >= 0. { l.hi[i] } else { l.lo[i] });
        if dot(sub(toward, center), n) <= 0. {
            continue;
        }
        candidates.clear();
        shadows.candidates(center, sub(l.lo, center), sub(l.hi, center), candidates);
        let mut flux = 0.;
        let mut visibility = None::<u128>;
        #[cfg(target_arch = "x86_64")]
        if std::is_x86_feature_detected!("avx2") && candidates.len() >= 3 {
            // SAFETY: the CPU check above covers all intrinsics in visibility.
            visibility = Some(unsafe { shadows::visibility(center, &l.positions, candidates) });
        }
        for (i, &sample) in l.positions.iter().enumerate() {
            if visibility.is_some_and(|mask| mask & (1 << i) == 0) {
                continue;
            }
            let d = sub(sample, center);
            let dist2 = dot(d, d).max(1e-8);
            let energy = dot(d, n).max(0.) * dot(d, l.axis).max(0.) / (dist2 * dist2);
            if energy > 0. && (visibility.is_some() || !candidates.iter().any(|o| o.blocks(d))) {
                flux += energy;
            }
        }
        let power = l.energy * flux / (COUNT as f32 * std::f32::consts::PI.powi(2));
        for (channel, &color) in total.iter_mut().zip(&l.color) {
            *channel += power * color;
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
    let lit = !src.lights.is_empty();
    let mut needs_shading = false;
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
        let solid = mesh.uv.is_empty() && !mesh.triangles.is_empty();
        needs_shading |= solid && lit;
        let palette =
            (solid && !lit).then(|| mesh.colors.iter().map(|p| p.map(srgb)).collect::<Vec<_>>());
        for (index, &[a, b, c, m]) in mesh.triangles.iter().enumerate() {
            let ids = [a, b, c];
            ensure!(
                ids.iter().all(|i| *i < mesh.vertices.len()) && m < mesh.colors.len(),
                "invalid face"
            );
            let uv = mesh.uv.get(index).map(|uv| uv.map(|[u, v]| [u, 1. - v]));
            if uv.is_some() {
                ensure!(albedo.is_some(), "missing albedo");
            }
            packet.faces.push(Face {
                ids: ids.map(|i| start + i),
                // White modulates textures unchanged. Lit solid faces are overwritten below.
                rgb: palette.as_ref().map_or([255; 3], |colors| colors[m]),
                uv,
            });
        }
    }
    ensure!(!packet.faces.is_empty(), "empty mesh");
    if needs_shading {
        shade(&src, &mut packet.faces);
    }
    Ok(packet)
}

// Partition across meshes once per frame. Each worker writes disjoint faces,
// sharing the shadow tree and preserving the sample order within each face.
fn shade(src: &Source, faces: &mut [Face]) {
    let tree = shadows::Tree::new(&src.meshes);
    let lamps = src.lights.iter().map(Disk::new).collect::<Vec<_>>();
    use rayon::prelude::*;
    const CHUNK: usize = 96;
    // Locate each chunk's first triangle in one pass, including across empty meshes.
    let mut starts = Vec::with_capacity(faces.len().div_ceil(CHUNK));
    let mut next = 0;
    for (index, mesh) in src.meshes.iter().enumerate() {
        while next < mesh.triangles.len() {
            starts.push((index, next));
            next += CHUNK;
        }
        next -= mesh.triangles.len();
    }
    faces
        .par_chunks_mut(CHUNK)
        .zip_eq(starts)
        .for_each(|(output, (mut index, mut local))| {
            let mut candidates = Vec::new();
            for face in output {
                while local == src.meshes[index].triangles.len() {
                    index += 1;
                    local = 0;
                }
                if face.uv.is_none() {
                    let mesh = &src.meshes[index];
                    let [a, b, c, m] = mesh.triangles[local];
                    let light = illumination(
                        &lamps,
                        [a, b, c].map(|i| mesh.vertices[i]),
                        &tree,
                        &mut candidates,
                    );
                    face.rgb = std::array::from_fn(|i| srgb(mesh.colors[m][i] * light[i]));
                }
                local += 1;
            }
        });
}

#[test]
fn lighting_tracks_local_faces_across_chunks_and_empty_meshes() {
    let mesh = |count, color| Mesh {
        vertices: vec![[-1., -1., 0.], [1., -1., 0.], [0., 2., 0.]],
        triangles: vec![[0, 1, 2, 0]; count],
        colors: vec![color],
        uv: vec![],
    };
    let mut textured = mesh(1, [0.; 3]);
    textured.uv.push([[0.; 2]; 3]);
    let mut green = mesh(98, [0., 1., 0.]);
    green.colors.push([0., 0., 1.]);
    green.triangles[97][3] = 1;
    let source = Source {
        meshes: vec![mesh(94, [1., 0., 0.]), textured, mesh(0, [0.; 3]), green],
        lights: vec![Light {
            position: [0., 0., 1.],
            energy: std::f32::consts::PI.powi(2),
            size: 0.,
            color: None,
        }],
        distance: 8.,
        fov: 36.,
    };
    let albedo = Image::new(1, 1);
    let faces = compile(source, Some(&albedo)).unwrap().faces;
    assert!(faces[..94].iter().all(|face| face.rgb == [255, 0, 0]));
    assert_eq!(faces[94].rgb, [255; 3]);
    assert!(faces[95..192].iter().all(|face| face.rgb == [0, 255, 0]));
    assert_eq!(faces[192].rgb, [0, 0, 255]);
}
