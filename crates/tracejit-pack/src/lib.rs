//! Packed content-addressed store — research prototype.
//!
//! Logical identity is the BLAKE3 digest of the exact decoded content. The physical
//! representation is raw, delta-encoded against another object, or (in the benchmark driver)
//! an externally compressed blob. The point of the prototype is to answer one question with
//! measurements rather than argument: what does an append-only pack with bounded delta chains
//! buy over one file per object, and what does it cost to reconstruct.
//!
//! Safety properties the index is checked for on open and on read:
//!
//! * every entry lies inside the pack (`offset + encoded_len <= pack length`);
//! * `decoded_len` is bounded, so a corrupt index cannot request an unbounded allocation;
//! * a delta names a base that exists and its depth is bounded, so a corrupt index cannot
//!   cause unbounded recursion;
//! * a reconstruction is verified against the digest it is claimed to have, so a corrupted
//!   payload is an error rather than silently wrong content;
//! * cycles are detected even though the writer cannot create them.
//!
//! This is deliberately not wired into `tracejit-cache`. Nothing here changes what the product
//! stores or how it validates a generation.

use std::collections::{BTreeMap, HashSet};
use std::fmt;
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

/// Maximum delta chain length a reconstruction may walk.
pub const MAX_DEPTH: u16 = 16;
/// Maximum decoded object size the index may claim.
pub const MAX_DECODED: u64 = 64 << 20;
/// Minimum match length a delta copy accepts.
pub const MIN_MATCH: usize = 16;

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Debug)]
pub struct ObjectId(pub [u8; 32]);

impl ObjectId {
    pub fn of(bytes: &[u8]) -> Self {
        Self(*blake3::hash(bytes).as_bytes())
    }

    pub fn parse(text: &str) -> Option<Self> {
        if text.len() != 64 {
            return None;
        }
        let mut out = [0u8; 32];
        for (index, byte) in out.iter_mut().enumerate() {
            *byte = u8::from_str_radix(text.get(index * 2..index * 2 + 2)?, 16).ok()?;
        }
        Some(Self(out))
    }

    pub fn hex(&self) -> String {
        let mut text = String::with_capacity(64);
        for byte in self.0 {
            text.push_str(&format!("{byte:02x}"));
        }
        text
    }
}

impl fmt::Display for ObjectId {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(&self.hex())
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Encoding {
    Raw,
    Delta,
}

#[derive(Clone, Debug)]
pub struct Entry {
    pub pack: u32,
    pub offset: u64,
    pub encoded_len: u64,
    pub decoded_len: u64,
    pub encoding: Encoding,
    pub base: Option<ObjectId>,
    pub depth: u16,
}

#[derive(Debug)]
pub enum PackError {
    Io(String),
    Corrupt(String),
    TooDeep(u16),
    Cycle(ObjectId),
    Bounds(String),
    Digest {
        expected: ObjectId,
        actual: ObjectId,
    },
}

impl fmt::Display for PackError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Io(text) => write!(formatter, "io: {text}"),
            Self::Corrupt(text) => write!(formatter, "corrupt: {text}"),
            Self::TooDeep(depth) => write!(formatter, "delta deeper than {depth}"),
            Self::Cycle(id) => write!(formatter, "delta cycle through {id}"),
            Self::Bounds(text) => write!(formatter, "index out of bounds: {text}"),
            Self::Digest { expected, actual } => {
                write!(
                    formatter,
                    "reconstructed {actual} where {expected} was promised"
                )
            }
        }
    }
}

fn io(text: impl ToString) -> PackError {
    PackError::Io(text.to_string())
}

/// Append-only pack plus a text index. One pack file keeps the prototype honest about
/// append cost and read amplification; packing many objects into a few large files is what
/// removes the per-object filesystem overhead.
#[derive(Debug)]
pub struct PackStore {
    root: PathBuf,
    reader: File,
    writer: File,
    index_file: File,
    pack_len: u64,
    index: BTreeMap<ObjectId, Entry>,
}

