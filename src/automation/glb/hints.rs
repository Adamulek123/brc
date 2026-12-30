//! Source hints for direct fits. Mirror read_scene and Scene::check_export
//! without decoding pixels, transforming instances or allocating an atlas.
use super::*;
use gltf::material::AlphaMode;

#[derive(Default)]
pub(super) struct ImageInfo {
    pub width: usize,
    pub height: usize,
    pub alpha: bool,
    pub issue: Option<&'static str>,
    used: bool,
}

impl ImageInfo {
    pub fn new(width: usize, height: usize, matches_mime: bool) -> Self {
        let issue = if width > 4096 || height > 4096 {
            Some("oversized_texture")
        } else if !matches_mime {
            Some("image_format_mismatch")
        } else {
            None
        };
        Self {
            width,
            height,
            issue,
            ..Self::default()
        }
    }

    pub fn failed(code: &'static str) -> Self {
        Self {
            issue: Some(code),
            ..Self::default()
        }
    }

    pub fn rgba_bytes(&self) -> u64 {
        self.width as u64 * self.height as u64 * 4
    }
}

#[derive(Default)]
pub(super) struct Bindings {
    pub sets: BTreeSet<u32>,
    pub primary: BTreeSet<u32>,
    pub textures: BTreeSet<usize>,
    pub checked: bool,
}

#[derive(Default)]
pub(super) struct Hints {
    pub images: Vec<ImageInfo>,
    blockers: BTreeMap<&'static str, Value>,
    largest_mesh: Option<(usize, usize, usize)>,
    color_vertices: usize,
}

impl Hints {
    // One example per kind bounds reply size even on large assemblies.
    pub fn block(&mut self, code: &'static str, mut example: Value) {
        self.blockers.entry(code).or_insert_with(|| {
            example["code"] = json!(code);
            example
        });
    }

    pub fn summary(&self) -> Value {
        let (status, format, action) = if self.blockers.is_empty() {
            (
                "candidate",
                Some("glb"),
                "Try --format auto. Import, fit limits and visual checks are still untested.",
            )
        } else if self.blockers.keys().all(|&code| {
            matches!(
                code,
                "transparency" | "transmission" | "diffuse_transmission" | "emission"
            )
        }) {
            (
                "blocked",
                Some("module"),
                "Try --format module and review material approximations.",
            )
        } else {
            (
                "unsupported",
                None,
                if self.blockers.contains_key("missing_default_scene") {
                    "Select a default scene or export one scene, then inspect again."
                } else if self.blockers.contains_key("gpu_instancing") {
                    "Realize GPU instances before exporting the source again."
                } else {
                    "Correct the source or evaluate it in Blender before fitting."
                },
            )
        };
        json!({"status":status, "recommended_format":format, "action":action,
            "blockers":self.blockers.values().collect::<Vec<_>>()})
    }

    pub fn check_surface(&mut self, has_surface: bool) {
        if !has_surface && !self.blockers.contains_key("unsupported_topology") {
            self.block("empty_geometry", json!({}));
        }
    }

    pub fn mesh(&mut self, mesh: usize, instances: usize, triangles: usize) {
        if triangles > self.largest_mesh.map_or(0, |(_, _, n)| n) {
            self.largest_mesh = Some((mesh, instances, triangles));
        }
    }

    pub fn cost_drivers(&self) -> Value {
        let mesh = self
            .largest_mesh
            .map(|(i, instances, n)| json!({"mesh":i,"instances":instances,"triangles":n}));
        let image = self.images.iter().enumerate()
            .filter(|(_, im)| im.used && im.rgba_bytes() != 0)
            .max_by_key(|(_, im)| im.rgba_bytes())
            .map(|(i,im)| json!({"image":i,"width":im.width,"height":im.height,"rgba_bytes":im.rgba_bytes()}));
        json!({"largest_mesh":mesh,"largest_image":image})
    }

    pub fn document(&mut self, doc: &Document) {
        if doc.scenes().len() > 1 && doc.default_scene().is_none() {
            self.block(
                "missing_default_scene",
                json!({"scenes":doc.scenes().len()}),
            );
        }
        let unlit = doc
            .materials()
            .any(|m| m.extension_value("KHR_materials_unlit").is_some());
        for ext in doc.extensions_used() {
            if !(known_layer(ext)
                || matches!(
                    ext,
                    "KHR_texture_transform"
                        | "KHR_materials_variants"
                        | "KHR_materials_iridescence"
                )
                || (ext == "KHR_materials_unlit" && !unlit))
            {
                self.block("unsupported_extension", json!({"extension":ext}));
                break;
            }
        }
    }

