//! A bounded reader for the little-endian 64-bit Blender 4.5 file layout.
//! Saved pointers are opaque file-local identifiers. Never cast them to addresses.
use anyhow::{Context, Result, bail, ensure};
use std::collections::{BTreeMap, HashMap};

struct Cursor<'a>(&'a [u8]);
impl<'a> Cursor<'a> {
    fn take(&mut self, n: usize) -> Result<&'a [u8]> {
        let (part, rest) = self.0.split_at_checked(n).context("truncated .blend")?;
        self.0 = rest;
        Ok(part)
    }
    fn word(&mut self) -> Result<usize> {
        Ok(u32::from_le_bytes(self.take(4)?.try_into()?) as usize)
    }
    fn short(&mut self) -> Result<usize> {
        Ok(u16::from_le_bytes(self.take(2)?.try_into()?) as usize)
    }
    fn tag(&mut self, tag: &[u8]) -> Result<()> {
        self.take(self.0.len() % 4)?;
        ensure!(self.take(tag.len())? == tag, "unsupported SDNA section");
        Ok(())
    }
    fn names(&mut self) -> Result<Vec<&'a str>> {
        let count = self.word()?;
        ensure!(count <= 32768, "SDNA name limit");
        (0..count)
            .map(|_| {
                let end = self
                    .0
                    .iter()
                    .take(256)
                    .position(|&b| b == 0)
                    .context("invalid SDNA string")?;
                Ok(std::str::from_utf8(&self.take(end + 1)?[..end])?)
            })
            .collect()
    }
}
struct Block<'a> {
    ty: usize,
    data: &'a [u8],
    count: usize,
}
impl Block<'_> {
    fn validate_count(&self, record: &Record<'_>) -> Result<()> {
        ensure!(
            self.ty == 0 || record.size.checked_mul(self.count) == Some(self.data.len()),
            "invalid {} array",
            record.ty
        );
        // Dna::blocks visits only block starts. Never skip later records
        // when counting scenes, validating visibility or collecting clips.
        if matches!(
            record.ty,
            "Scene" | "Library" | "Collection" | "LayerCollection" | "bAction"
        ) {
            ensure!(self.count == 1, "unsupported {} array", record.ty);
        }
        Ok(())
    }
}
struct Field<'a> {
    ty: &'a str,
    offset: usize,
    length: usize,
    pointer: bool,
}
struct Record<'a> {
    ty: &'a str,
    size: usize,
    fields: HashMap<&'a str, Field<'a>>,
}
pub(super) struct Dna<'a> {
    blocks: BTreeMap<u64, Block<'a>>,
    records: Vec<Record<'a>>,
    index: HashMap<&'a str, usize>,
}

fn schema(data: &[u8]) -> Result<Vec<Record<'_>>> {
    ensure!(data.len() <= 1024 * 1024, "SDNA size limit");
    let mut c = Cursor(data);
    c.tag(b"SDNANAME")?;
    let names = c.names()?;
    c.tag(b"TYPE")?;
    let types = c.names()?;
    c.tag(b"TLEN")?;
    let sizes = (0..types.len())
        .map(|_| c.short())
        .collect::<Result<Vec<_>>>()?;
    c.tag(b"STRC")?;
    let count = c.word()?;
    ensure!((1..=8192).contains(&count), "SDNA record limit");
    let mut records = Vec::with_capacity(count);
    let mut total = 0;
    for _ in 0..count {
        let id = c.short()?;
        let size = *sizes.get(id).context("missing record size")?;
        let mut fields = HashMap::new();
        let mut offset = 0usize;
        let n = c.short()?;
        total += n;
        ensure!(total <= 65536, "SDNA field limit");
        for _ in 0..n {
            let t = c.short()?;
            let ty = *types.get(t).context("unknown SDNA type")?;
            let raw = *names.get(c.short()?).context("unknown SDNA field")?;
            let pointer = raw.contains('*');
            let mut length = if pointer { 8 } else { sizes[t] };
            let mut pieces = raw.split('[');
            let name = pieces.next().unwrap().trim_start_matches('*');
            for dim in pieces {
                let dim = dim
                    .strip_suffix(']')
                    .context("bad SDNA array")?
                    .parse::<usize>()?;
                length = length.checked_mul(dim).context("SDNA array overflow")?;
            }
            let old = fields.insert(
                name,
                Field {
                    ty,
                    offset,
                    length,
                    pointer,
                },
            );
            offset = offset.checked_add(length).context("SDNA offset overflow")?;
            ensure!(
                old.is_none() && offset <= size,
                "invalid SDNA layout for {}",
                types[id]
            );
        }
        ensure!(offset == size, "wrong SDNA size for {}", types[id]);
        records.push(Record {
            ty: types[id],
            size,
            fields,
        });
    }
    Ok(records)
}