impl PackStore {
    pub fn open(root: impl AsRef<Path>) -> Result<Self, PackError> {
        let root = root.as_ref().to_path_buf();
        fs::create_dir_all(&root).map_err(io)?;
        let pack_path = root.join("pack-0.bin");
        let reader = OpenOptions::new()
            .create(true)
            .truncate(false)
            .read(true)
            .write(true)
            .open(&pack_path)
            .map_err(io)?;
        let writer = OpenOptions::new()
            .append(true)
            .open(&pack_path)
            .map_err(io)?;
        let pack_len = reader.metadata().map_err(io)?.len();
        let index_file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(root.join("index.txt"))
            .map_err(io)?;
        let mut store = Self {
            root,
            reader,
            writer,
            index_file,
            pack_len,
            index: BTreeMap::new(),
        };
        store.load_index()?;
        Ok(store)
    }

    fn load_index(&mut self) -> Result<(), PackError> {
        let text = fs::read_to_string(self.root.join("index.txt")).map_err(io)?;
        for (line_number, line) in text.lines().enumerate() {
            if line.trim().is_empty() {
                continue;
            }
            let entry = parse_index_line(line)
                .ok_or_else(|| PackError::Corrupt(format!("index line {}", line_number + 1)))?;
            self.register(entry.0, entry.1)?;
        }
        Ok(())
    }

    fn register(&mut self, id: ObjectId, entry: Entry) -> Result<(), PackError> {
        if entry.offset.saturating_add(entry.encoded_len) > self.pack_len {
            return Err(PackError::Bounds(format!(
                "{id} spans {}..{} of a {} byte pack",
                entry.offset,
                entry.offset.saturating_add(entry.encoded_len),
                self.pack_len
            )));
        }
        if entry.decoded_len > MAX_DECODED {
            return Err(PackError::Bounds(format!(
                "{id} claims {} decoded bytes",
                entry.decoded_len
            )));
        }
        if entry.depth > MAX_DEPTH {
            return Err(PackError::TooDeep(entry.depth));
        }
        match (entry.encoding, entry.base) {
            (Encoding::Delta, Some(base)) => {
                let base_entry = self
                    .index
                    .get(&base)
                    .ok_or_else(|| PackError::Corrupt(format!("{id} names missing base {base}")))?;
                if base_entry.depth + 1 != entry.depth {
                    return Err(PackError::Corrupt(format!(
                        "{id} records depth {} over a base of depth {}",
                        entry.depth, base_entry.depth
                    )));
                }
            }
            (Encoding::Delta, None) => {
                return Err(PackError::Corrupt(format!("{id} is a delta with no base")))
            }
            (Encoding::Raw, Some(_)) => {
                return Err(PackError::Corrupt(format!("{id} is raw but names a base")))
            }
            (Encoding::Raw, None) => {}
        }
        self.index.insert(id, entry);
        Ok(())
    }

    pub fn len(&self) -> usize {
        self.index.len()
    }

    pub fn is_empty(&self) -> bool {
        self.index.is_empty()
    }

    pub fn physical_bytes(&self) -> u64 {
        self.pack_len
            + fs::metadata(self.root.join("index.txt"))
                .map(|meta| meta.len())
                .unwrap_or(0)
    }

    pub fn contains(&self, id: &ObjectId) -> bool {
        self.index.contains_key(id)
    }

    pub fn max_depth(&self) -> u16 {
        self.index
            .values()
            .map(|entry| entry.depth)
            .max()
            .unwrap_or(0)
    }

    pub fn delta_count(&self) -> usize {
        self.index
            .values()
            .filter(|entry| entry.encoding == Encoding::Delta)
            .count()
    }

