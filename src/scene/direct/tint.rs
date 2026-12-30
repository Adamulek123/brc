//! COLOR_0 is a linear multiplier, applied before AO, emission and sRGB encoding.
use super::{Context, Object, Result, ensure};
use glam::{Vec2, Vec3, Vec4};

#[derive(Default)]
pub(super) struct Budget(usize);

impl Budget {
    pub(super) fn read(
        &mut self,
        primitive: &gltf::Primitive<'_>,
        bytes: &[u8],
        compact: &[u32],
    ) -> Result<(Vec4, Vec<Vec3>)> {
        let (factor, colors) = self.read_indexed(primitive, bytes, compact)?;
        // Only fitting generates UV islands and expands indexed corners.
        if !colors.is_empty() && primitive.get(&gltf::Semantic::TexCoords(0)).is_none() {
            let count = compact.len();
            let corners = primitive.indices().map_or(count, |idx| idx.count());
            let extra = corners.saturating_sub(count);
            ensure!(
                extra <= 1_000_000 - self.0,
                "COLOR_0 unwrap budget exceeded"
            );
            self.0 += extra;
        }
        Ok((factor, colors))
    }

    pub(super) fn read_indexed(
        &mut self,
        primitive: &gltf::Primitive<'_>,
        bytes: &[u8],
        compact: &[u32],
    ) -> Result<(Vec4, Vec<Vec3>)> {
        use gltf::accessor::{DataType as T, Dimensions as D};
        let Some(a) = primitive.get(&gltf::Semantic::Colors(0)) else {
            return Ok((Vec4::ONE, vec![]));
        };
        let count = compact.len();
        ensure!(
            matches!(a.dimensions(), D::Vec3 | D::Vec4)
                && matches!(
                    (a.data_type(), a.normalized()),
                    (T::U8 | T::U16, true) | (T::F32, false)
                )
                && a.count() == count,
            "invalid COLOR_0 accessor"
        );
        ensure!(
            count <= 1_000_000 - self.0,
            "COLOR_0 vertex budget exceeded"
        );
        self.0 += count;
        let reader = primitive.reader(|_| Some(bytes));
        let input = reader
            .read_colors(0)
            .context("invalid COLOR_0")?
            .into_rgba_f32();
        let opaque = primitive.material().alpha_mode() == gltf::material::AlphaMode::Opaque;
        let mut values = Vec::with_capacity(count);
        let mut first = None;
        let mut varying = false;
        for (i, c) in input.enumerate() {
            ensure!(
                c.iter().all(|v| (0.0..=1.0).contains(v)),
                "invalid COLOR_0 value"
            );
            let rgb = Vec3::from_slice(&c);
            values.push(rgb);
            // Validate and charge the full accessor, but only drawn vertices
            // determine whether the material needs an independent tint.
            if compact[i] != u32::MAX {
                let alpha = if opaque { 1. } else { c[3] };
                let (base, opacity) = *first.get_or_insert((rgb, alpha));
                ensure!(opacity == alpha, "varying COLOR_0 opacity requires Blender");
                varying |= base != rgb;
            }
        }
        ensure!(values.len() == count, "COLOR_0 count mismatch");
        let (base, alpha) = first.context("no referenced COLOR_0 vertices")?;
        if !varying {
            Ok((base.extend(alpha), vec![]))
        } else {
            Ok((Vec3::ONE.extend(alpha), values))
        }
    }
}

