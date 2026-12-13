//! Narrow PNG fast path for direct imports. None leaves the original reader untouched.
use zlib_rs::{Inflate, InflateFlush, Status};

// Avoid scheduling overhead for small textures. Bound the total scratch for
// two batches to about 1 MiB even at the 4096px input limit.
const MAX_BATCH: usize = 512 * 1024;

pub(super) fn decode(raw: &[u8], width: usize, height: usize, channels: usize) -> Option<Vec<u8>> {
    if !(512..=4096).contains(&width) || !(512..=4096).contains(&height) {
        return None;
    }
    let mut chunks = raw.strip_prefix(b"\x89PNG\r\n\x1a\n")?;
    let header = chunk(&mut chunks, b"IHDR")?;
    if header.len() != 13
        || header[..4] != (width as u32).to_be_bytes()
        || header[4..8] != (height as u32).to_be_bytes()
        || header[8] != 8
        || header[10..] != [0, 0, 0]
        || chunks.get(4..8)? != b"IDAT"
    {
        return None;
    }
    let (idats, mut end) = chunks.split_at(chunks.len().checked_sub(12)?);
    if !chunk(&mut end, b"IEND")?.is_empty() || !end.is_empty() {
        return None;
    }
    match (header[9], channels) {
        (2, 3) => decode_rows::<3>(idats, width, height),
        (6, 4) => decode_rows::<4>(idats, width, height),
        _ => None,
    }
}

fn chunk<'a>(chunks: &mut &'a [u8], kind: &[u8; 4]) -> Option<&'a [u8]> {
    let (len, rest) = chunks.split_first_chunk::<4>()?;
    let len = u32::from_be_bytes(*len);
    if len > i32::MAX as u32 {
        return None;
    }
    let (body, rest) = rest.split_at_checked(4 + len as usize)?;
    let data = body.strip_prefix(kind)?;
    let (crc, rest) = rest.split_first_chunk::<4>()?;
    if crc32fast::hash(body) != u32::from_be_bytes(*crc) {
        return None;
    }
    *chunks = rest;
    Some(data)
}

// Keep IDAT boundaries independent of both deflate blocks and scanlines.
struct Idats<'a> {
    chunks: &'a [u8],
    input: &'a [u8],
    stream: Inflate,
    ended: bool,
}

impl Idats<'_> {
    fn read(&mut self, out: &mut [u8]) -> Option<usize> {
        let mut written = 0;
        while written < out.len() && !self.ended {
            while self.input.is_empty() {
                self.input = chunk(&mut self.chunks, b"IDAT")?;
            }
            let before_in = self.stream.total_in();
            let before_out = self.stream.total_out();
            let status = self
                .stream
                .decompress(self.input, &mut out[written..], InflateFlush::NoFlush)
                .ok()?;
            let consumed = (self.stream.total_in() - before_in) as usize;
            let produced = (self.stream.total_out() - before_out) as usize;
            if consumed == 0 && produced == 0 {
                return None;
            }
            self.input = &self.input[consumed..];
            written += produced;
            self.ended = status == Status::StreamEnd;
        }
        Some(written)
    }

    fn fill(&mut self, out: &mut [u8]) -> Option<()> {
        (self.read(out)? == out.len()).then_some(())
    }

    fn finish(&mut self) -> Option<()> {
        // Allow a split zlib trailer, but no extra output or second stream.
        // In zlib mode StreamEnd includes successful Adler-32 verification.
        if self.read(&mut [0])? != 0 || !self.ended || !self.input.is_empty() {
            return None;
        }
        while !self.chunks.is_empty() {
            if !chunk(&mut self.chunks, b"IDAT")?.is_empty() {
                return None;
            }
        }
        Some(())
    }
}

fn decode_rows<const N: usize>(chunks: &[u8], width: usize, height: usize) -> Option<Vec<u8>> {
    let mut source = Idats {
        chunks,
        input: &[],
        stream: Inflate::new(true, 15),
        ended: false,
    };
    let stride = 1 + width * N;
    let rows = (MAX_BATCH / (width * N)).min(64);
    let mut current = vec![0; rows * stride];
    let mut next = vec![0; current.len()];
    let mut rgb = vec![0; height * width * 3];
    source.fill(&mut current)?;
    // Overlap sequential inflate with the previous batch's row dependencies.
    // Both jobs use the importer's existing Rayon pool, including single-thread runs.
    for y in (0..height).step_by(rows) {
        let count = (height - y).min(rows);
        let following = (height - y - count).min(rows);
        let (inflated, reconstructed) = rayon::join(
            || {
                if following == 0 {
                    source.finish()
                } else {
                    source.fill(&mut next[..following * stride])
                }
            },
            || reconstruct::<N>(&current[..count * stride], &mut rgb, y, width),
        );
        inflated?;
        reconstructed?;
        std::mem::swap(&mut current, &mut next);
    }
    Some(rgb)
}

