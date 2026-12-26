use super::*;
use crate::scene::angles::Controls;
impl Scene {
    pub(in crate::scene) fn angle_controls(&self) -> Result<Controls> {
        ensure!(
            self.objects.len() == self.samples.len(),
            "inconsistent source angle sample count"
        );
        let center = (self.lo + self.hi) * 0.5;
        let scale = 3.65 / (self.hi - self.lo).max_element();
        let lut = decode_table();
        Controls::build("decoded_glb", |target| {
            for (obj, points) in self.objects.iter().zip(self.samples.iter()) {
                for group in &obj.groups {
                    let m = &self.materials[group.material];
                    let repeat = m.min.min_element() < -0.0001 || m.max.max_element() > 1.0001;
                    let span = (m.max - m.min).max(Vec2::splat(1e-4));
                    let color = m.color.map(|map| Sample::new(map, &self.images, &[]));
                    if let Some(t) = &m.tint {
                        ensure!(t.colors.len() == points.len(), "inconsistent vertex colors");
                    }
                    target.draw(
                        &group.indices,
                        &obj.uv,
                        |i| (Vec3::from_slice(&points[i]) - center) * scale,
                        |uv, [i, j, k], bary| {
                            // Direct import normalizes repeating ranges to the atlas tile.
                            let uv = if repeat { m.min + uv * span } else { uv };
                            let tint = m.tint.as_ref().map_or(Vec3::ONE, |t| {
                                t.colors[i] * bary.x + t.colors[j] * bary.y + t.colors[k] * bary.z
                            });
                            m.base * tint * color.map_or(Vec3::ONE, |c| c.rgb(uv, Some(lut), None))
                        },
                    )?;
                }
            }
            Ok(())
        })
    }
}