    pub fn material(&mut self, doc: &Document, m: gltf::Material<'_>, bindings: &Bindings) {
        let mat = m.index();
        for (ext, value) in m.extensions().into_iter().flatten() {
            if !known_layer(ext) || !value.is_object() {
                self.block(
                    "unsupported_material_extension",
                    json!({"material":mat,"extension":ext}),
                );
                break;
            }
        }
        if m.extension_value("KHR_materials_clearcoat")
            .is_some_and(|v| v.get("clearcoatNormalTexture").is_some())
        {
            self.block("clearcoat_normal", json!({"material":mat}));
        }
        if bindings.primary.len() > 1 {
            self.block("mixed_uv_sets", json!({"material":mat}));
        }
        for &index in &bindings.textures {
            let Some(tex) = doc.textures().nth(index) else {
                self.block("invalid_texture", json!({"material":mat,"texture":index}));
                continue;
            };
            let sampler = tex.sampler();
            use gltf::texture::WrappingMode::Repeat;
            if sampler.wrap_s() != Repeat || sampler.wrap_t() != Repeat {
                self.block("non_repeating_texture", json!({"texture":index}));
            }
            let image = tex.source().index();
            self.images[image].used = true;
            if let Some(code) = self.images[image].issue {
                self.block(code, json!({"image":image}));
            }
        }
        let pbr = m.pbr_metallic_roughness();
        if pbr
            .base_color_factor()
            .into_iter()
            .chain(m.emissive_factor())
            .chain([pbr.metallic_factor(), pbr.roughness_factor()])
            .any(|x| !(0.0..=1.0).contains(&x))
            || m.alpha_cutoff().is_some_and(|x| x < 0.)
            || m.occlusion_texture()
                .is_some_and(|t| !(0.0..=1.0).contains(&t.strength()))
        {
            self.block("invalid_material_factor", json!({"material":mat}));
        }
        if let Some(ior) = m
            .extension_value("KHR_materials_ior")
            .and_then(|v| v.get("ior"))
            && !ior.as_f64().is_some_and(|x| valid_ior(x as f32))
        {
            self.block(
                "invalid_material_factor",
                json!({"material":mat,"factor":"ior"}),
            );
        }
        for (ext, key, code) in [
            (
                "KHR_materials_transmission",
                "transmissionFactor",
                "transmission",
            ),
            (
                "KHR_materials_diffuse_transmission",
                "diffuseTransmissionFactor",
                "diffuse_transmission",
            ),
            (
                "KHR_materials_emissive_strength",
                "emissiveStrength",
                "emission",
            ),
        ] {
            let emission = code == "emission";
            let factor = m
                .extension_value(ext)
                .and_then(|v| v.get(key))
                .map_or(if emission { 1. } else { 0. }, |v| {
                    v.as_f64().unwrap_or(f64::NAN) as f32
                });
            if !factor.is_finite() || factor < 0. || (!emission && factor > 1.) {
                self.block(
                    "invalid_material_factor",
                    json!({"material":mat,"factor":key}),
                );
            } else if factor > 0. && (!emission || m.emissive_factor().iter().any(|&v| v > 0.)) {
                self.block(code, json!({"material":mat}));
            }
        }
    }

    pub fn primitive(
        &mut self,
        mesh: usize,
        p: &gltf::Primitive<'_>,
        g: &Geometry,
        bin: &[u8],
        instances: usize,
        textured: bool,
    ) {
        let location = || json!({"mesh":mesh,"primitive":p.index()});
        if p.morph_targets().len() > 0 {
            self.block("morph_targets", location());
        }
        if p.attributes()
            .any(|(s, _)| matches!(s, Semantic::Joints(_) | Semantic::Weights(_)))
        {
            self.block("joint_or_weight_attributes", location());
        }
        let m = p.material();
        let mode = m.alpha_mode();
        let vertex = match self.vertex_alpha(p, g, bin, instances, textured) {
            Ok(alpha) => alpha,
            Err(code) => {
                self.block(code, location());
                return;
            }
        };
        if mode == AlphaMode::Opaque {
            return;
        }
        let pbr = m.pbr_metallic_roughness();
        let alpha = pbr.base_color_factor()[3] * vertex;
        let plane = pbr
            .base_color_texture()
            .is_some_and(|t| self.images[t.texture().source().index()].alpha);
        let cutoff = m.alpha_cutoff().unwrap_or(0.5);
        if plane
            || (mode == AlphaMode::Blend && alpha != 1.)
            || (mode == AlphaMode::Mask && alpha < cutoff)
        {
            self.block(
                "transparency",
                json!({
                    "mesh":mesh,"primitive":p.index(),"material":m.index(),"opacity":alpha,
                    "alpha_plane":plane,"cutoff":(mode == AlphaMode::Mask).then_some(cutoff),
                }),
            );
        }
    }

    // Only referenced vertices affect opacity. Charge the complete accessor
    // per instance, but read it once per stored primitive like the geometry.
    fn vertex_alpha(
        &mut self,
        p: &gltf::Primitive<'_>,
        g: &Geometry,
        bin: &[u8],
        instances: usize,
        textured: bool,
    ) -> Result<f32, &'static str> {
        let Some(a) = p.get(&Semantic::Colors(0)) else {
            return Ok(1.);
        };
        let count = g.positions.len();
        if a.count() != count
            || !matches!(a.dimensions(), D::Vec3 | D::Vec4)
            || !matches!(
                (a.data_type(), a.normalized()),
                (T::F32, false) | (T::U8 | T::U16, true)
            )
        {
            return Err("invalid_vertex_colors");
        }
        self.color_vertices += count * instances;
        if self.color_vertices > 1_000_000 {
            return Err("vertex_color_budget");
        }
        let mut used = vec![false; count];
        for &i in &g.indices {
            used[i as usize] = true;
        }
        let mode = p.material().alpha_mode();
        let mut first = None;
        let mut varying = false;
        let colors = p
            .reader(|_| Some(bin))
            .read_colors(0)
            .ok_or("invalid_vertex_colors")?;
        for (c, drawn) in colors.into_rgba_f32().zip(used) {
            if c.iter().any(|v| !(0.0..=1.0).contains(v)) {
                return Err("invalid_vertex_colors");
            }
            if drawn {
                let base = first.get_or_insert(c);
                if mode != AlphaMode::Opaque && base[3] != c[3] {
                    return Err("varying_vertex_opacity");
                }
                varying |= base[..3] != c[..3];
            }
        }
        if varying && g.uv.is_none() {
            self.color_vertices += g.indices.len().saturating_sub(count) * instances;
            if self.color_vertices > 1_000_000 {
                return Err("vertex_color_budget");
            }
            if g.indices.len() > 3 * 1024 && !textured {
                return Err("dense_vertex_colors");
            }
        }
        Ok(first.ok_or("invalid_vertex_colors")?[3])
    }
}
