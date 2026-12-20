//! One replaceable entry per frame. Never persist scores or Studio captures.
//! A changed binary, fixture, camera profile or damaged entry forces regeneration.
use crate::{hash, pixels::Image};
use anyhow::Result;
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{BufWriter, Read, Write},
    path::{Path, PathBuf},
};

#[derive(Clone)]
pub struct Cache {
    binary: String,
    root: PathBuf,
    pub hits: usize,
}
pub struct Entry {
    path: PathBuf,
    key: String,
}
pub struct Hit {
    // The packet is streamed into the new run instead of loading multi-MiB
    // texture payloads into a second buffer. Its digest is always recalculated.
    digest: String,
    data: Vec<u8>,
    image_len: usize,
}

impl Cache {
    pub fn new(root: PathBuf) -> Result<Self> {
        let mut h = Sha256::new();
        let mut reader = fs::File::open(std::env::current_exe()?)?;
        let mut block = [0u8; 32768];
        loop {
            let n = reader.read(&mut block)?;
            if n == 0 {
                break;
            }
            h.update(&block[..n]);
        }
        Ok(Self {
            binary: crate::hex(&h.finalize()),
            root,
            hits: 0,
        })
    }
    pub fn slot(&self, frame: &str, fixture: &str, samples: u32, texture: Option<&Image>) -> Entry {
        let shape = texture.map(|t| (t.w, t.h));
        Entry {
            path: self.root.join(frame).with_extension("frame"),
            key: hash(format!("{}:{fixture}:{samples}:{shape:?}", self.binary).as_bytes()),
        }
    }
}
impl Entry {
    pub fn load(&self, stem: &Path) -> Option<Hit> {
        let mut file = fs::File::open(&self.path).ok()?;
        // Header: input key, checksum of key/lengths/packet digest/PNGs, two lengths.
        let mut header = [0u8; 104];
        file.read_exact(&mut header).ok()?;
        if header[..64] != *self.key.as_bytes() {
            return None;
        }
        let len = usize::try_from(file.metadata().ok()?.len())
            .ok()?
            .checked_sub(header.len())?;
        let mut remaining = u32::from_le_bytes(header[96..100].try_into().ok()?) as usize;
        let image_len = u32::from_le_bytes(header[100..].try_into().ok()?) as usize;
        let tail = len.checked_sub(remaining)?;
        if image_len >= tail || len > 32 * 1024 * 1024 {
            return None;
        }
        let mut packet_hash = Sha256::new();
        let mut dest = fs::File::create(stem.with_extension("json")).ok()?;
        let mut scratch = vec![0u8; remaining.min(128 * 1024)];
        while remaining > 0 {
            let count = remaining.min(scratch.len());
            let block = &mut scratch[..count];
            file.read_exact(block).ok()?;
            packet_hash.update(&*block);
            dest.write_all(block).ok()?;
            remaining -= count;
        }
        let digest = crate::hex(&packet_hash.finalize());
        let mut data = vec![0; tail];
        file.read_exact(&mut data).ok()?;
        let mut h = Sha256::new();
        h.update(self.key.as_bytes());
        h.update(&header[96..]);
        h.update(digest.as_bytes());
        h.update(&data);
        if h.finalize()[..] != header[64..96] {
            return None;
        }
        Some(Hit {
            digest,
            data,
            image_len,
        })
    }
    pub fn store(&self, path: &Path, digest: &str, image: &[u8], panel: &[u8]) -> Result<()> {
        let mut packet = fs::File::open(path)?;
        fs::create_dir_all(self.path.parent().unwrap())?;
        let temp = self
            .path
            .with_extension(format!("tmp-{}", std::process::id()));
        let mut h = Sha256::new();
        h.update(self.key.as_bytes());
        let lengths = [
            u32::try_from(packet.metadata()?.len())?.to_le_bytes(),
            (image.len() as u32).to_le_bytes(),
        ];
        h.update(lengths.as_flattened());
        h.update(digest.as_bytes());
        h.update(image);
        h.update(panel);
        let mut file = BufWriter::new(fs::File::create(&temp)?);
        file.write_all(self.key.as_bytes())?;
        file.write_all(&h.finalize())?;
        file.write_all(lengths.as_flattened())?;
        std::io::copy(&mut packet, &mut file)?;
        file.write_all(image)?;
        file.write_all(panel)?;
        file.flush()?;
        drop(file);
        fs::rename(&temp, &self.path)?;
        Ok(())
    }
}
impl Hit {
    pub fn render(self, stem: &Path) -> Result<(Image, String)> {
        let actual = &self.data[..self.image_len];
        let image = Image::decode(std::io::Cursor::new(actual))?;
        fs::write(stem.with_extension("png"), actual)?;
        fs::write(
            stem.with_file_name(format!(
                "{}-compare.png",
                stem.file_name().unwrap().to_string_lossy()
            )),
            &self.data[self.image_len..],
        )?;
        Ok((image, self.digest))
    }
}

#[test]
fn verify_all_inputs_and_cached_parts_before_reuse() -> Result<()> {
    let root = Path::new(".local").join(format!(
        "test-preview-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_nanos()
    ));
    fs::create_dir_all(".local")?;
    fs::create_dir(&root)?;
    let mut cache = Cache::new(root.clone())?;
    let stem = root.join("output");
    let source = root.join("packet.json");
    let packet = vec![b'X'; 200_001];
    let digest = hash(&packet);
    fs::write(&source, &packet)?;
    let mut frame = Image::new(2, 1);
    frame.data[0] = [11, 120, 255];
    let image = frame.encode()?;
    let entry = cache.slot("case/1", "fixture", 4, Some(&frame));
    entry.store(&source, &digest, &image, &image)?;
    let (result, key) = entry.load(&stem).unwrap().render(&stem)?;
    assert_eq!(key, digest);
    assert_eq!(fs::read(stem.with_extension("json"))?, packet);
    assert_eq!(result.data, frame.data);
    assert_eq!(fs::read(root.join("output-compare.png"))?, image);
    for changed in [
        cache.slot("case/1", "fixture", 32, Some(&frame)),
        cache.slot("case/1", "different", 4, Some(&frame)),
        cache.slot("case/1", "fixture", 4, Some(&Image::new(1, 2))),
    ] {
        assert!(changed.load(&stem).is_none());
    }
    cache.binary.push('x');
    assert!(
        cache
            .slot("case/1", "fixture", 4, Some(&frame))
            .load(&stem)
            .is_none()
    );
    let clean = fs::read(&entry.path)?;
    for offset in [0, 64, 96, 104, 104 + packet.len(), clean.len() - 1] {
        let mut bytes = clean.clone();
        bytes[offset] ^= 1;
        fs::write(&entry.path, bytes)?;
        assert!(entry.load(&stem).is_none());
    }
    fs::write(&entry.path, &clean[..40])?;
    assert!(entry.load(&stem).is_none());
    entry.store(&source, &digest, &image, &image)?;
    assert!(entry.load(&stem).is_some());
    fs::remove_dir_all(root)?;
    Ok(())
}