// Without UVs or textures, allocate a separate island per triangle. Keep
// corners away from cell boundaries so bilinear filtering stays in the cell.
pub(super) fn unwrap(
    positions: &mut Vec<[f32; 6]>,
    uv: &mut Vec<[f32; 2]>,
    colors: &mut Vec<Vec3>,
    indices: &mut [u32],
) -> Result<()> {
    ensure!(
        indices.len() <= 3 * 1024,
        "dense vertex colors require a UV unwrap"
    );
    let grid = ((indices.len() / 3) as f32).sqrt().ceil() as usize;
    let mut expanded = Vec::with_capacity(indices.len());
    let mut rgb = Vec::with_capacity(indices.len());
    uv.clear();
    for (j, id) in indices.iter_mut().enumerate() {
        let cell = j / 3;
        let origin = Vec2::new((cell % grid) as f32, (cell / grid) as f32);
        let corner = [Vec2::ZERO, Vec2::X, Vec2::Y][j % 3];
        uv.push(((origin + corner * 0.6 + Vec2::splat(0.2)) / grid as f32).to_array());
        expanded.push(positions[*id as usize]);
        rgb.push(colors[*id as usize]);
        *id = j as u32;
    }
    *positions = expanded;
    *colors = rgb;
    Ok(())
}

pub(super) struct Field {
    pub object: usize,
    pub colors: Vec<Vec3>,
    pub generated: bool,
}

impl Field {
    pub(super) fn raster(
        &self,
        object: &Object,
        width: usize,
        height: usize,
        budget: &mut usize,
    ) -> Result<Vec<Vec3>> {
        bake(
            &self.colors,
            &object.uv,
            &object.groups[0].indices,
            width,
            height,
            self.generated,
            budget,
        )
    }
}

// The generated grid is in source order even for mirrored instances.
// Compare the actual texel centers touched on either side of each gap.
fn check_islands(uv: &[[f32; 2]], width: usize, height: usize) -> Result<()> {
    let count = uv.len() / 3;
    let grid = (count as f32).sqrt().ceil() as usize;
    for (axis, stride, span) in [(0, 1, width - 4), (1, grid, height - 4)] {
        let center = |i: usize| uv[i][axis] * span as f32 + 1.5;
        for cell in (stride..count.min(grid * stride)).step_by(stride) {
            let end = center(3 * (cell - stride) + axis + 1);
            let start = center(3 * cell);
            ensure!(
                end.ceil() < start.floor(),
                "increase atlas size to separate generated COLOR_0 islands"
            );
        }
    }
    Ok(())
}

