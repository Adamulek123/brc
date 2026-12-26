use super::*;

// Equality includes every editable attribute. Hard edges and UV seams remain
// separate. Floats compare by original bits including the sign of zero.
pub(super) fn vertex(g: &Geometry, i: usize, normal: [f32; 3]) -> [u32; 12] {
    let [x, y, z] = g.positions[i];
    let [u, v] = g.uv.as_ref().map_or([0.; 2], |uv| uv[i]);
    let [tx, ty, tz, w] = g.tangents.as_ref().map_or([0.; 4], |t| t[i]);
    [
        x, y, z, normal[0], normal[1], normal[2], u, v, tx, ty, tz, w,
    ]
    .map(f32::to_bits)
}

pub(super) struct Builder {
    pub(super) doc: Value,
    bin: Vec<u8>,
}
impl Builder {
    pub fn new(doc: Value, bin: &[u8]) -> Self {
        Self {
            doc,
            bin: bin.to_vec(),
        }
    }

    fn stream(&mut self, mut spec: Value, data: impl Iterator<Item = u32>) -> Result<usize> {
        let start = self.bin.len().next_multiple_of(4);
        self.bin.resize(start, 0);
        for x in data {
            self.bin.extend_from_slice(&x.to_le_bytes());
        }
        ensure!(
            self.bin.len() <= FILE_LIMIT,
            "repaired BIN exceeds size limit"
        );
        let target = if spec["type"] == "SCALAR" {
            34963
        } else {
            34962
        };
        let views = self.doc["bufferViews"]
            .as_array_mut()
            .context("missing buffer views")?;
        spec["bufferView"] = json!(views.len());
        views.push(json!({"buffer":0,"target":target,"byteOffset":start,"byteLength":self.bin.len()-start}));
        let accessors = self.doc["accessors"]
            .as_array_mut()
            .context("missing accessors")?;
        accessors.push(spec);
        Ok(accessors.len() - 1)
    }

    pub fn rebuild(&mut self, mi: usize, pi: usize, g: &Geometry) -> Result<()> {
        let mut ids = HashMap::new();
        let mut v = vec![];
        let mut indices = Vec::with_capacity(g.indices.len());
        let mut lo = Vec3::splat(f32::INFINITY);
        let mut hi = Vec3::splat(f32::NEG_INFINITY);
        for tri in g.indices.chunks_exact(3) {
            let Some(flat) = normal(g, tri) else { continue };
            for &i in tri {
                let i = i as usize;
                let n = match &g.normals {
                    Some(normals) if !invalid(normals[i]) => normals[i],
                    Some(normals) => Vec3::from_array(normals[i])
                        .try_normalize()
                        .map_or(flat, |n| n.to_array()),
                    None => flat,
                };
                let k = vertex(g, i, n);
                let idx = *ids.entry(k).or_insert_with(|| {
                    let p = Vec3::from_array(g.positions[i]);
                    lo = lo.min(p);
                    hi = hi.max(p);
                    v.push(k);
                    (v.len() - 1) as u32
                });
                ensure!(v.len() <= VERTEX_LIMIT, "too many repaired vertices");
                indices.push(idx);
            }
        }
        drop(ids);
        let n = v.len();
        debug_assert!(n > 0, "classification rejects all-degenerate primitives");
        let pos=self.stream(json!({"type":"VEC3","componentType":5126,"count":n,"min":lo.to_array(),"max":hi.to_array()}),v.iter().flat_map(|x|x[..3].iter().copied()))?;
        let normals = self.stream(
            json!({"type":"VEC3","componentType":5126,"count":n}),
            v.iter().flat_map(|x| x[3..6].iter().copied()),
        )?;
        let mut attributes = json!({"POSITION":pos,"NORMAL":normals});
        if g.uv.is_some() {
            let uv = self.stream(
                json!({"type":"VEC2","componentType":5126,"count":n}),
                v.iter().flat_map(|x| x[6..8].iter().copied()),
            )?;
            attributes["TEXCOORD_0"] = json!(uv);
        }
        if g.tangents.is_some() {
            let tangent = self.stream(
                json!({"type":"VEC4","componentType":5126,"count":n}),
                v.iter().flat_map(|x| x[8..].iter().copied()),
            )?;
            attributes["TANGENT"] = json!(tangent);
        }
        let idx = self.stream(
            json!({"type":"SCALAR","componentType":5125,"count":indices.len()}),
            indices.into_iter(),
        )?;
        let target = &mut self.doc["meshes"][mi]["primitives"][pi];
        target["attributes"] = attributes;
        target["indices"] = json!(idx);
        Ok(())
    }

    pub fn finish(mut self) -> Result<Vec<u8>> {
        self.doc["buffers"][0]["byteLength"] = json!(self.bin.len());
        let data = serde_json::to_vec(&self.doc)?;
        ensure!(
            data.len() <= JSON_LIMIT && self.bin.len() + data.len() + 34 <= FILE_LIMIT,
            "repaired GLB exceeds size limit"
        );
        Ok(Glb {
            header: gltf::binary::Header {
                magic: *b"glTF",
                version: 2,
                length: 0,
            },
            json: Cow::Owned(data),
            bin: Some(Cow::Owned(self.bin)),
        }
        .to_vec()?)
    }
}
