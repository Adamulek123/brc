//! Little-endian BRCMESH1 snapshots, decoded directly into compiler input.
use super::{Light, Mesh, Point, Source};
use anyhow::{Result, ensure};

type Word = [u8; 4];

fn records<'a, const N: usize>(words: &mut &'a [Word], count: usize) -> Result<&'a [[Word; N]]> {
    // Divide first so even a u32::MAX count cannot overflow the slice length.
    ensure!(count <= words.len() / N, "truncated .brcmesh array");
    let (data, rest) = words.split_at(count * N);
    *words = rest;
    Ok(data.as_chunks::<N>().0)
}

fn floats<const N: usize>(words: [Word; N]) -> Result<[f32; N]> {
    let values = words.map(f32::from_le_bytes);
    ensure!(
        values.iter().all(|v| v.is_finite()),
        "nonfinite .brcmesh value"
    );
    Ok(values)
}

fn index(word: Word) -> usize {
    u32::from_le_bytes(word) as usize
}

fn triples(rows: &[[Word; 3]]) -> Result<Vec<Point>> {
    let mut values = Vec::with_capacity(rows.len());
    for &row in rows {
        values.push(floats(row)?);
    }
    Ok(values)
}

fn mesh(words: &mut &[Word]) -> Result<Mesh> {
    let [nv, nt, nc, nu] = records::<4>(words, 1)?[0].map(index);
    ensure!(nu == 0 || nu == nt, "UV count mismatch");

    // Check the entire payload before using any count as a vector capacity.
    let positions = records::<3>(words, nv)?;
    let faces = records::<4>(words, nt)?;
    let palette = records::<3>(words, nc)?;
    let coords = records::<6>(words, nu)?;

    let vertices = triples(positions)?;
    let mut triangles = Vec::with_capacity(nt);
    for &face in faces {
        let [a, b, c, m] = face.map(index);
        ensure!(a < nv && b < nv && c < nv && m < nc, "invalid face");
        triangles.push([a, b, c, m]);
    }
    let colors = triples(palette)?;
    let mut uv = Vec::with_capacity(nu);
    for &corners in coords {
        let [u0, v0, u1, v1, u2, v2] = floats(corners)?;
        uv.push([[u0, v0], [u1, v1], [u2, v2]]);
    }
    Ok(Mesh {
        vertices,
        triangles,
        colors,
        uv,
    })
}

pub(crate) fn decode(bytes: &[u8]) -> Result<Source> {
    ensure!(
        bytes.len() as u64 <= crate::MAX_BINARY,
        ".brcmesh exceeds 64 MiB"
    );
    ensure!(bytes.starts_with(b"BRCMESH1"), "invalid .brcmesh magic");
    let (mut words, tail) = bytes[8..].as_chunks::<4>();
    ensure!(tail.is_empty(), "partial .brcmesh word");
    let [f, d, nm, nl] = records::<4>(&mut words, 1)?[0];
    let [fov, distance] = floats([f, d])?;
    let [mesh_count, light_count] = [nm, nl].map(index);
    ensure!(
        mesh_count <= 65_536 && light_count <= 65_536,
        "excessive mesh or light count"
    );

    let lamps = records::<8>(&mut words, light_count)?;
    ensure!(mesh_count <= words.len() / 4, "missing mesh headers");
    let mut lights = Vec::with_capacity(light_count);
    for &lamp in lamps {
        let [x, y, z, energy, size, r, g, b] = floats(lamp)?;
        lights.push(Light {
            position: [x, y, z],
            energy,
            size,
            color: Some([r, g, b]),
        });
    }
    let mut meshes = Vec::with_capacity(mesh_count);
    for _ in 0..mesh_count {
        meshes.push(mesh(&mut words)?);
    }
    ensure!(words.is_empty(), "trailing .brcmesh data");
    Ok(Source {
        meshes,
        lights,
        fov,
        distance,
    })
}

#[cfg(test)]
mod tests {
    use super::decode;