fn bake(
    colors: &[Vec3],
    tex: &[[f32; 2]],
    faces: &[u32],
    width: usize,
    height: usize,
    generated: bool,
    budget: &mut usize,
) -> Result<Vec<Vec3>> {
    if generated {
        check_islands(tex, width, height)?;
    }
    let size = Vec2::new((width - 4) as f32, (height - 4) as f32);
    let mut result = vec![Vec3::ONE; width * height];
    let mut distances = vec![f32::INFINITY; result.len()];
    let mut collapsed = std::collections::HashMap::new();
    for tri in faces.chunks_exact(3) {
        let ids = [tri[0], tri[1], tri[2]].map(|i| i as usize);
        let [a, b, c] = ids.map(|i| Vec2::from_array(tex[i]) * size + Vec2::splat(1.5));
        let rgb = ids.map(|i| colors[i]);
        let ab = b - a;
        let ac = c - a;
        let det = ab.perp_dot(ac);
        let degenerate = det.abs() <= 1e-10;
        if degenerate {
            ensure!(
                rgb[0] == rgb[1] && rgb[0] == rgb[2],
                "varying COLOR_0 on degenerate UVs"
            );
            // Shared collapsed vertices can fall between texel centers.
            for point in [a, b, c] {
                let key = point.to_array().map(f32::to_bits);
                ensure!(
                    *collapsed.entry(key).or_insert(rgb[0]) == rgb[0],
                    "conflicting COLOR_0 on degenerate UVs"
                );
            }
        }
        let lo = a.min(b).min(c);
        let hi = a.max(b).max(c);
        // Keep generated islands' bleed inside their disjoint bilinear bounds.
        let (lo, hi) = if generated {
            (lo.floor(), hi.ceil())
        } else {
            ((lo - 2.).ceil(), (hi + 2.).floor())
        };
        let lo = lo.max(Vec2::ZERO).as_uvec2();
        let hi = hi.min(size + 3.).as_uvec2();
        let work = ((hi.x + 1 - lo.x) * (hi.y + 1 - lo.y)) as usize;
        *budget = budget
            .checked_sub(work)
            .context("COLOR_0 raster budget exceeded")?;
        for y in lo.y..=hi.y {
            for x in lo.x..=hi.x {
                let p = Vec2::new(x as f32, y as f32);
                let j = y as usize * width + x as usize;
                let mut covered = None;
                if !degenerate {
                    let b1 = (p - a).perp_dot(ac) / det;
                    let b2 = ab.perp_dot(p - a) / det;
                    let b0 = 1. - b1 - b2;
                    if b0 >= 0. && b1 >= 0. && b2 >= 0. {
                        covered = Some(rgb[0] * b0 + rgb[1] * b1 + rgb[2] * b2);
                    }
                }
                if covered.is_none() {
                    // Bleed the closest edge through the bilinear footprint.
                    for (l, r, s, t) in [(a, b, 0, 1), (b, c, 1, 2), (c, a, 2, 0)] {
                        let e = r - l;
                        let k = ((p - l).dot(e) / e.length_squared().max(f32::MIN_POSITIVE))
                            .clamp(0., 1.);
                        let d = (p - l - e * k).length_squared();
                        // Rounding can put an exact edge hit just outside the
                        // barycentric test. Check it even on occupied texels.
                        if d == 0. {
                            covered = Some(rgb[s].lerp(rgb[t], k));
                            break;
                        }
                        if d < distances[j] {
                            distances[j] = d;
                            result[j] = rgb[s].lerp(rgb[t], k);
                        }
                    }
                }
                if let Some(color) = covered {
                    ensure!(
                        distances[j] != 0. || (result[j] - color).abs().max_element() <= 0.001,
                        "conflicting COLOR_0 on overlapping UVs"
                    );
                    distances[j] = 0.;
                    result[j] = color;
                }
            }
        }
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::scene::{direct::read_scene, test_glb};
    use serde_json::json;
    use std::path::Path;

    // Two primitives reference one material, only the second has COLOR_0.
    fn example(normalized: bool, colors: [[u8; 4]; 3], mirrored: bool) -> Vec<u8> {
        let mut bytes = Vec::new();
        for value in [
            0_f32, 0., 0., 1., 0., 0., 0., 1., 0., 0., 0., 1., 0., 0., 1., 0., 0., 1., 0., 0., 1.,
            0., 0., 1.,
        ] {
            bytes.extend(value.to_le_bytes());
        }
        bytes.extend(colors.into_iter().flatten());
        let mut raw = json!({
            "asset":{"version":"2.0"},
            "buffers":[{"byteLength":bytes.len()}],
            "bufferViews":[{"buffer":0,"byteLength":bytes.len()}],
            "accessors":[
                {"bufferView":0,"componentType":5126,"count":3,"type":"VEC3","min":[0,0,0],"max":[1,1,0]},
                {"bufferView":0,"componentType":5126,"count":3,"type":"VEC3","byteOffset":36},
                {"bufferView":0,"componentType":5126,"count":3,"type":"VEC2","byteOffset":72},
                {"bufferView":0,"componentType":5121,"count":3,"type":"VEC4","byteOffset":96,"normalized":normalized}
            ],
            "materials":[{"alphaMode":"BLEND"}],
            "meshes":[{"primitives":[
                {"attributes":{"POSITION":0,"NORMAL":1,"TEXCOORD_0":2},"material":0},
                {"attributes":{"POSITION":0,"NORMAL":1,"TEXCOORD_0":2,"COLOR_0":3},"material":0}
            ]}],
            "nodes":[{"mesh":0}],
            "scenes":[{"nodes":[0]}],
            "scene":0
        });
        if mirrored {
            raw["nodes"] = json!([{"mesh":0},{"mesh":0,"scale":[-1,1,1]}]);
            raw["scenes"][0]["nodes"] = json!([0, 1]);
            raw["meshes"][0]["primitives"][1]["attributes"]
                .as_object_mut()
                .unwrap()
                .remove("TEXCOORD_0");
        }
        test_glb(&raw, &bytes)
    }

    #[test]
    fn unused_vertex_does_not_change_material_or_opacity() {
        let mut bytes = Vec::new();
        for value in [0_f32, 0., 0., 1., 0., 0., 0., 1., 0., 1., 1., 0.] {
            bytes.extend(value.to_le_bytes());
        }
        for _ in 0..4 {
            bytes.extend([0_f32, 0., 1.].map(f32::to_le_bytes).concat());
        }
        bytes.extend([255; 12]);
        bytes.extend([0, 0, 0, 0]);
        bytes.extend([0, 1, 2, 0]);
        let raw = json!({
            "asset":{"version":"2.0"},
            "buffers":[{"byteLength":bytes.len()}],
            "bufferViews":[{"buffer":0,"byteLength":bytes.len()}],
            "accessors":[
                {"bufferView":0,"componentType":5126,"count":4,"type":"VEC3","min":[0,0,0],"max":[1,1,0]},
                {"bufferView":0,"componentType":5126,"count":4,"type":"VEC3","byteOffset":48},
                {"bufferView":0,"componentType":5121,"count":4,"type":"VEC4","byteOffset":96,"normalized":true},
                {"bufferView":0,"componentType":5121,"count":3,"type":"SCALAR","byteOffset":112}
            ],
            "materials":[{"alphaMode":"BLEND"}],
            "meshes":[{"primitives":[{"attributes":{"POSITION":0,"NORMAL":1,"COLOR_0":2},"material":0,"indices":3}]}],
            "nodes":[{"mesh":0}],"scenes":[{"nodes":[0]}],"scene":0
        });
        for unused_alpha in [0, 255] {
            bytes[111] = unused_alpha;
            let scene = read_scene(Path::new("."), &test_glb(&raw, &bytes), 16)
                .unwrap()
                .0;
            assert!(scene.materials[0].tint.is_none());
            assert_eq!(scene.materials[0].base, Vec3::ONE);
            assert_eq!(scene.materials[0].alpha, 255);
        }
    }

    #[test]
    fn mirrored_instances_share_the_same_vertex_color_uvs() {
        let bytes = example(
            true,
            [[255, 0, 0, 255], [0, 255, 0, 255], [0, 0, 255, 255]],
            true,
        );
        let scene = read_scene(Path::new("."), &bytes, 16).unwrap().0;
        let (a, b) = (&scene.objects[1], &scene.objects[3]);
        assert_eq!(a.uv, [[0.2, 0.2], [0.8, 0.2], [0.2, 0.8]]);
        assert_eq!(a.uv, b.uv);
        assert_eq!(scene.samples[1].len(), 3);
        assert_eq!(scene.samples[3].len(), 3);
        assert_eq!(a.groups[0].material, b.groups[0].material);
        assert!(
            a.groups[0]
                .indices
                .iter()
                .eq(b.groups[0].indices.iter().rev())
        );
        let inverse = scene.basis.inverse();
        for (u, v) in scene.samples[1].iter().zip(&scene.samples[3]) {
            let undo = |p: &[f32; 6]| inverse.transform_point3(glam::Vec3::from_slice(p));
            let original = undo(u);
            assert!((original * glam::Vec3::new(-1., 1., 1.) - undo(v)).length() < 1e-5);
        }
    }

    #[test]
    fn per_primitive_linear_color_and_alpha() {
        let rgb = [[255, 0, 0, 128], [0, 255, 0, 128], [0, 0, 255, 128]];
        let load = |colors| {
            read_scene(Path::new("."), &example(true, colors, false), 16)
                .unwrap()
                .0
                .paint_with_layout(16, false, None, false, false)
                .unwrap()
        };
        let painted = load(rgb);
        let sample = |i: usize| &painted.atlas[i * 10..i * 10 + 4];
        assert_eq!(sample(2 * 16 + 2), [255; 4]);
        // The first texel center is one eighth of each unit UV axis.
        // Linear barycentric weights (.75,.125,.125) then sRGB transfer.
        assert_eq!(sample(2 * 16 + 10), [225, 99, 99, 128]);
        assert!(!painted.stage.tiles[1].constant);
        assert!(
            painted
                .stage
                .material_audit
                .unwrap()
                .contains(&"baked_vertex_colors".to_owned())
        );
        let uniform = load([[128, 255, 0, 128]; 3]);
        assert_eq!(&uniform.atlas[100..104], [188, 255, 0, 128]);
        assert!(uniform.stage.tiles[1].constant);
        let white = load([[255; 4]; 3]);
        assert_eq!(white.stage.tiles.len(), 1);
    }

    #[test]
    fn reject_unnormalized_colors_and_varying_opacity() {
        let rgb = [[255, 0, 0, 128], [0, 255, 0, 128], [0, 0, 255, 128]];
        let mut mixed = rgb;
        mixed[0][3] = 0;
        for (bytes, expected) in [
            (example(false, rgb, false), "invalid COLOR_0 accessor"),
            (
                example(true, mixed, false),
                "varying COLOR_0 opacity requires Blender",
            ),
        ] {
            let Err(error) = read_scene(Path::new("."), &bytes, 16) else {
                panic!("expected {expected}");
            };
            assert_eq!(error.to_string(), expected);
        }
    }

    #[test]
    fn reject_overlap_degeneracy_and_excess_work() {
        let uv = [[0., 0.], [1., 0.], [0., 1.], [0., 0.]];
        let colors = [Vec3::X, Vec3::Y, Vec3::Z, Vec3::ONE];
        for (indices, mut budget, expected) in [
            (
                &[0, 1, 2, 3, 1, 2][..],
                1000,
                "conflicting COLOR_0 on overlapping UVs",
            ),
            (&[0, 3, 1], 1000, "varying COLOR_0 on degenerate UVs"),
            (&[0, 1, 2], 1, "COLOR_0 raster budget exceeded"),
        ] {
            let error = bake(&colors, &uv, indices, 16, 8, false, &mut budget).unwrap_err();
            assert_eq!(error.to_string(), expected);
        }
        let a = bake(&colors, &uv, &[0, 1, 2], 16, 8, false, &mut 128).unwrap();
        let b = bake(&colors, &uv, &[0, 2, 1], 16, 8, false, &mut 128).unwrap();
        for (u, v) in a.iter().zip(b) {
            assert!((*u - v).abs().max_element() < 1e-5);
        }
    }

    #[test]
    fn collapsed_uv_conflicts_are_independent_of_draw_order() {
        let uv = [[0.5; 2]; 6];
        let colors = [Vec3::X, Vec3::X, Vec3::X, Vec3::Z, Vec3::Z, Vec3::Z];
        for idx in [[0, 1, 2, 3, 4, 5], [3, 4, 5, 0, 1, 2]] {
            let error = bake(&colors, &uv, &idx, 8, 8, false, &mut 1000).unwrap_err();
            assert_eq!(error.to_string(), "conflicting COLOR_0 on degenerate UVs");
            assert!(bake(&[Vec3::X; 6], &uv, &idx, 8, 8, false, &mut 1000).is_ok());
        }
    }

    #[test]
    fn collapsed_uv_and_triangle_check_the_same_texel_in_either_order() {
        let mut uv = [[0.375; 2]; 6];
        uv[3..].copy_from_slice(&[[0., 0.], [1., 0.], [0., 1.]]);
        let colors = [Vec3::X, Vec3::X, Vec3::X, Vec3::Z, Vec3::Z, Vec3::Z];
        for idx in [[0, 1, 2, 3, 4, 5], [3, 4, 5, 0, 1, 2]] {
            // The point lands on texel (12, 12) inside the blue triangle.
            let error = bake(&colors, &uv, &idx, 32, 32, false, &mut 2000).unwrap_err();
            assert_eq!(error.to_string(), "conflicting COLOR_0 on overlapping UVs");
            let tile = bake(&[Vec3::Z; 6], &uv, &idx, 32, 32, false, &mut 2000).unwrap();
            assert_eq!(tile[12 * 32 + 12], Vec3::Z);
        }
    }

    #[test]
    fn collapsed_uv_on_interpolated_edge_checks_both_orders() {
        let mut uv = [[0.375, 0.625]; 6];
        uv[3..].copy_from_slice(&[[0., 0.], [0.875, 0.125], [0.125, 0.875]]);
        // Texel (12, 19) is two thirds along the green-blue edge, but
        // computing the opposite weight as 1 - 1/3 - 2/3 gives a negative f32.
        let edge = Vec3::new(0., 1. / 3., 2. / 3.);
        for idx in [[0, 1, 2, 3, 4, 5], [3, 4, 5, 0, 1, 2]] {
            let mut colors = [Vec3::X, Vec3::X, Vec3::X, Vec3::X, Vec3::Y, Vec3::Z];
            let error = bake(&colors, &uv, &idx, 32, 32, false, &mut 2000).unwrap_err();
            assert_eq!(error.to_string(), "conflicting COLOR_0 on overlapping UVs");
            colors[..3].fill(edge);
            let tile = bake(&colors, &uv, &idx, 32, 32, false, &mut 2000).unwrap();
            assert!(tile[19 * 32 + 12].abs_diff_eq(edge, 1e-6));
        }
    }

    #[test]
    fn generated_islands_need_disjoint_bilinear_footprints() {
        let mut pos = vec![[0.; 6]; 3];
        let mut colors = vec![Vec3::X, Vec3::Y, Vec3::Z];
        let mut uv = vec![];
        let mut idx = [0, 0, 0, 1, 1, 1, 2, 2, 2];
        unwrap(&mut pos, &mut uv, &mut colors, &mut idx).unwrap();
        for (w, h) in [(8, 16), (16, 8)] {
            let error = bake(&colors, &uv, &idx, w, h, true, &mut 1000).unwrap_err();
            assert_eq!(
                error.to_string(),
                "increase atlas size to separate generated COLOR_0 islands"
            );
        }
        let tile = bake(&colors, &uv, &idx, 10, 10, true, &mut 1000).unwrap();
        assert_eq!(tile[24], Vec3::X);
        assert_eq!(tile[25], Vec3::Y);
        assert_eq!(tile[52], Vec3::Z);
    }

    #[test]
    fn generated_unwrap_preserves_corner_colors() {
        let source = [[0.; 6], [1.; 6], [2.; 6], [3.; 6]];
        let rgb = [Vec3::X, Vec3::Y, Vec3::Z, Vec3::ONE];
        let mut pos = source.to_vec();
        let mut colors = rgb.to_vec();
        let mut uv = vec![];
        let order = [0usize, 1, 2, 1, 2, 3];
        let mut idx = order.map(|i| i as u32);
        unwrap(&mut pos, &mut uv, &mut colors, &mut idx).unwrap();
        assert_eq!(idx, [0, 1, 2, 3, 4, 5]);
        assert_eq!(pos, order.map(|i| source[i]));
        assert_eq!(colors, order.map(|i| rgb[i]));
        assert_ne!(uv[3], uv[1]);
        let tile = bake(&colors, &uv, &idx, 24, 24, true, &mut 5000).unwrap();
        // Both samples lie one quarter along each leg of the triangle.
        assert!(tile[5 * 24 + 5].abs_diff_eq(Vec3::new(0.5, 0.25, 0.25), 1e-6));
        assert!(tile[5 * 24 + 15].abs_diff_eq(Vec3::new(0.25, 0.75, 0.5), 1e-6));
    }
}