    /// Insert `content`, optionally as a delta against `base`. Chooses the smaller of the raw
    /// and delta encodings; a delta that is not strictly smaller is not worth its base cost.
    pub fn put(
        &mut self,
        content: &[u8],
        base: Option<ObjectId>,
    ) -> Result<(ObjectId, Encoding), PackError> {
        let id = ObjectId::of(content);
        if self.index.contains_key(&id) {
            let existing = self.index[&id].encoding;
            return Ok((id, existing));
        }
        let mut payload = content.to_vec();
        let mut encoding = Encoding::Raw;
        let mut base_id = None;
        let mut depth = 0;
        if let Some(candidate) = base {
            if let Some(entry) = self.index.get(&candidate).cloned() {
                if entry.depth < MAX_DEPTH {
                    let base_bytes = self.get(&candidate)?;
                    let delta = encode_delta(&base_bytes, content);
                    if delta.len() + 8 < payload.len() && delta.len() + 8 < MAX_DECODED as usize {
                        payload = delta;
                        encoding = Encoding::Delta;
                        base_id = Some(candidate);
                        depth = entry.depth + 1;
                    }
                }
            }
        }
        let offset = self.pack_len;
        self.writer.write_all(&payload).map_err(io)?;
        self.pack_len += payload.len() as u64;
        let entry = Entry {
            pack: 0,
            offset,
            encoded_len: payload.len() as u64,
            decoded_len: content.len() as u64,
            encoding,
            base: base_id,
            depth,
        };
        self.index_file
            .write_all(format_index_line(&id, &entry).as_bytes())
            .map_err(io)?;
        self.register(id, entry)?;
        Ok((id, encoding))
    }

    pub fn flush(&mut self) -> Result<(), PackError> {
        self.writer.flush().map_err(io)?;
        self.index_file.flush().map_err(io)?;
        Ok(())
    }

    pub fn get(&mut self, id: &ObjectId) -> Result<Vec<u8>, PackError> {
        let mut visited = HashSet::new();
        self.get_inner(id, &mut visited)
    }

    fn get_inner(
        &mut self,
        id: &ObjectId,
        visited: &mut HashSet<ObjectId>,
    ) -> Result<Vec<u8>, PackError> {
        if !visited.insert(*id) {
            return Err(PackError::Cycle(*id));
        }
        let entry = self
            .index
            .get(id)
            .cloned()
            .ok_or_else(|| PackError::Corrupt(format!("no entry for {id}")))?;
        if entry.depth > MAX_DEPTH {
            return Err(PackError::TooDeep(entry.depth));
        }
        let mut payload = vec![0u8; entry.encoded_len as usize];
        self.reader
            .seek(SeekFrom::Start(entry.offset))
            .map_err(io)?;
        self.reader.read_exact(&mut payload).map_err(io)?;
        let decoded = match (entry.encoding, entry.base) {
            (Encoding::Raw, _) => payload,
            (Encoding::Delta, Some(base)) => {
                let base_bytes = self.get_inner(&base, visited)?;
                decode_delta(&base_bytes, &payload)?
            }
            (Encoding::Delta, None) => {
                return Err(PackError::Corrupt(format!("{id} is a delta with no base")))
            }
        };
        if decoded.len() as u64 > MAX_DECODED {
            return Err(PackError::Bounds(format!("{id} decoded too large")));
        }
        let actual = ObjectId::of(&decoded);
        if actual != *id {
            return Err(PackError::Digest {
                expected: *id,
                actual,
            });
        }
        Ok(decoded)
    }
}

fn format_index_line(id: &ObjectId, entry: &Entry) -> String {
    let (kind, base) = match (entry.encoding, entry.base) {
        (Encoding::Raw, _) => ('r', "-".to_string()),
        (Encoding::Delta, Some(base)) => ('d', base.hex()),
        (Encoding::Delta, None) => ('d', "-".to_string()),
    };
    format!(
        "{} {} {} {} {} {} {} {}\n",
        id.hex(),
        entry.pack,
        entry.offset,
        entry.encoded_len,
        entry.decoded_len,
        kind,
        base,
        entry.depth
    )
}

