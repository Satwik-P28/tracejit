//! Bounded negative admission cache.
//!
//! A *negative* entry records "this workload was classified ineligible, and tracing it again
//! cannot produce a reusable record". Consulting it lets the CLI skip discovery and run the
//! command natively. It is advisory in exactly one direction:
//!
//! * it may recommend **native execution**;
//! * it can never authorize **reuse** of cached output, because the bypass path exposes no
//!   cached byte, consults no record and runs no guard;
//! * it is keyed by a cheap *advisory* identity (stat-level executable identity, argv, cwd,
//!   environment digest, contract and engine version), not by the exact content-hash identity.
//!   A collision therefore costs at most a lost acceleration opportunity or an extra trace. It
//!   cannot cause a wrong result.
//!
//! The format is one small append-mostly file so a bypass does not pay for a SQLite open:
//!
//! ```text
//! magic "TJNEG\0\0\1"            8 bytes
//! record*                       64 bytes each: key(32) reason(1) pad(1) engine(2)
//!                                              attempts(4) first_ms(8) last_ms(8)
//!                                              reserved(4) blake3-check(4)
//! ```
//!
//! A record whose check bytes do not match, whose engine version differs, whose key is absent, or
//! whose age exceeds the TTL is ignored, which degrades to "trace it again": the safe direction.

use std::fs::{self, File, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

/// Bumped whenever the *meaning* of a negative decision changes. Buckets written by another
/// engine version are ignored rather than reinterpreted.
pub const NEGATIVE_ENGINE_VERSION: u16 = 7;

/// How long a negative decision stays valid. Workloads change; a stale refusal must expire.
pub const NEGATIVE_TTL_MS: u64 = 7 * 24 * 60 * 60 * 1000;

/// Upper bound on retained entries. The file is rebuilt when it would exceed this.
pub const MAX_ENTRIES: usize = 512;

/// Every `EXPLORE_EVERY`-th bypass re-traces the workload instead, so a workload that becomes
/// eligible (new executable content, new argv shape, a fixed input) is re-examined.
pub const EXPLORE_EVERY: u32 = 16;

/// How many bypasses may pass before the next retrace.
///
/// A fixed 1-in-16 retrace puts one full discovery of an ineligible command (10–25 ms) into every
/// sixteenth invocation, and that single sample dominates p95 and p99 of a long sequence. Once a
/// workload has been bypassed long enough that a change is unlikely, the interval doubles, and it
/// is capped so no workload can go unexamined forever. `TRACEJIT_NEGATIVE_EXPLORE` pins a fixed
/// interval for the ablation that compares the two policies; it is an experiment knob and is
/// dropped from the child's environment like every other supervisor variable.
pub fn explore_interval(attempts: u32) -> u32 {
    if let Some(fixed) = fixed_explore() {
        return fixed;
    }
    let doublings = (attempts.saturating_sub(1) / EXPLORE_EVERY).min(5);
    EXPLORE_EVERY << doublings
}

fn fixed_explore() -> Option<u32> {
    std::env::var("TRACEJIT_NEGATIVE_EXPLORE")
        .ok()
        .and_then(|value| value.parse::<u32>().ok())
        .map(|value| value.clamp(1, 4096))
}

const MAGIC: &[u8; 8] = b"TJNEG\0\0\x01";
const RECORD_BYTES: usize = 64;
const KEY_OFFSET: usize = 0;
const REASON_OFFSET: usize = 32;
const ENGINE_OFFSET: usize = 34;
const ATTEMPTS_OFFSET: usize = 36;
const FIRST_OFFSET: usize = 40;
const LAST_OFFSET: usize = 48;
const CHECK_OFFSET: usize = 60;
const MAX_FILE_BYTES: u64 = (MAX_ENTRIES * RECORD_BYTES + 8) as u64;

/// Why discovery was refused, in a form a user can read and a policy can branch on.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum NegativeReason {
    /// The workload's semantics are outside the supported effect model.
    UnsupportedSemantics = 1,
    /// The workload observes entropy, a clock or another nondeterministic source.
    KnownNondeterminism = 2,
    /// Discovery cost dominates any plausible reuse benefit.
    ExcessiveDiscoveryOverhead = 3,
    /// History says hits are too rare to repay population.
    PoorExpectedReuse = 4,
    /// Verifying the cache entry costs more than executing the command.
    VerificationExceedsExecution = 5,
    /// Not enough observations to decide.
    InsufficientEvidence = 6,
}