fn reconstruct<const N: usize>(batch: &[u8], rgb: &mut [u8], y: usize, width: usize) -> Option<()> {
    static BLACK: [u8; 4096 * 3] = [0; 4096 * 3];
    let row_size = 3 * width;
    let (done, rows) = rgb.split_at_mut(y * row_size);
    let mut above: &[u8] = if y == 0 {
        &BLACK[..row_size]
    } else {
        &done[done.len() - row_size..]
    };
    for (line, row) in batch
        .chunks_exact(1 + width * N)
        .zip(rows.chunks_exact_mut(row_size))
    {
        let bytes = &line[1..];
        // PNG prediction never mixes channels. Opaque materials need no alpha history.
        match line[0] {
            0 if N == 3 => row.copy_from_slice(bytes),
            0 => {
                for (src, dst) in bytes.chunks_exact(N).zip(row.chunks_exact_mut(3)) {
                    dst.copy_from_slice(&src[..3]);
                }
            }
            1 => {
                let mut left = [0u8; 3];
                for (src, dst) in bytes.chunks_exact(N).zip(row.chunks_exact_mut(3)) {
                    for i in 0..3 {
                        left[i] = left[i].wrapping_add(src[i]);
                    }
                    dst.copy_from_slice(&left);
                }
            }
            2 if N == 3 => {
                for ((dst, &src), &up) in row.iter_mut().zip(bytes).zip(above) {
                    *dst = src.wrapping_add(up);
                }
            }
            2 => {
                for ((src, dst), up) in bytes
                    .chunks_exact(N)
                    .zip(row.chunks_exact_mut(3))
                    .zip(above.chunks_exact(3))
                {
                    for i in 0..3 {
                        dst[i] = src[i].wrapping_add(up[i]);
                    }
                }
            }
            3 => predict::<N, false>(bytes, above, row),
            4 => predict::<N, true>(bytes, above, row),
            _ => return None,
        }
        above = row;
    }
    Some(())
}

fn predict<const N: usize, const PAETH: bool>(bytes: &[u8], above: &[u8], row: &mut [u8]) {
    let mut left = [0i16; 3];
    let mut corner = [0i16; 3];
    for ((src, dst), up) in bytes
        .chunks_exact(N)
        .zip(row.chunks_exact_mut(3))
        .zip(above.chunks_exact(3))
    {
        for i in 0..3 {
            let a = left[i];
            let b = i16::from(up[i]);
            let predictor = if PAETH {
                // Equivalent Paeth thresholds (stb_image), including endpoint ties.
                let c = corner[i];
                let t = 3 * c - (a + b);
                let lo = a.min(b);
                let hi = a.max(b);
                let lower = if t >= hi { lo } else { c };
                if t <= lo { hi } else { lower }
            } else {
                (a + b) >> 1
            };
            dst[i] = src[i].wrapping_add(predictor as u8);
            left[i] = i16::from(dst[i]);
            corner[i] = b;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use png::{ColorType, Filter};

    fn image(w: usize, h: usize, n: usize, filter: Filter) -> (Vec<u8>, Vec<u8>) {
        let data: Vec<u8> = (0..w * h * n)
            .map(|k| ((k * 11) ^ (k >> 4) ^ (k / (w * n) * 31)) as u8)
            .collect();
        let mut encoded = Vec::new();
        let mut encoder = png::Encoder::new(&mut encoded, w as u32, h as u32);
        encoder.set_color(if n == 3 {
            ColorType::Rgb
        } else {
            ColorType::Rgba
        });
        encoder.set_filter(filter);
        let mut writer = encoder.write_header().unwrap();
        writer.write_image_data(&data).unwrap();
        writer.finish().unwrap();
        let expected = data
            .chunks_exact(n)
            .flat_map(|p| p[..3].iter().copied())
            .collect();
        (encoded, expected)
    }

    #[test]
    fn exact_rgb_across_filters_channels_and_partial_batches() {
        use Filter::*;
        for n in [3, 4] {
            for filter in [NoFilter, Sub, Up, Avg, Paeth, Adaptive] {
                let (raw, expected) = image(523, 537, n, filter);
                assert!(
                    decode(&raw, 523, 537, n).unwrap() == expected,
                    "{n} {filter:?}"
                );
            }
        }
        let (raw, expected) = image(4096, 515, 4, Paeth);
        let single = rayon::ThreadPoolBuilder::new()
            .num_threads(1)
            .build()
            .unwrap();
        assert!(single.install(|| decode(&raw, 4096, 515, 4)).unwrap() == expected);
    }

    fn append_idat(out: &mut Vec<u8>, bytes: &[u8]) {
        out.extend((bytes.len() as u32).to_be_bytes());
        let start = out.len();
        out.extend(b"IDAT");
        out.extend(bytes);
        out.extend(crc32fast::hash(&out[start..]).to_be_bytes());
    }

    #[test]
    fn split_header_trailer_bad_checksums_and_extra_data() {
        let (raw, expected) = image(512, 512, 3, Filter::Sub);
        let mut encoded = &raw[33..raw.len() - 12];
        let mut stream = Vec::new();
        while !encoded.is_empty() {
            stream.extend_from_slice(chunk(&mut encoded, b"IDAT").unwrap());
        }
        let pack = |data: &[u8]| {
            let mut out = raw[..33].to_vec();
            append_idat(&mut out, &data[..1]);
            append_idat(&mut out, &[]);
            append_idat(&mut out, &data[1..data.len() - 2]);
            append_idat(&mut out, &data[data.len() - 2..]);
            out.extend(&raw[raw.len() - 12..]);
            out
        };
        let mut valid = pack(&stream);
        let read = |b: &[u8]| decode(b, 512, 512, 3);
        assert!(read(&valid).unwrap() == expected);
        for end in [0, 8, 32, 55, valid.len() - 1] {
            assert!(read(&valid[..end]).is_none());
        }
        valid[42] ^= 1; // First IDAT CRC.
        assert!(read(&valid).is_none());
        assert!(read(&pack(&stream[..stream.len() - 1])).is_none());
        stream.push(0);
        assert!(read(&pack(&stream)).is_none());
        stream.pop();
        *stream.last_mut().unwrap() ^= 1;
        assert!(read(&pack(&stream)).is_none());
    }
}