impl<'a> Dna<'a> {
    pub(super) fn parse(data: &'a [u8]) -> Result<Self> {
        let mut c = Cursor(data);
        ensure!(
            c.take(12)? == b"BLENDER-v405",
            "direct import requires an uncompressed 64-bit little-endian Blender 4.5 file"
        );
        let mut blocks = BTreeMap::new();
        let mut block_count = 0;
        let mut dna = None;
        loop {
            let code = c.take(4)?;
            let n = c.word()?;
            let address = u64::from_le_bytes(c.take(8)?.try_into()?);
            let ty = c.word()?;
            let count = c.word()?;
            let bytes = c.take(n)?;
            if code == b"ENDB" {
                ensure!(n == 0 && c.0.is_empty(), "invalid .blend end");
                break;
            }
            if code == b"DNA1" {
                ensure!(dna.replace(bytes).is_none(), "duplicate schema");
                continue;
            }
            block_count += 1;
            ensure!(
                address != 0 && n > 0 && count > 0 && block_count <= 100_000,
                "invalid or excessive .blend blocks"
            );
            // Blender 4.5 writes RenderInfo from a temporary stack variable.
            // Its address can be reused by GLOB on Linux. REND contains only
            // two frame numbers and a scene name, never a pointer target.
            if code == b"REND" {
                ensure!(
                    ty == 0 && count == 1 && n == 72,
                    "invalid .blend RenderInfo"
                );
                continue;
            }
            ensure!(
                blocks
                    .insert(
                        address,
                        Block {
                            ty,
                            data: bytes,
                            count
                        }
                    )
                    .is_none(),
                "duplicate .blend block address"
            );
        }
        let records = schema(dna.context("missing SDNA")?)?;
        let index = records
            .iter()
            .enumerate()
            .map(|(i, r)| (r.ty, i))
            .collect::<HashMap<_, _>>();
        ensure!(index.len() == records.len(), "duplicate SDNA type");
        let mut end = 0;
        for (&addr, b) in &blocks {
            let r = records.get(b.ty).context("invalid SDNA type index")?;
            ensure!(addr >= end, "overlapping .blend blocks");
            end = addr
                .checked_add(b.data.len() as u64)
                .context("block address overflow")?;
            b.validate_count(r)?;
        }
        Ok(Self {
            blocks,
            records,
            index,
        })
    }
    fn block(&self, p: u64) -> Result<(&Block<'a>, usize)> {
        let (&addr, b) = self
            .blocks
            .range(..=p)
            .next_back()
            .context("missing .blend pointer")?;
        let off = usize::try_from(p - addr)?;
        ensure!(off < b.data.len(), "unresolved .blend pointer");
        Ok((b, off))
    }
    pub(super) fn blocks(&self, ty: &str) -> Vec<u64> {
        self.blocks
            .iter()
            .filter(|(_, b)| self.records[b.ty].ty == ty)
            .map(|(&addr, _)| addr)
            .collect()
    }
    pub(super) fn actions_in_file_order(&self) -> impl Iterator<Item = u64> {
        let mut actions: Vec<_> = self
            .blocks
            .iter()
            .filter(|(_, b)| self.records[b.ty].ty == "bAction")
            .map(|(&addr, b)| (b.data.as_ptr(), addr))
            .collect();
        actions.sort_unstable();
        actions.into_iter().map(|(_, addr)| addr)
    }
    fn checked_block(&self, p: u64, ty: &str) -> Result<(&Block<'a>, usize)> {
        let (b, i) = self.block(p)?;
        let real = &self.records[b.ty];
        ensure!(
            real.ty == ty && real.size > 0 && i % real.size == 0,
            "expected {}, got {}",
            ty,
            real.ty
        );
        Ok((b, i))
    }
    pub(super) fn require(&self, p: u64, ty: &str) -> Result<()> {
        self.checked_block(p, ty).map(|_| ())
    }
    pub(super) fn item(&self, p: u64, ty: &str, index: usize) -> Result<u64> {
        let (b, offset) = self.checked_block(p, ty)?;
        let size = self.records[b.ty].size;
        ensure!(
            index < (b.data.len() - offset) / size,
            "{ty} array index out of bounds"
        );
        Ok(p + (index * size) as u64)
    }
    pub(super) fn bytes(&self, p: u64, path: &str) -> Result<&'a [u8]> {
        let (b, mut offset) = self.block(p)?;
        if path.is_empty() {
            return Ok(&b.data[offset..]);
        }
        let mut record = &self.records[b.ty];
        ensure!(
            record.size > 0 && offset % record.size == 0,
            "unaligned {}.{}",
            record.ty,
            path
        );
        let mut pieces = path.split('.').peekable();
        while let Some(name) = pieces.next() {
            let field = record
                .fields
                .get(name)
                .with_context(|| format!("missing {}.{name}", record.ty))?;
            offset += field.offset;
            if pieces.peek().is_none() {
                return b
                    .data
                    .get(offset..offset + field.length)
                    .context("bad field bounds");
            }
            record = &self.records[*self.index.get(field.ty).context("missing inline type")?];
            ensure!(
                !field.pointer && record.size == field.length,
                "expected inline struct"
            );
        }
        bail!("empty field name")
    }
    pub(super) fn ptr(&self, p: u64, path: &str) -> Result<u64> {
        Ok(u64::from_le_bytes(
            self.bytes(p, path)?
                .get(..8)
                .context("short pointer")?
                .try_into()?,
        ))
    }
    pub(super) fn text(&self, p: u64, path: &str) -> Result<&'a str> {
        let bytes = self.bytes(p, path)?;
        let end = bytes
            .iter()
            .take(4096)
            .position(|&b| b == 0)
            .context("unterminated string")?;
        Ok(std::str::from_utf8(&bytes[..end])?)
    }
    pub(super) fn i(&self, p: u64, path: &str) -> Result<i32> {
        let bytes = self.bytes(p, path)?;
        Ok(match bytes.len() {
            1 => bytes[0] as i8 as i32,
            2 => i16::from_le_bytes(bytes.try_into()?) as i32,
            4 => i32::from_le_bytes(bytes.try_into()?),
            _ => bail!("unexpected integer width for {path}"),
        })
    }
    pub(super) fn f(&self, p: u64, path: &str) -> Result<f32> {
        Ok(self.floats::<1>(p, path)?[0])
    }
    pub(super) fn floats<const N: usize>(&self, p: u64, path: &str) -> Result<[f32; N]> {
        let data = self.bytes(p, path)?;
        ensure!(data.len() == 4 * N, "unexpected float count for {path}");
        let mut result = [0.; N];
        for (out, buf) in result.iter_mut().zip(data.chunks_exact(4)) {
            *out = f32::from_le_bytes(buf.try_into()?);
            ensure!(out.is_finite(), "nonfinite {path}");
        }
        Ok(result)
    }
    pub(super) fn list(&self, p: u64, path: &str) -> Result<Vec<u64>> {
        let bytes = self.bytes(p, path)?;
        ensure!(bytes.len() == 16, "expected ListBase");
        let mut next = u64::from_le_bytes(bytes[..8].try_into()?);
        let last = u64::from_le_bytes(bytes[8..].try_into()?);
        let mut list = Vec::new();
        while next != 0 {
            ensure!(
                list.len() < 16384 && self.ptr(next, "prev")? == list.last().copied().unwrap_or(0),
                "invalid or excessive {path} list"
            );
            list.push(next);
            next = self.ptr(next, "next")?;
        }
        ensure!(
            list.last().copied().unwrap_or(0) == last,
            "inconsistent list tail"
        );
        Ok(list)
    }
}

#[test]
fn block_start_queries_cannot_skip_later_records() -> Result<()> {
    let mut block = Block {
        ty: 1,
        data: &[0; 8],
        count: 2,
    };
    let mut record = Record {
        ty: "BezTriple",
        size: 4,
        fields: HashMap::new(),
    };
    block.validate_count(&record)?;
    for ty in [
        "Scene",
        "Library",
        "Collection",
        "LayerCollection",
        "bAction",
    ] {
        record.ty = ty;
        assert!(block.validate_count(&record).is_err(), "{ty}");
    }
    block.count = 1;
    block.data = &[0; 4];
    block.validate_count(&record)
}