fn parse_index_line(line: &str) -> Option<(ObjectId, Entry)> {
    let fields: Vec<&str> = line.split_whitespace().collect();
    if fields.len() != 8 {
        return None;
    }
    let id = ObjectId::parse(fields[0])?;
    let base = if fields[6] == "-" {
        None
    } else {
        Some(ObjectId::parse(fields[6])?)
    };
    let encoding = match fields[5] {
        "r" => Encoding::Raw,
        "d" => Encoding::Delta,
        _ => return None,
    };
    Some((
        id,
        Entry {
            pack: fields[1].parse().ok()?,
            offset: fields[2].parse().ok()?,
            encoded_len: fields[3].parse().ok()?,
            decoded_len: fields[4].parse().ok()?,
            encoding,
            base,
            depth: fields[7].parse().ok()?,
        },
    ))
}

fn put_varint(out: &mut Vec<u8>, mut value: u64) {
    while value >= 0x80 {
        out.push((value as u8) | 0x80);
        value >>= 7;
    }
    out.push(value as u8);
}

fn read_varint(input: &[u8], cursor: &mut usize) -> Result<u64, PackError> {
    let mut value = 0u64;
    let mut shift = 0;
    loop {
        let byte = *input
            .get(*cursor)
            .ok_or_else(|| PackError::Corrupt("truncated varint".into()))?;
        *cursor += 1;
        value |= u64::from(byte & 0x7f) << shift;
        if byte & 0x80 == 0 {
            return Ok(value);
        }
        shift += 7;
        if shift > 63 {
            return Err(PackError::Corrupt("varint overflow".into()));
        }
    }
}

const OP_COPY: u8 = 1;
const OP_INSERT: u8 = 2;

/// Copy/insert delta. Matches are found through an 8-byte block index of the base, extended
/// forward and backward; nothing here is meant to beat a real VCDIFF encoder, only to be a
/// faithful, verifiable stand-in.
pub fn encode_delta(base: &[u8], target: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(target.len() / 4 + 16);
    if base.len() < MIN_MATCH || target.len() < MIN_MATCH {
        out.push(OP_INSERT);
        put_varint(&mut out, target.len() as u64);
        out.extend_from_slice(target);
        return out;
    }
    let mut blocks: BTreeMap<u64, usize> = BTreeMap::new();
    let mut cursor = 0;
    // Index only positions from which a full MIN_MATCH window exists: an 8-byte window is
    // enough to look a candidate up, but the very first thing done with a candidate is a
    // MIN_MATCH comparison, and comparing past the end of the base panicked on a real corpus
    // before this bound was corrected.
    while cursor + MIN_MATCH <= base.len() {
        let key = u64::from_le_bytes(base[cursor..cursor + 8].try_into().expect("8 bytes"));
        blocks.entry(key).or_insert(cursor);
        cursor += 1;
    }
    let mut literal_start = 0;
    let mut position = 0;
    while position + MIN_MATCH <= target.len() {
        let key = u64::from_le_bytes(target[position..position + 8].try_into().expect("8 bytes"));
        let Some(&candidate) = blocks.get(&key) else {
            position += 1;
            continue;
        };
        if base[candidate..candidate + MIN_MATCH] != target[position..position + MIN_MATCH] {
            position += 1;
            continue;
        }
        let mut length = MIN_MATCH;
        while candidate + length < base.len()
            && position + length < target.len()
            && base[candidate + length] == target[position + length]
        {
            length += 1;
        }
        if literal_start < position {
            out.push(OP_INSERT);
            put_varint(&mut out, (position - literal_start) as u64);
            out.extend_from_slice(&target[literal_start..position]);
        }
        out.push(OP_COPY);
        put_varint(&mut out, candidate as u64);
        put_varint(&mut out, length as u64);
        position += length;
        literal_start = position;
    }
    if literal_start < target.len() {
        out.push(OP_INSERT);
        put_varint(&mut out, (target.len() - literal_start) as u64);
        out.extend_from_slice(&target[literal_start..]);
    }
    out
}