impl NegativeReason {
    pub const fn code(self) -> u8 {
        self as u8
    }

    pub const fn from_code(code: u8) -> Option<Self> {
        match code {
            1 => Some(Self::UnsupportedSemantics),
            2 => Some(Self::KnownNondeterminism),
            3 => Some(Self::ExcessiveDiscoveryOverhead),
            4 => Some(Self::PoorExpectedReuse),
            5 => Some(Self::VerificationExceedsExecution),
            6 => Some(Self::InsufficientEvidence),
            _ => None,
        }
    }

    /// Every class may recommend native execution; none may authorize reuse.
    ///
    /// What a class changes is the *kind* of evidence behind the recommendation: a structural
    /// class is a property of the workload, an economic class is a measured prediction. A wrong
    /// recommendation costs an acceleration opportunity or one extra trace, which is why the
    /// entry is advisory and expires, and why every `EXPLORE_EVERY`-th invocation re-traces.
    /// Authorizing reuse is a different code path that never reads this file.
    pub const fn may_bypass(self) -> bool {
        true
    }

    /// Whether the class is a property of the workload rather than a prediction.
    pub const fn is_structural(self) -> bool {
        matches!(self, Self::UnsupportedSemantics | Self::KnownNondeterminism)
    }

    pub const fn describe(self) -> &'static str {
        match self {
            Self::UnsupportedSemantics => {
                "negative admission: the recorded classification is outside the supported effect \
                 model, so a trace cannot produce a reusable record"
            }
            Self::KnownNondeterminism => {
                "negative admission: the recorded classification observes entropy or a clock, so \
                 a trace cannot produce a reusable record"
            }
            Self::ExcessiveDiscoveryOverhead => {
                "negative admission: discovery cost dominates any plausible reuse benefit"
            }
            Self::PoorExpectedReuse => {
                "negative admission: hits are too rare to repay populating a record"
            }
            Self::VerificationExceedsExecution => {
                "negative admission: verifying a record costs more than executing the command"
            }
            Self::InsufficientEvidence => "negative admission: not enough observations to decide",
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct NegativeEntry {
    pub key: [u8; 32],
    pub reason: NegativeReason,
    pub engine: u16,
    /// Number of times this entry has recommended native execution (plus the discovery run).
    pub attempts: u32,
    pub first_ms: u64,
    pub last_ms: u64,
}

impl NegativeEntry {
    pub fn fresh(&self, now_ms: u64) -> bool {
        now_ms.saturating_sub(self.last_ms) <= NEGATIVE_TTL_MS
    }

    /// Whether this entry may skip discovery *this* invocation.
    ///
    /// A stale entry, a foreign-engine entry, or the periodic exploration slot all return false,
    /// which sends the caller back through discovery.
    pub fn may_bypass(&self, now_ms: u64) -> bool {
        self.reason.may_bypass()
            && self.engine == NEGATIVE_ENGINE_VERSION
            && self.fresh(now_ms)
            && self.attempts % explore_interval(self.attempts) != 0
    }
}

/// Handle to the negative-admission file. Cheap to construct: no I/O happens until a lookup.
#[derive(Clone, Debug)]
pub struct NegativeCache {
    path: PathBuf,
}

impl NegativeCache {
    pub fn open(root: impl AsRef<Path>) -> Self {
        Self {
            path: root.as_ref().join("negative-admission.bin"),
        }
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    /// All well-formed records, oldest first. Unreadable or malformed files yield an empty list,
    /// which fails open to tracing (the safe direction).
    fn read_entries(&self) -> Vec<NegativeEntry> {
        let Ok(bytes) = fs::read(&self.path) else {
            return Vec::new();
        };
        // A file past the bound is not scanned: it is advisory, and ignoring it only means
        // tracing again.
        if bytes.len() < MAGIC.len()
            || bytes.len() as u64 > MAX_FILE_BYTES
            || &bytes[..MAGIC.len()] != MAGIC
        {
            return Vec::new();
        }
        let mut entries = Vec::new();
        for chunk in bytes[MAGIC.len()..].chunks_exact(RECORD_BYTES) {
            if let Some(entry) = decode_record(chunk) {
                entries.push(entry);
            }
        }
        entries
    }

    pub fn len(&self) -> usize {
        self.read_entries().len()
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// The newest fresh entry for `key` written by this engine version.
    pub fn lookup(&self, key: &[u8; 32], now_ms: u64) -> Option<NegativeEntry> {
        self.read_entries()
            .into_iter()
            .filter(|entry| {
                &entry.key == key && entry.engine == NEGATIVE_ENGINE_VERSION && entry.fresh(now_ms)
            })
            .max_by_key(|entry| entry.last_ms)
    }

    /// Insert or refresh `key`. Rebuilds the file atomically, dropping expired entries and
    /// keeping the newest `MAX_ENTRIES`.
    pub fn record(
        &self,
        key: [u8; 32],
        reason: NegativeReason,
        now_ms: u64,
    ) -> std::io::Result<()> {
        let _guard = self.lock()?;
        let mut entries: Vec<NegativeEntry> = self
            .read_entries()
            .into_iter()
            .filter(|entry| entry.engine == NEGATIVE_ENGINE_VERSION && entry.fresh(now_ms))
            .filter(|entry| entry.key != key)
            .collect();
        entries.push(NegativeEntry {
            key,
            reason,
            engine: NEGATIVE_ENGINE_VERSION,
            attempts: 1,
            first_ms: now_ms,
            last_ms: now_ms,
        });
        entries.sort_by_key(|entry| entry.last_ms);
        if entries.len() > MAX_ENTRIES {
            let excess = entries.len() - MAX_ENTRIES;
            entries.drain(..excess);
        }
        self.rewrite(&entries)
    }

    /// Charge one bypass to `key`. In-place, and tolerant of a missing entry.
    pub fn note_bypass(&self, key: &[u8; 32], now_ms: u64) -> std::io::Result<()> {
        let _guard = self.lock()?;
        let mut file = OpenOptions::new().read(true).write(true).open(&self.path)?;
        let length = file.metadata()?.len();
        let mut offset = MAGIC.len() as u64;
        while offset + RECORD_BYTES as u64 <= length {
            let mut buffer = [0u8; RECORD_BYTES];
            file.seek(SeekFrom::Start(offset))?;
            file.read_exact(&mut buffer)?;
            if let Some(mut entry) = decode_record(&buffer) {
                if &entry.key == key && entry.engine == NEGATIVE_ENGINE_VERSION {
                    entry.attempts = entry.attempts.saturating_add(1);
                    entry.last_ms = now_ms.max(entry.last_ms);
                    file.seek(SeekFrom::Start(offset))?;
                    file.write_all(&encode_record(&entry))?;
                    file.flush()?;
                    return Ok(());
                }
            }
            offset += RECORD_BYTES as u64;
        }
        Ok(())
    }

    /// Drop one entry (used when a re-traced workload became eligible).
    pub fn forget(&self, key: &[u8; 32]) -> std::io::Result<()> {
        let _guard = self.lock()?;
        let entries: Vec<NegativeEntry> = self
            .read_entries()
            .into_iter()
            .filter(|entry| &entry.key != key)
            .collect();
        self.rewrite(&entries)
    }

    pub fn clear(&self) -> std::io::Result<()> {
        match fs::remove_file(&self.path) {
            Ok(()) => Ok(()),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
            Err(error) => Err(error),
        }
    }

    fn rewrite(&self, entries: &[NegativeEntry]) -> std::io::Result<()> {
        let mut bytes = Vec::with_capacity(8 + entries.len() * RECORD_BYTES);
        bytes.extend_from_slice(MAGIC);
        for entry in entries {
            bytes.extend_from_slice(&encode_record(entry));
        }
        let directory = self.path.parent().unwrap_or_else(|| Path::new("."));
        fs::create_dir_all(directory)?;
        let temporary = self
            .path
            .with_extension(format!("tmp.{}", std::process::id()));
        {
            let mut file = File::create(&temporary)?;
            file.write_all(&bytes)?;
            file.flush()?;
            // The file is advisory. Its directory entry only has to be self-consistent for
            // concurrent readers, not durable across power loss, so an fsync is not charged.
        }
        fs::rename(&temporary, &self.path).inspect_err(|_| {
            let _ = fs::remove_file(&temporary);
        })
    }

    /// Serialize writers across processes. The lock file is separate from the data file so a
    /// rename during `rewrite` never changes the locked inode.
    fn lock(&self) -> std::io::Result<NegativeLock> {
        let directory = self.path.parent().unwrap_or_else(|| Path::new("."));
        fs::create_dir_all(directory)?;
        let lock_path = self.path.with_extension("lock");
        let file = OpenOptions::new()
            .create(true)
            .truncate(false)
            .read(true)
            .write(true)
            .open(lock_path)?;
        #[cfg(unix)]
        {
            use std::os::unix::io::AsRawFd;
            // Blocking exclusive lock: writers are rare (one per traced refusal).
            let result = unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX) };
            if result != 0 {
                return Err(std::io::Error::last_os_error());
            }
        }
        Ok(NegativeLock { file })
    }
}

struct NegativeLock {
    #[allow(dead_code)]
    file: File,
}

impl Drop for NegativeLock {
    fn drop(&mut self) {
        #[cfg(unix)]
        {
            use std::os::unix::io::AsRawFd;
            unsafe {
                libc::flock(self.file.as_raw_fd(), libc::LOCK_UN);
            }
        }
    }
}

fn encode_record(entry: &NegativeEntry) -> [u8; RECORD_BYTES] {
    let mut buffer = [0u8; RECORD_BYTES];
    buffer[KEY_OFFSET..KEY_OFFSET + 32].copy_from_slice(&entry.key);
    buffer[REASON_OFFSET] = entry.reason.code();
    buffer[ENGINE_OFFSET..ENGINE_OFFSET + 2].copy_from_slice(&entry.engine.to_le_bytes());
    buffer[ATTEMPTS_OFFSET..ATTEMPTS_OFFSET + 4].copy_from_slice(&entry.attempts.to_le_bytes());
    buffer[FIRST_OFFSET..FIRST_OFFSET + 8].copy_from_slice(&entry.first_ms.to_le_bytes());
    buffer[LAST_OFFSET..LAST_OFFSET + 8].copy_from_slice(&entry.last_ms.to_le_bytes());
    let check = blake3::hash(&buffer[..CHECK_OFFSET]);
    buffer[CHECK_OFFSET..CHECK_OFFSET + 4].copy_from_slice(&check.as_bytes()[..4]);
    buffer
}

fn decode_record(chunk: &[u8]) -> Option<NegativeEntry> {
    if chunk.len() != RECORD_BYTES {
        return None;
    }
    let check = blake3::hash(&chunk[..CHECK_OFFSET]);
    if check.as_bytes()[..4] != chunk[CHECK_OFFSET..CHECK_OFFSET + 4] {
        return None;
    }
    let mut key = [0u8; 32];
    key.copy_from_slice(&chunk[KEY_OFFSET..KEY_OFFSET + 32]);
    Some(NegativeEntry {
        key,
        reason: NegativeReason::from_code(chunk[REASON_OFFSET])?,
        engine: u16::from_le_bytes([chunk[ENGINE_OFFSET], chunk[ENGINE_OFFSET + 1]]),
        attempts: u32::from_le_bytes([
            chunk[ATTEMPTS_OFFSET],
            chunk[ATTEMPTS_OFFSET + 1],
            chunk[ATTEMPTS_OFFSET + 2],
            chunk[ATTEMPTS_OFFSET + 3],
        ]),
        first_ms: u64::from_le_bytes(chunk[FIRST_OFFSET..FIRST_OFFSET + 8].try_into().ok()?),
        last_ms: u64::from_le_bytes(chunk[LAST_OFFSET..LAST_OFFSET + 8].try_into().ok()?),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let path =
            std::env::temp_dir().join(format!("tracejit-negative-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&path);
        fs::create_dir_all(&path).unwrap();
        path
    }

    #[test]
    fn a_recorded_refusal_is_found_and_survives_reopen() {
        let root = scratch("roundtrip");
        let cache = NegativeCache::open(&root);
        let key = [7u8; 32];
        cache
            .record(key, NegativeReason::KnownNondeterminism, 1_000)
            .unwrap();
        let entry = cache.lookup(&key, 1_001).expect("entry");
        assert_eq!(entry.reason, NegativeReason::KnownNondeterminism);
        assert!(entry.may_bypass(1_001));
        let reopened = NegativeCache::open(&root);
        assert_eq!(reopened.lookup(&key, 1_002).unwrap().attempts, 1);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn attempts_are_charged_in_place_and_trigger_exploration() {
        let root = scratch("attempts");
        let cache = NegativeCache::open(&root);
        let key = [9u8; 32];
        cache
            .record(key, NegativeReason::UnsupportedSemantics, 5)
            .unwrap();
        for attempt in 2..=EXPLORE_EVERY {
            cache.note_bypass(&key, 5).unwrap();
            let entry = cache.lookup(&key, 5).unwrap();
            assert_eq!(entry.attempts, attempt);
            // The exploration slot is exactly the one that must re-trace.
            assert_eq!(
                entry.may_bypass(5),
                attempt % EXPLORE_EVERY != 0,
                "attempt {attempt}"
            );
        }
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn an_economic_reason_recommends_native_without_being_structural() {
        let root = scratch("economic");
        let cache = NegativeCache::open(&root);
        let key = [3u8; 32];
        cache
            .record(key, NegativeReason::PoorExpectedReuse, 10)
            .unwrap();
        let entry = cache.lookup(&key, 11).unwrap();
        assert!(entry.may_bypass(11));
        assert!(!entry.reason.is_structural());
        assert!(NegativeReason::KnownNondeterminism.is_structural());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn an_expired_entry_is_not_a_bypass() {
        let root = scratch("expired");
        let cache = NegativeCache::open(&root);
        let key = [4u8; 32];
        cache
            .record(key, NegativeReason::KnownNondeterminism, 0)
            .unwrap();
        assert!(cache.lookup(&key, NEGATIVE_TTL_MS + 1).is_none());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_foreign_engine_version_is_ignored() {
        let root = scratch("engine");
        let cache = NegativeCache::open(&root);
        let key = [5u8; 32];
        cache
            .record(key, NegativeReason::KnownNondeterminism, 1)
            .unwrap();
        // Corrupt the engine field while keeping a valid check: rebuild the record honestly.
        let mut entry = cache.lookup(&key, 2).unwrap();
        entry.engine = NEGATIVE_ENGINE_VERSION.wrapping_add(1);
        cache.rewrite(&[entry]).unwrap();
        assert!(cache.lookup(&key, 2).is_none());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_torn_record_is_ignored_not_trusted() {
        let root = scratch("torn");
        let cache = NegativeCache::open(&root);
        let key = [6u8; 32];
        cache
            .record(key, NegativeReason::KnownNondeterminism, 1)
            .unwrap();
        let mut bytes = fs::read(cache.path()).unwrap();
        let last = bytes.len() - 1;
        bytes[last] ^= 0xff;
        fs::write(cache.path(), &bytes).unwrap();
        assert!(cache.lookup(&key, 2).is_none());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn retention_is_bounded_and_keeps_the_newest() {
        let root = scratch("bounded");
        let cache = NegativeCache::open(&root);
        for index in 0..(MAX_ENTRIES + 32) {
            let mut key = [0u8; 32];
            key[..8].copy_from_slice(&(index as u64).to_le_bytes());
            cache
                .record(key, NegativeReason::KnownNondeterminism, index as u64)
                .unwrap();
        }
        assert_eq!(cache.len(), MAX_ENTRIES);
        let newest = {
            let mut key = [0u8; 32];
            key[..8].copy_from_slice(&((MAX_ENTRIES + 31) as u64).to_le_bytes());
            key
        };
        assert!(cache.lookup(&newest, MAX_ENTRIES as u64 + 31).is_some());
        assert!(fs::metadata(cache.path()).unwrap().len() <= MAX_FILE_BYTES);
        let _ = fs::remove_dir_all(&root);
    }
}