    fn snapshot() -> Vec<u8> {
        let mut bytes = b"BRCMESH1".to_vec();
        bytes.extend([45.0, 10.0].map(f32::to_le_bytes).concat());
        bytes.extend([2, 1].map(u32::to_le_bytes).concat());
        bytes.extend(
            [1.0, -2.0, 3.0, 40.0, 5.0, 0.25, 0.5, 1.0]
                .map(f32::to_le_bytes)
                .concat(),
        );
        for uv_count in [1, 0] {
            bytes.extend([3, 1, 2, uv_count].map(u32::to_le_bytes).concat());
            bytes.extend(
                [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
                    .map(f32::to_le_bytes)
                    .concat(),
            );
            bytes.extend([2, 0, 1, 1].map(u32::to_le_bytes).concat());
            bytes.extend(
                [1.0, 0.0, 0.0, 0.5, 0.25, 0.0]
                    .map(f32::to_le_bytes)
                    .concat(),
            );
            if uv_count == 1 {
                bytes.extend(
                    [0.0, 0.25, 1.0, 0.5, -0.5, 1.0]
                        .map(f32::to_le_bytes)
                        .concat(),
                );
            }
        }
        bytes
    }

    #[test]
    fn decodes_lights_and_mesh_local_arrays() {
        let src = decode(&snapshot()).unwrap();
        assert_eq!((src.fov, src.distance), (45.0, 10.0));
        assert_eq!(src.lights.len(), 1);
        let light = &src.lights[0];
        assert_eq!(light.position, [1.0, -2.0, 3.0]);
        assert_eq!((light.energy, light.size), (40.0, 5.0));
        assert_eq!(light.color, Some([0.25, 0.5, 1.0]));
        assert_eq!(src.meshes.len(), 2);
        for mesh in &src.meshes {
            assert_eq!(mesh.vertices[2], [0.0, 0.0, 1.0]);
            assert_eq!(mesh.triangles, [[2, 0, 1, 1]]);
            assert_eq!(mesh.colors[1], [0.5, 0.25, 0.0]);
        }
        assert_eq!(src.meshes[0].uv, [[[0.0, 0.25], [1.0, 0.5], [-0.5, 1.0]]]);
        assert!(src.meshes[1].uv.is_empty());
    }

    #[test]
    fn rejects_bad_magic_truncation_and_trailing_bytes() {
        let mut bytes = snapshot();
        for end in 0..bytes.len() {
            assert!(decode(&bytes[..end]).is_err(), "accepted {end} bytes");
        }
        bytes[7] = b'2';
        assert!(decode(&bytes).is_err());
        bytes[7] = b'1';
        bytes.push(0);
        assert!(decode(&bytes).is_err());
        bytes.extend([0; 3]);
        assert!(decode(&bytes).is_err());
    }

    // Word offsets in the first mesh of snapshot(), including the magic.
    const MESH: usize = 6 + 8;
    const VERTICES: usize = MESH + 4;
    const FACE: usize = VERTICES + 9;
    const COLORS: usize = FACE + 4;
    const UV: usize = COLORS + 6;

    fn rejects_word(offset: usize, value: u32) {
        let mut bytes = snapshot();
        bytes[offset * 4..][..4].copy_from_slice(&value.to_le_bytes());
        assert!(decode(&bytes).is_err(), "accepted {value} at word {offset}");
    }

    #[test]
    fn rejects_nonfinite_values_in_each_float_section() {
        for i in [2, 3, 6, 9, 10, 13, VERTICES, COLORS, UV + 5] {
            for value in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY] {
                rejects_word(i, value.to_bits());
            }
        }
    }

    #[test]
    fn rejects_impossible_counts_and_out_of_range_indices() {
        for i in [4, 5, MESH, MESH + 1, MESH + 2, MESH + 3] {
            rejects_word(i, u32::MAX);
        }
        for i in FACE..FACE + 3 {
            rejects_word(i, 3);
        }
        rejects_word(FACE + 3, 2);
    }

    #[test]
    fn rejects_extra_uv_record_even_with_valid_following_mesh() {
        let mut bytes = snapshot();
        bytes[(MESH + 3) * 4..][..4].copy_from_slice(&2u32.to_le_bytes());
        let next_mesh = (UV + 6) * 4;
        bytes.splice(next_mesh..next_mesh, [0; 6 * 4]);
        assert!(matches!(decode(&bytes), Err(e) if e.to_string() == "UV count mismatch"));
    }
}