pub fn decode_delta(base: &[u8], delta: &[u8]) -> Result<Vec<u8>, PackError> {
    let mut out = Vec::new();
    let mut cursor = 0;
    while cursor < delta.len() {
        let op = delta[cursor];
        cursor += 1;
        match op {
            OP_COPY => {
                let offset = read_varint(delta, &mut cursor)? as usize;
                let length = read_varint(delta, &mut cursor)? as usize;
                let end = offset
                    .checked_add(length)
                    .ok_or_else(|| PackError::Corrupt("copy range overflow".into()))?;
                if end > base.len() {
                    return Err(PackError::Corrupt(format!(
                        "copy {offset}..{end} outside a {} byte base",
                        base.len()
                    )));
                }
                out.extend_from_slice(&base[offset..end]);
            }
            OP_INSERT => {
                let length = read_varint(delta, &mut cursor)? as usize;
                let end = cursor
                    .checked_add(length)
                    .ok_or_else(|| PackError::Corrupt("insert range overflow".into()))?;
                if end > delta.len() {
                    return Err(PackError::Corrupt("insert past end of delta".into()));
                }
                out.extend_from_slice(&delta[cursor..end]);
                cursor = end;
            }
            other => return Err(PackError::Corrupt(format!("unknown op {other}"))),
        }
        if out.len() as u64 > MAX_DECODED {
            return Err(PackError::Bounds("delta expands beyond the limit".into()));
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let path =
            std::env::temp_dir().join(format!("tracejit-pack-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&path);
        path
    }

    #[test]
    fn raw_roundtrip_verifies_identity() {
        let root = scratch("raw");
        let mut store = PackStore::open(&root).unwrap();
        let (id, encoding) = store.put(b"hello packed world", None).unwrap();
        assert_eq!(encoding, Encoding::Raw);
        assert_eq!(store.get(&id).unwrap(), b"hello packed world");
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_similar_version_becomes_a_delta_and_decodes_exactly() {
        let root = scratch("delta");
        let mut store = PackStore::open(&root).unwrap();
        let base = vec![b'a'; 4096];
        let (base_id, _) = store.put(&base, None).unwrap();
        let mut edited = base.clone();
        edited[2000..2010].copy_from_slice(b"0123456789");
        let (id, encoding) = store.put(&edited, Some(base_id)).unwrap();
        assert_eq!(encoding, Encoding::Delta);
        assert_eq!(store.get(&id).unwrap(), edited);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn an_unrelated_version_is_stored_raw() {
        let root = scratch("unrelated");
        let mut store = PackStore::open(&root).unwrap();
        let (base_id, _) = store.put(b"x".repeat(4096).as_slice(), None).unwrap();
        let other: Vec<u8> = (0..4096u32).map(|value| (value % 251) as u8).collect();
        let (_, encoding) = store.put(&other, Some(base_id)).unwrap();
        assert_eq!(encoding, Encoding::Raw);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_corrupted_payload_is_a_digest_error_not_content() {
        let root = scratch("corrupt");
        let mut store = PackStore::open(&root).unwrap();
        let (id, _) = store.put(b"exact bytes", None).unwrap();
        store.flush().unwrap();
        drop(store);
        let pack = root.join("pack-0.bin");
        let mut bytes = fs::read(&pack).unwrap();
        bytes[0] ^= 0xff;
        fs::write(&pack, bytes).unwrap();
        let mut reopened = PackStore::open(&root).unwrap();
        match reopened.get(&id) {
            Err(PackError::Digest { .. }) => {}
            other => panic!("expected a digest error, got {other:?}"),
        }
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn an_index_spanning_past_the_pack_is_refused() {
        let root = scratch("bounds");
        let mut store = PackStore::open(&root).unwrap();
        store.put(b"content", None).unwrap();
        store.flush().unwrap();
        drop(store);
        let index = root.join("index.txt");
        let text = fs::read_to_string(&index).unwrap();
        let mut fields: Vec<String> = text.split_whitespace().map(str::to_string).collect();
        fields[2] = "999999".to_string();
        fs::write(&index, fields.join(" ") + "\n").unwrap();
        match PackStore::open(&root) {
            Err(PackError::Bounds(_)) => {}
            other => panic!("expected a bounds refusal, got {other:?}"),
        }
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_delta_cycle_is_detected() {
        let root = scratch("cycle");
        let mut store = PackStore::open(&root).unwrap();
        let (a, _) = store.put(b"aaaaaaaaaaaaaaaaaaaaaaaa", None).unwrap();
        let mut b_bytes = b"aaaaaaaaaaaaaaaaaaaaaaaa".to_vec();
        b_bytes.push(b'b');
        let (b, _) = store.put(&b_bytes, Some(a)).unwrap();
        store.flush().unwrap();
        drop(store);
        // Rewrite B's base to point at B itself: the writer cannot create this, a corrupt
        // index can.
        let index = root.join("index.txt");
        let text = fs::read_to_string(&index).unwrap();
        let rewritten: String = text
            .lines()
            .map(|line| {
                let mut fields: Vec<String> = line.split_whitespace().map(str::to_string).collect();
                if fields[0] == b.hex() {
                    fields[6] = b.hex();
                }
                fields.join(" ") + "\n"
            })
            .collect();
        fs::write(&index, rewritten).unwrap();
        // A self-referential delta is caught when the index is loaded (the base is not yet
        // registered) or on the walk; either is a refusal, and neither may reconstruct.
        match PackStore::open(&root) {
            Err(_) => {}
            Ok(mut reopened) => match reopened.get(&b) {
                Err(PackError::Cycle(_)) | Err(PackError::Corrupt(_)) => {}
                other => panic!("expected a cycle refusal, got {other:?}"),
            },
        }
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn decoded_lengths_are_bounded() {
        let root = scratch("bounded");
        let mut store = PackStore::open(&root).unwrap();
        let (id, _) = store.put(b"small", None).unwrap();
        store.flush().unwrap();
        drop(store);
        let index = root.join("index.txt");
        let text = fs::read_to_string(&index).unwrap();
        let mut fields: Vec<String> = text.split_whitespace().map(str::to_string).collect();
        fields[4] = (MAX_DECODED + 1).to_string();
        fs::write(&index, fields.join(" ") + "\n").unwrap();
        match PackStore::open(&root) {
            Err(PackError::Bounds(_)) => {}
            other => panic!("expected a bounds refusal, got {other:?}"),
        }
        let _ = fs::remove_dir_all(&root);
        let _ = id;
    }

    #[test]
    fn a_match_near_the_end_of_the_base_is_not_read_past_it() {
        // Regression: the encoder indexed 8-byte windows but compared MIN_MATCH bytes at each
        // candidate, so a base whose tail matched the target's head was read out of bounds.
        let base = b"0123456789abcdefghij".to_vec();
        let target = b"cdefghij-tail".to_vec();
        let delta = encode_delta(&base, &target);
        assert_eq!(decode_delta(&base, &delta).unwrap(), target);
        let mut store_bytes = base.clone();
        store_bytes.extend_from_slice(b"-more");
        let delta = encode_delta(&base, &store_bytes);
        assert_eq!(decode_delta(&base, &delta).unwrap(), store_bytes);
    }

    #[test]
    fn delta_encoding_roundtrips_over_many_shapes() {
        let cases: Vec<(Vec<u8>, Vec<u8>)> = vec![
            (b"".to_vec(), b"".to_vec()),
            (b"".to_vec(), b"abc".to_vec()),
            (b"abcdefghijklmnopqrstuvwxyz".to_vec(), b"".to_vec()),
            (vec![7u8; 1000], vec![7u8; 2000]),
            (
                (0..5000u32).map(|v| v as u8).collect(),
                (0..5000u32).map(|v| (v as u8).wrapping_add(1)).collect(),
            ),
        ];
        for (base, target) in cases {
            let delta = encode_delta(&base, &target);
            assert_eq!(decode_delta(&base, &delta).unwrap(), target);
        }
    }
}
