use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use std::cell::Cell;
use std::collections::{BTreeSet, HashSet};
use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicU64;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tempfile::NamedTempFile;
use tracejit_effects::{DeterminismClass, EffectRecord, ExecutionIdentity, Hash, Trace};
use tracejit_guards::{hash_reader, Guard, GuardFailure};

#[derive(Debug, thiserror::Error)]
pub enum CacheError {
    #[error("cache I/O failed at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: io::Error,
    },
    #[error("cache database failed: {0}")]
    Database(#[from] rusqlite::Error),
    #[error("cache metadata is corrupt: {0}")]
    Serialization(#[from] serde_json::Error),
    #[error("CAS object {hash} is corrupt")]
    CorruptObject { hash: Hash },
    #[error("output path has no parent: {0}")]
    InvalidOutputPath(PathBuf),
    #[error("cached output precondition failed at {path}: {reason}")]
    OutputPrecondition { path: PathBuf, reason: String },
    #[error("refusing to use unsafe cache root {path}: {reason}")]
    UnsafeRoot { path: PathBuf, reason: String },
    #[error("output restoration failed after mutating the workspace: {reason}")]
    RestorationRollback { reason: String },
    /// A fault-injection hook (`TRACEJIT_TEST_ADMISSION_FAIL`) refused an admission-table write.
    /// The caller records it; a completed execution must never depend on it.
    #[error("injected admission write failure")]
    InjectedAdmissionFailure,
    /// A fault-injection hook (`TRACEJIT_TEST_RECORD_FAIL`) refused an execution-record write.
    /// The caller records it; a completed execution must never depend on it.
    #[error("injected record write failure")]
    InjectedRecordWriteFailure,
    /// A fault-injection hook (`TRACEJIT_TEST_PENDING_FAIL`) refused the durable pending-evaluation
    /// write that authorises an adaptive hit. The caller runs the command natively instead.
    #[error("injected pending-evaluation write failure")]
    InjectedPendingFailure,
}

/// Why a record must not be reused, from the durable admission state.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum AdmissionBlock {
    /// Measured evidence wrote the abandonment stamp: the record is never served again.
    Abandoned,
    /// A pending evaluation was written before a hit and never cleared: the decision that
    /// authorises reuse is not durable, so the record is never served again.
    PendingEvaluation,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum OutputKind {
    File,
    Deleted,
}

/// Version of the on-disk output-artifact schema. Records written before metadata replay
/// (version 0, synthesized by `serde(default)`) are not interpretable as if the absent fields
/// meant "no metadata was observed": a hit would restore current timestamps and the temporary
/// file's mode instead of the recorded native effects. They fail closed and are retraced.
pub const OUTPUT_ARTIFACT_VERSION: u32 = 3;

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct OutputArtifact {
    pub path: PathBuf,
    pub kind: OutputKind,
    pub content: Option<Hash>,
    /// Permission bits only, `st_mode & 0o7777`. Version 2 stored the whole `st_mode`, which
    /// made a normalized comparison impossible; version 3 stores the mask and the type apart.
    pub unix_mode: Option<u32>,
    /// The file type, `st_mode & S_IFMT`. Required for a version-3 `File` artifact.
    #[serde(default)]
    pub unix_file_type: Option<u32>,
    /// The occurrence that produced the final inode state (version 3).
    #[serde(default)]
    pub permission: Option<tracejit_effects::PermissionArtifact>,
    /// Ownership and timestamps a metadata-preserving tool set on its output, replayed so a hit
    /// has the same filesystem effects as a native run. `#[serde(default)]` keeps records written
    /// before metadata replay readable.
    #[serde(default)]
    pub unix_uid: Option<u32>,
    #[serde(default)]
    pub unix_gid: Option<u32>,
    #[serde(default)]
    pub unix_accessed_ns: Option<i128>,
    #[serde(default)]
    pub unix_modified_ns: Option<i128>,
    /// Schema version; 0 is a legacy record and is refused by `stage_output`.
    #[serde(default)]
    pub artifact_version: u32,
    pub allows_create: bool,
}

/// The restore-tier opt-in. `RestorePolicy::default()` is the unmodified restore.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub struct RestorePolicy<'a> {
    /// Skip the write for a destination that already holds the recorded post-state. Off by
    /// default, so the default path does not change.
    pub elide_identical: bool,
    /// Paths whose metadata this record observed through a guard. A `FileFingerprint` compares the
    /// inode number and `ctime`, and no hit of any kind can reproduce either, so an output this
    /// record guards the metadata of is never skipped.
    pub observed_metadata_paths: &'a [PathBuf],
}

/// What one restore did, per output.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub struct RestoreOutcome {
    /// Outputs left in place because they already held the recorded post-state.
    pub elided: u64,
    /// Outputs whose destination was opened, read in full and hashed for the comparison, whether
    /// or not the digest matched. A destination the comparison refused before the read (a probe
    /// failure, a missing CAS object, a field that differs) is not counted.
    pub compared: u64,
    /// Outputs written by a full restore.
    pub materialized: u64,
}

/// The per-file answer to "does this destination already hold the recorded post-state?".
/// `NotApplicable` is the fail-closed answer: materialize as before.
#[derive(Debug)]
enum PostStateComparison {
    /// The destination matched, on **one** open file description. That descriptor is the one the
    /// digest was read from, so the timestamps the elision sets and re-checks belong to the bytes
    /// that were compared and not to a second lookup of the same name. `previous` is the
    /// destination's `(atime, mtime)` from before the comparison read, which can only be captured
    /// here.
    Identical {
        descriptor: File,
        previous: (i128, i128),
        recorded_size: u64,
    },
    Differs,
    NotApplicable,
}

/// A destination that held the recorded post-state, with the descriptor the comparison read and
/// the timestamps it had before that read.
struct ElisionCandidate<'a> {
    output: &'a OutputArtifact,
    descriptor: File,
    previous: (i128, i128),
    recorded_size: u64,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum CacheDecision {
    Executed,
    Reused,
    Deoptimized,
    Ineligible,
    /// The admission policy ran the command without tracing or reusing a record, because the
    /// measured cost of doing so would exceed the command's own runtime.
    Skipped,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct DecisionRecord {
    pub decision: CacheDecision,
    pub reason: String,
    pub guard_failure: Option<GuardFailure>,
    pub decided_unix_ms: u128,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct StoredExecution {
    pub id: String,
    pub lookup_key: Hash,
    pub command: Vec<std::ffi::OsString>,
    pub executable: PathBuf,
    pub identity: ExecutionIdentity,
    pub classification: DeterminismClass,
    pub classification_reasons: Vec<String>,
    pub effects: Vec<EffectRecord>,
    /// The occurrence-keyed permission obligation manifest (P0-F1, schema 2). A legacy record
    /// decodes with schema 0 and is refused at admission.
    #[serde(default)]
    pub permission_obligations: tracejit_effects::ObligationManifest,
    /// The controlled-execution contract this record belongs to. `None` is native mode. Entries
    /// from different contracts are never reused for each other.
    #[serde(default)]
    pub contract: Option<String>,
    pub guards: Vec<Guard>,
    pub outputs: Vec<OutputArtifact>,
    pub stdout: Hash,
    pub stderr: Hash,
    pub exit_code: i32,
    /// How the recorded execution stopped. `None` on records written before termination was typed;
    /// the reuse path refuses those when `exit_code` is in the signal range.
    #[serde(default)]
    pub termination: Option<tracejit_effects::Termination>,
    pub baseline_runtime_ns: u128,
    #[serde(default)]
    pub process_count: usize,
    /// Kept for in-memory reports. The cache stores `process_count` instead of this duplicate.
    #[serde(default, skip_serializing)]
    pub trace: Trace,
    pub last_decision: DecisionRecord,
}

/// One retained candidate's encoded JSON. `decode` is the only step that pays deserialization
/// cost, so a newest-first stable hit does not decode every older candidate first.
#[derive(Clone, Debug)]
pub struct CandidateBytes(Vec<u8>);

impl CandidateBytes {
    pub fn decode(&self) -> Option<StoredExecution> {
        serde_json::from_slice(&self.0).ok()
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct CacheStats {
    pub executions: u64,
    pub objects: u64,
    pub object_bytes: u64,
}

#[derive(Clone, Copy, Debug, Default, Serialize, Deserialize)]
pub struct AdmissionCost {
    pub direct_ns: u64,
    pub hit_ns: u64,
    pub cold_ns: u64,
    pub hits: u64,
    pub skips: u64,
    /// Guard failures that invalidated a record for this identity.
    pub deopts: u64,
    /// When the sample was last updated, so a stale estimate can be discarded.
    pub updated_ms: u128,
}

#[derive(Clone, Copy, Debug, Default)]
pub struct OpenTimings {
    pub prepare_ns: u64,
    pub sqlite_open_ns: u64,
    pub schema_ns: u64,
}

#[derive(Clone, Copy, Debug, Default)]
pub struct QueryTimings {
    pub query_ns: u64,
    pub decode_ns: u64,
}

/// Bumped when the SQLite schema changes, so `Cache::open` runs the migration batch once instead
/// of on every invocation.
const CACHE_SCHEMA_VERSION: i64 = 5;

/// Alternate guarded records retained for one command identity. Inputs are guards, not part of
/// the lookup key, so alternating between two versions of an input must not evict the first
/// result merely because the second was observed later. The bound keeps a pathological workflow
/// from growing the database without limit; the newest records win.
const DEFAULT_MAX_CANDIDATES_PER_IDENTITY: usize = 8;
const MAX_CANDIDATES_ENV: &str = "TRACEJIT_CANDIDATE_BOUND";
const MAX_CANDIDATES_LIMIT: usize = 64;

/// The retention bound is a policy choice, not an execution identity. An experimental override
/// lets the scaling benchmark exercise 1, 2, 4, 8, 16, 32 and 64 candidates without changing the
/// default or making the bound part of a recorded command's key. Invalid values keep the default.
fn max_candidates_per_identity() -> usize {
    std::env::var(MAX_CANDIDATES_ENV)
        .ok()
        .and_then(|value| value.parse::<usize>().ok())
        .filter(|bound| (1..=MAX_CANDIDATES_LIMIT).contains(bound))
        .unwrap_or(DEFAULT_MAX_CANDIDATES_PER_IDENTITY)
}

/// Prefix for per-process restore-intent markers (`restore-intent.v3.<pid>.json`).
///
/// Present after hard kill mid-apply for that pid. Soft rollback clears the writer's file.
/// Concurrent HIT restores in other live processes must not see each other's intents as
/// interruption. Not a multi-file atomic journal.
const RESTORE_INTENT_PREFIX: &str = "restore-intent.v3.";
const RESTORE_INTENT_SUFFIX: &str = ".json";

/// Marker written by the unreleased `0.3.0-alpha.1` development builds (payload schema 1).
///
/// Its payload records bare backup paths and cannot be validated, so recovery consumes the marker
/// without unlinking anything from it. See [`clear_dead_restore_intents`].
const LEGACY_RESTORE_INTENT_PREFIX: &str = "restore-intent.v1.";

/// Marker written by the unqualified `0.3.0-beta.1` candidate (payload schema 2).
///
/// Schema 2 recorded namespace directories and per-link identities but no per-namespace ownership
/// token, so a directory at a recorded name could not be proven to belong to the transaction that
/// wrote the marker. Recovery consumes such a marker and acts on nothing in it.
const PREVIOUS_RESTORE_INTENT_PREFIX: &str = "restore-intent.v2.";

/// Payload schema of a restore intent.
///
/// Version 3 records the private backup directory of every planned link, the `(device, inode)`
/// identity of the destination that link refers to, and per directory the unguessable token written
/// inside it. Recovery decides from the recorded identity and token, never from a name shape, an
/// owner and a mode alone.
const RESTORE_INTENT_VERSION: u32 = 3;

/// Name prefix of the private rollback namespace a restore creates in a destination directory.
///
/// The namespace is a directory created exclusively by this restore, so a path inside it cannot
/// already hold an unrelated file: creation fails if *anything* occupies the name. The name is
/// generated before the link exists, because the durable intent names every link before any of
/// them is created (write-ahead ordering, see [`Cache::restore_outputs`]).
const RESTORE_BACKUP_PREFIX: &str = ".tracejit-restore-backup.";

/// Suffix that marks a private backup *directory* (never a link).
const RESTORE_BACKUP_DIRECTORY_SUFFIX: &str = ".d";

/// File inside a private backup directory that carries its ownership token.
///
/// The token is generated per directory, written there immediately after the directory is created
/// with `create_new`, and recorded in the intent. It is what turns a directory into *established*
/// transaction ownership instead of a name, an owner and a mode that recovery merely recognises: a
/// directory that does not hold this transaction's token is left untouched.
const BACKUP_OWNERSHIP_FILE: &str = ".tracejit-restore-backup-owner";

/// Bytes of randomness in a namespace ownership token (128 bits, hex encoded).
const BACKUP_OWNERSHIP_TOKEN_BYTES: usize = 16;

/// How many namespace names one restore may try before it fails closed.
const MAX_BACKUP_NAMESPACE_ATTEMPTS: u64 = 16;

/// Distinguishes the backup names of successive restores inside one process.
static BACKUP_SEQUENCE: AtomicU64 = AtomicU64::new(0);

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
struct RestoreIntent {
    version: u32,
    pid: u32,
    /// `/proc/<pid>/stat` starttime (field 22). Bound so a recycled PID cannot
    /// masquerade as the original writer and hide an interrupted restore.
    /// Absent/zero in legacy markers → treated as interrupted (fail closed).
    #[serde(default)]
    starttime: u64,
    destinations: Vec<PathBuf>,
    /// Private directories this restore created to hold its backups, with their ownership tokens.
    ///
    /// Recorded so recovery can require a recorded link to live in a directory this transaction
    /// *established*, not merely in one that carries a generated name.
    #[serde(default)]
    backup_directories: Vec<BackupNamespace>,
    /// Hard-link backups this restore planned, in destination order.
    ///
    /// The intent is written **before** the first link is created, so every backup that can exist
    /// is already named here by a durable marker. A completed or rolled-back restore deletes them
    /// itself. A killed one cannot, and a leftover link leaves the destination with more than one
    /// hard link, which makes it unrestorable forever after (`validate_output_precondition` refuses
    /// such a path). The recovery path therefore removes the backups named here, and only for an
    /// intent whose writer is provably gone. A named backup that was never created is skipped.
    #[serde(default)]
    backups: Vec<RestoreBackup>,
}

/// The private rollback link must still be the inode the plan recorded. A missing or replaced
/// link would make the transaction's only copy of a previous destination unreliable, so the hit is
/// refused before it is exposed.
fn verify_backup_link(backup: Option<&RestoreBackup>) -> Result<(), CacheError> {
    let Some(backup) = backup else {
        return Ok(());
    };
    let metadata =
        fs::symlink_metadata(&backup.path).map_err(|source| CacheError::OutputPrecondition {
            path: backup.path.clone(),
            reason: format!("the private backup link cannot be re-inspected: {source}"),
        })?;
    if file_identity(&metadata) != (backup.device, backup.inode) {
        return Err(CacheError::OutputPrecondition {
            path: backup.path.clone(),
            reason: "the private backup link no longer names the recorded destination inode".into(),
        });
    }
    Ok(())
}

/// One planned rollback link: where it lives and what it must be.
///
/// `device`/`inode` are the identity of the destination at planning time. The backup is a hard
/// link of that inode, so recovery can require a recorded path to *be* that link instead of merely
/// looking like a generated name. A pre-existing unrelated regular file can never match.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
struct RestoreBackup {
    path: PathBuf,
    device: u64,
    inode: u64,
    /// The permission state the plan validated at planning time. A hard link shares the inode, so
    /// an in-place `chmod`/`chown` after this record changes the destination and the backup at
    /// once; the prepublication checkpoint compares the live destination against these values.
    #[serde(default)]
    mode: u32,
    #[serde(default)]
    uid: u32,
    #[serde(default)]
    gid: u32,
}

/// One private directory a restore created, and the token that proves it.
///
/// The path is derived before the directory exists and the token is generated with it, so the
/// durable intent can name both before the first link is created.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
struct BackupNamespace {
    path: PathBuf,
    token: String,
}

pub struct Cache {
    root: PathBuf,
    objects: PathBuf,
    executions: PathBuf,
    connection: Connection,
    pub open_timings: OpenTimings,
    last_query: Cell<QueryTimings>,
    /// Set when open found a leftover restore intent whose writer pid is no longer alive.
    interrupted_restore: bool,
}

/// Records whose abandonment stamp a write refused, for the life of this process.
///
/// The stamp is what bounds reconsideration: an abandoned record is never served again. A cache
/// that reads but cannot write (a full disk, a read-only file system) cannot hold that stamp, and
/// a record judged a loser would be served and judged again on the next invocation. Remembering the
/// refusal here refuses the record for the rest of this process instead, so one process serves it
/// at most once. The memory is not durable: a later process can serve the record once more while
/// the stamp keeps failing. `research/tj-admit-001/REPORT.md` §13.3 states that limit.
fn refused_stamps() -> &'static Mutex<HashSet<String>> {
    static REFUSED: OnceLock<Mutex<HashSet<String>>> = OnceLock::new();
    REFUSED.get_or_init(|| Mutex::new(HashSet::new()))
}

fn stamp_memory_key(root: &Path, lookup_key: Hash) -> String {
    format!("{}|{lookup_key}", root.display())
}

impl Cache {
    pub fn open(root: impl Into<PathBuf>) -> Result<Self, CacheError> {
        let root = root.into();
        let started = Instant::now();
        prepare_root(&root)?;
        let objects = root.join("objects");
        let executions = root.join("executions");
        create_dir_all(&objects)?;
        create_dir_all(&executions)?;
        let prepare_ns = u64_nanos(started);
        let database = root.join("db.sqlite3");
        let started = Instant::now();
        let mut connection = Connection::open(&database)?;
        // The timeout must be armed on the connection before `journal_mode=WAL`, which needs an
        // exclusive lock; otherwise concurrent cold starts fail immediately with SQLITE_BUSY.
        connection.busy_timeout(std::time::Duration::from_secs(10))?;
        let sqlite_open_ns = u64_nanos(started);
        let started = Instant::now();
        // The schema, the WAL journal mode and the FULL synchronous setting are persistent. Once
        // the cache has been initialized, re-running the CREATE/ALTER batch on every invocation is
        // warm-path work that buys nothing, so the version stamp selects a one-time migration.
        let version: i64 = connection.query_row("PRAGMA user_version", [], |row| row.get(0))?;
        if version < CACHE_SCHEMA_VERSION {
            // A concurrent open can still return SQLITE_BUSY from `journal_mode=WAL` before the
            // busy handler is armed, so initialization is retried with a bounded backoff. Reads
            // and writes after this point rely on the 10 s busy timeout.
            let mut attempts: u64 = 0;
            loop {
                match initialize_schema(&mut connection) {
                    Ok(()) => break,
                    Err(CacheError::Database(error))
                        if attempts < 20
                            && matches!(
                                error.sqlite_error_code(),
                                Some(
                                    rusqlite::ErrorCode::DatabaseBusy
                                        | rusqlite::ErrorCode::DatabaseLocked
                                )
                            ) =>
                    {
                        attempts += 1;
                        std::thread::sleep(std::time::Duration::from_millis(5 * attempts));
                    }
                    Err(error) => return Err(error),
                }
            }
        }
        let schema_ns = u64_nanos(started);
        let interrupted_restore = dead_restore_intents_present(&root);
        Ok(Self {
            root,
            objects,
            executions,
            connection,
            open_timings: OpenTimings {
                prepare_ns,
                sqlite_open_ns,
                schema_ns,
            },
            last_query: Cell::new(QueryTimings::default()),
            interrupted_restore,
        })
    }

    /// True when a previous process left a restore-intent marker (typically hard-killed mid-apply).
    pub fn has_interrupted_restore(&self) -> bool {
        self.interrupted_restore
    }

    /// Consume the interrupted-restore flag and remove dead intent files.
    ///
    /// Callers that refuse HIT after an interrupted restore must invoke this so a subsequent
    /// clean execution is not blocked forever. Does not attempt to repair user workspace files.
    ///
    /// Cleanup removes the hard links a dead writer left behind, so it takes the same cache-root
    /// lock restoration takes: recovery and restoration must never touch one workspace at the same
    /// time, and a live restore in another process must not have a destination's link count changed
    /// underneath it.
    pub fn consume_interrupted_restore(&mut self) -> bool {
        let present = self.interrupted_restore;
        self.interrupted_restore = false;
        // A lock failure leaves the markers in place, which keeps the next open failing closed
        // rather than skipping recovery silently.
        if let Ok(_recovery_lock) = self.lock_restores() {
            clear_dead_restore_intents(&self.root);
        }
        present
    }

    fn restore_intent_path(&self) -> PathBuf {
        self.root.join(format!(
            "{RESTORE_INTENT_PREFIX}{}{RESTORE_INTENT_SUFFIX}",
            std::process::id()
        ))
    }

    pub fn last_query(&self) -> QueryTimings {
        self.last_query.get()
    }

    pub fn default_root() -> PathBuf {
        if let Some(root) = std::env::var_os("TRACEJIT_CACHE_DIR") {
            return PathBuf::from(root);
        }
        std::env::var_os("HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("."))
            .join(".cache/tracejit")
    }

    pub fn root(&self) -> &Path {
        &self.root
    }

    /// Stores `bytes` under their BLAKE3 hash and returns it.
    ///
    /// Reading an object always rehashes it, so an object that does not match its own name
    /// can never be served. Writing one is therefore allowed to *repair* that name instead
    /// of refusing forever: the bytes written here are exactly the bytes whose BLAKE3 digest
    /// is the destination name. The replacement is a temporary file plus rename, so a
    /// concurrent reader sees either the old object or the new one, never a partial one.
    pub fn put_bytes(&self, bytes: &[u8]) -> Result<Hash, CacheError> {
        let hash = Hash::from(blake3::hash(bytes));
        let destination = self.objects.join(hash.to_string());
        if destination.exists() && self.verify_object(hash).is_ok() {
            return Ok(hash);
        }
        let mut temporary = NamedTempFile::new_in(&self.objects)
            .map_err(|source| io_error(&self.objects, source))?;
        temporary
            .write_all(bytes)
            .and_then(|()| temporary.as_file().sync_all())
            .map_err(|source| io_error(temporary.path(), source))?;
        match temporary.persist_noclobber(&destination) {
            Ok(_) => {}
            Err(error) if error.error.kind() == io::ErrorKind::AlreadyExists => {
                // Either another process stored the same object first, or the existing name
                // holds content that does not match it. Only the second case is repaired.
                if self.verify_object(hash).is_err() {
                    error
                        .file
                        .persist(&destination)
                        .map_err(|error| io_error(&destination, error.error))?;
                }
            }
            Err(error) => return Err(io_error(&destination, error.error)),
        }
        Ok(hash)
    }

    pub fn get_bytes(&self, hash: Hash) -> Result<Vec<u8>, CacheError> {
        let path = self.objects.join(hash.to_string());
        // A missing object is not an operational failure of the cache: the record that names it
        // cannot be served, exactly like a corrupted one, so the hit path must deopt and retrace
        // instead of aborting a command that would succeed when simply executed again. Manual
        // pruning, a partial copy or an interrupted eviction all produce this state. Phase X1
        // audit regression: `a_missing_cached_object_retraces_instead_of_aborting`.
        let bytes = match fs::read(&path) {
            Ok(bytes) => bytes,
            Err(source) if source.kind() == io::ErrorKind::NotFound => {
                return Err(CacheError::CorruptObject { hash });
            }
            Err(source) => return Err(io_error(&path, source)),
        };
        if Hash::from(blake3::hash(&bytes)) != hash {
            return Err(CacheError::CorruptObject { hash });
        }
        Ok(bytes)
    }

    pub fn put_execution(&mut self, record: &StoredExecution) -> Result<(), CacheError> {
        self.record_write_allowed()?;
        let json = serde_json::to_vec(record)?;
        let record_path = self.executions.join(format!("{}.json", record.id));
        atomic_write(&record_path, &json)?;
        let transaction = self.connection.transaction()?;
        transaction.execute(
            "INSERT INTO executions (lookup_key, execution_id, record_json, updated_unix_ms)
             VALUES (?1, ?2, ?3, ?4)
             ON CONFLICT(execution_id) DO UPDATE SET
               lookup_key=excluded.lookup_key,
               record_json=excluded.record_json,
               updated_unix_ms=excluded.updated_unix_ms",
            params![
                record.lookup_key.to_string(),
                record.id,
                json,
                now_unix_ms().to_string()
            ],
        )?;
        let mut stale = Vec::new();
        {
            let mut statement = transaction.prepare(
                "SELECT execution_id FROM executions WHERE lookup_key = ?1
                 ORDER BY CAST(updated_unix_ms AS INTEGER) DESC, execution_id DESC",
            )?;
            let rows = statement.query_map([record.lookup_key.to_string()], |row| {
                row.get::<_, String>(0)
            })?;
            let mut others = Vec::new();
            for row in rows {
                let id = row?;
                if id != record.id {
                    others.push(id);
                }
            }
            // Keep the record just written plus the newest alternates allowed by the policy.
            // The query is newest-first, so the tail is oldest and the current record is never
            // pruned even when several writes share a millisecond timestamp.
            stale.extend(others.into_iter().skip(max_candidates_per_identity() - 1));
        }
        for id in &stale {
            transaction.execute("DELETE FROM executions WHERE execution_id = ?1", [id])?;
        }
        transaction.commit()?;
        for id in stale {
            // The database is authoritative and has already committed. A leftover JSON file is
            // unreachable and harmless, so failing the command after the cache update would make
            // a pruning problem look like an execution failure.
            let _ = fs::remove_file(self.executions.join(format!("{id}.json")));
        }
        Ok(())
    }

    pub fn find(&self, lookup_key: Hash) -> Result<Option<StoredExecution>, CacheError> {
        let started = Instant::now();
        let json: Option<Vec<u8>> = self
            .connection
            .query_row(
                "SELECT record_json FROM executions WHERE lookup_key = ?1",
                [lookup_key.to_string()],
                |row| row.get(0),
            )
            .optional()?;
        let query_ns = u64_nanos(started);
        let started = Instant::now();
        let record = json
            .map(|bytes| serde_json::from_slice(&bytes).map_err(CacheError::from))
            .transpose()?;
        self.last_query.set(QueryTimings {
            query_ns,
            decode_ns: u64_nanos(started),
        });
        Ok(record)
    }

    /// Raw retained candidates for one identity, newest first.
    ///
    /// Decoding is deliberately deferred: the common stable hit only needs the newest record.
    /// The caller must decode each candidate and run its guards before reuse; this API is not a
    /// substitute for validation. A malformed record is skipped by `decode`.
    pub fn find_candidates(&self, lookup_key: Hash) -> Result<Vec<CandidateBytes>, CacheError> {
        let started = Instant::now();
        // Retention already prunes to this bound on write. LIMIT keeps a stale unpruned row from
        // forcing the hit path to pull more JSON than validation will consider.
        let bound = max_candidates_per_identity() as i64;
        // prepare_cached avoids re-compiling the hit-path candidate query on every warm reuse.
        // Correctness is unchanged: same SQL, same LIMIT, same validation of every candidate.
        let mut statement = self.connection.prepare_cached(
            "SELECT record_json FROM executions WHERE lookup_key = ?1
             ORDER BY CAST(updated_unix_ms AS INTEGER) DESC, execution_id DESC
             LIMIT ?2",
        )?;
        let rows = statement
            .query_map(params![lookup_key.to_string(), bound], |row| {
                row.get::<_, Vec<u8>>(0)
            })?
            .collect::<Result<Vec<_>, _>>()?;
        self.last_query.set(QueryTimings {
            query_ns: u64_nanos(started),
            decode_ns: 0,
        });
        Ok(rows.into_iter().map(CandidateBytes).collect())
    }

    pub fn find_by_id(&self, id: &str) -> Result<Option<StoredExecution>, CacheError> {
        let json: Option<Vec<u8>> = self
            .connection
            .query_row(
                "SELECT record_json FROM executions WHERE execution_id = ?1",
                [id],
                |row| row.get(0),
            )
            .optional()?;
        json.map(|bytes| serde_json::from_slice(&bytes).map_err(CacheError::from))
            .transpose()
    }

    pub fn latest(&self) -> Result<Option<StoredExecution>, CacheError> {
        let json: Option<Vec<u8>> = self
            .connection
            .query_row(
                "SELECT record_json FROM executions ORDER BY CAST(updated_unix_ms AS INTEGER) DESC LIMIT 1",
                [],
                |row| row.get(0),
            )
            .optional()?;
        json.map(|bytes| serde_json::from_slice(&bytes).map_err(CacheError::from))
            .transpose()
    }

    /// Restores every captured output.
    ///
    /// This is deliberately *not* a single atomic multi-file transaction. It runs in
    /// phases so that nothing is mutated until every destination precondition, every
    /// content-addressed object, and every rollback backup is ready:
    ///
    /// 1. validate every destination precondition;
    /// 2. verify every CAS object and write it to a temporary file in the destination
    ///    directory;
    /// 3. persist the durable restore intent, naming every backup the next phase will create;
    /// 4. hard-link each destination that already exists to the backup name the intent recorded;
    /// 5. rename each staged file over its destination, or remove a deleted path.
    ///
    /// The intent is written *ahead* of the links (phase 3 before phase 4). A backup is therefore
    /// never unnamed: a process killed between creating a link and recording it cannot leave a
    /// second hard link that recovery has no way to find, which would make the destination
    /// unrestorable forever after (`validate_output_precondition` refuses a multi-linked path).
    /// Recovery can always name the links it must remove, and tolerates names that were recorded
    /// but never created.
    ///
    /// A failure in phase 5 rolls the already-applied outputs back from those backups
    /// before returning, so the caller observes either the fully restored workspace or
    /// the one it started with. A hard kill between two renames can still leave a mixed
    /// workspace; the durable restore-intent marker then forces the next run to refuse HIT
    /// (see [`Self::has_interrupted_restore`]). This is not a multi-file atomic journal.
    ///
    /// An **elided** output (`--elide-identical-restore`) is outside these phases and writes no
    /// intent: it is not staged, not renamed and not backed up. For a **failure** it keeps the same
    /// either/or property by a different means, in [`Self::restore_outputs`]: the timestamps it
    /// re-applies are put back through the descriptors they were set on when a later step fails,
    /// and a failed re-application falls back to restoring the whole output set in one call of this
    /// function. The one field that cannot be returned to its previous value is `ctime`, which no
    /// path sets.
    ///
    /// A **hard kill** is the exception, and it is a known limit, not covered by that sentence: the
    /// timestamps are re-applied before this function writes any intent, so a kill during that loop
    /// leaves part of the set carrying the recorded timestamps and no marker for the next run. Every
    /// such destination already holds the recorded bytes, so no stale content can be served, and the
    /// residue is its `atime` and `ctime`. A kill inside the fallback or the materialized set is
    /// covered, because that path writes the intent.
    /// Exclusive lock around restoration, scoped to this cache root (`<root>/restore.lock`).
    ///
    /// Two processes that share a cache root serialize their restores; processes with different
    /// cache roots do not, and nothing outside TraceJIT takes this lock. `flock` is released by the
    /// kernel when the process dies, so a hard-killed restore cannot leave a lock that blocks every
    /// later run (unlike a lock file created with `O_EXCL`).
    fn lock_restores(&self) -> Result<File, CacheError> {
        let path = self.root.join("restore.lock");
        let file = fs::OpenOptions::new()
            .create(true)
            .truncate(false)
            .write(true)
            .open(&path)
            .map_err(|source| io_error(&path, source))?;
        // SAFETY: `file` owns the descriptor for the lifetime of the returned value; flock only
        // reads the integer descriptor.
        if unsafe { libc::flock(std::os::unix::io::AsRawFd::as_raw_fd(&file), libc::LOCK_EX) } != 0
        {
            return Err(io_error(&path, io::Error::last_os_error()));
        }
        Ok(file)
    }

    /// Restores every recorded output and reports what the restore did.
    ///
    /// `policy` is the restore-tier opt-in (`--elide-identical-restore`). With
    /// `RestorePolicy::default()` this is the unmodified restore: stage, verify, back up, rename,
    /// verify, clean up, for every output.
    ///
    /// The elision is decided per output, by [the post-state comparison](Self::destination_matches_post_state),
    /// and it never skips a field it did not compare: a mismatch, a probe failure or a class the
    /// argument does not cover materializes the file exactly as before.
    pub fn restore_outputs(
        &self,
        outputs: &[OutputArtifact],
        policy: RestorePolicy<'_>,
    ) -> Result<RestoreOutcome, CacheError> {
        // A record with no workspace outputs has nothing to stage, rename, back up or roll back.
        // The restore intent exists so a hard kill *between two renames* cannot leave a mixed
        // workspace; with no destinations there is no such window, and writing the intent would
        // add a temp-file write, an fsync, a rename and a directory fsync to every hit of a pure
        // filter (`readelf`, `objdump`, `cut`, `gzip -c`) for no protection. Measured at 1.6 ms
        // of a 6.9 ms `gzip -6` hit. No guard, output or stream is affected: streams are verified
        // and replayed by the caller, not here.
        if outputs.is_empty() {
            return Ok(RestoreOutcome::default());
        }
        // Serialized: an apply links a backup next to the destination, which makes it
        // multi-linked for the duration of the restore, and `validate_output_precondition`
        // refuses a multi-linked destination. Two concurrent restores of one record (or two
        // records sharing a destination) would otherwise each refuse the other's backup.
        let _restore_lock = self.lock_restores()?;
        let validated = validate_destinations(outputs)?;
        self.restore_validated(outputs, &validated, policy)
    }

    /// Restore against the destination states the production permission guards authorized.
    ///
    /// The permission guards decide reuse eligibility against the live destination; this cache
    /// then validates its own preconditions and plans the backup. The cache cannot re-derive the
    /// permission expectation, so the state each guard observed is carried across that boundary
    /// and the retained snapshot must equal it. A destination that changes between guard
    /// acceptance and this validation is refused rather than re-baselined: the restore would
    /// otherwise publish over a state reuse was never granted for.
    ///
    /// Authorization is verified before the elision decision, so an elided output is held to the
    /// same authorized state as a materialized one and is never left unchecked.
    pub fn restore_outputs_authorized(
        &self,
        outputs: &[OutputArtifact],
        authorized: &[AuthorizedDestination],
        policy: RestorePolicy<'_>,
    ) -> Result<RestoreOutcome, CacheError> {
        if outputs.is_empty() {
            return Ok(RestoreOutcome::default());
        }
        let _restore_lock = self.lock_restores()?;
        let validated = validate_destinations(outputs)?;
        verify_authorized_destinations(&validated, authorized)?;
        self.restore_validated(outputs, &validated, policy)
    }

    /// Decide the elision for already validated destinations, then materialize what is not elided.
    ///
    /// Every destination is validated before the split, so an output that will be elided is held
    /// to exactly the preconditions, inspection and refusals a restored one is. The elision does
    /// not weaken it.
    fn restore_validated(
        &self,
        outputs: &[OutputArtifact],
        validated: &[ValidatedDestination],
        policy: RestorePolicy<'_>,
    ) -> Result<RestoreOutcome, CacheError> {
        if !policy.elide_identical {
            self.restore_materialized(outputs, validated)?;
            return Ok(RestoreOutcome {
                elided: 0,
                compared: 0,
                materialized: u64::try_from(outputs.len()).unwrap_or(u64::MAX),
            });
        }
        let mut candidates: Vec<ElisionCandidate<'_>> = Vec::new();
        let mut remaining: Vec<OutputArtifact> = Vec::new();
        let mut remaining_validated: Vec<ValidatedDestination> = Vec::new();
        let mut compared = 0_u64;
        for (index, output) in outputs.iter().enumerate() {
            match self.destination_matches_post_state(output, policy.observed_metadata_paths) {
                PostStateComparison::Identical {
                    descriptor,
                    previous,
                    recorded_size,
                } => {
                    compared = compared.saturating_add(1);
                    candidates.push(ElisionCandidate {
                        output,
                        descriptor,
                        previous,
                        recorded_size,
                    });
                }
                PostStateComparison::Differs => {
                    compared = compared.saturating_add(1);
                    remaining.push(output.clone());
                    remaining_validated.push(validated[index].clone());
                }
                PostStateComparison::NotApplicable => {
                    remaining.push(output.clone());
                    remaining_validated.push(validated[index].clone());
                }
            }
        }
        // Re-apply the recorded timestamps to every candidate through the descriptor its digest was
        // read from, before anything is materialized: all of them or none. The comparison already
        // read these bytes, so this step changes no content and needs no backup link and no intent
        // entry.
        let mut apply_failure: Option<(PathBuf, CacheError)> = None;
        for candidate in &candidates {
            if let Err(error) = apply_elided_post_state(candidate) {
                apply_failure = Some((candidate.output.path.clone(), error));
                break;
            }
        }
        if let Some((path, error)) = apply_failure {
            // An elision that cannot leave the recorded post-state is not one. The put-back runs
            // first, so the fallback transaction starts from the state the destination set had
            // before the comparison read (apart from the access time that read itself moved), and
            // a fallback that fails and rolls back returns it exactly there. The fallback is the
            // whole output set, in the one transaction every restore uses: it either publishes
            // every destination or it leaves the set it started from.
            let rollback = roll_back_elided_times(&candidates);
            return match self.restore_materialized(outputs, validated) {
                Ok(()) => Ok(RestoreOutcome {
                    elided: 0,
                    compared,
                    materialized: u64::try_from(outputs.len()).unwrap_or(u64::MAX),
                }),
                Err(fallback) => Err(elision_fallback_failure(
                    &path,
                    &error,
                    &fallback,
                    rollback.as_ref(),
                )),
            };
        }
        // Everything that is not elided is materialized in the one transaction every restore uses.
        // If it refuses or rolls back, the timestamps applied above are put back, so a hit that
        // fails leaves the destinations it did not write as the comparison found them.
        if let Err(error) = self.restore_materialized(&remaining, &remaining_validated) {
            return Err(with_rollback_note(
                error,
                roll_back_elided_times(&candidates),
            ));
        }
        Ok(RestoreOutcome {
            elided: u64::try_from(candidates.len()).unwrap_or(u64::MAX),
            compared,
            materialized: u64::try_from(remaining.len()).unwrap_or(u64::MAX),
        })
    }

    /// The unmodified restore: stage each output, verify its CAS object and staged metadata, create
    /// the write-ahead intent, back up the destination, rename, verify publication, then remove the
    /// backups. The caller holds the restore lock and has already run the destination
    /// preconditions and inspection.
    fn restore_materialized(
        &self,
        outputs: &[OutputArtifact],
        validated: &[ValidatedDestination],
    ) -> Result<(), CacheError> {
        if outputs.is_empty() {
            return Ok(());
        }
        let mut staged = Vec::with_capacity(outputs.len());
        for output in outputs {
            staged.push(self.stage_output(output)?);
        }
        // Durability of staged bytes/metadata before any destination rename (single-path
        // atomic replace still depends on rename; this only reduces lost-stage risk).
        sync_staged_parents(outputs)?;
        // Test hook: pauses in the window between validation and planning so a regression can
        // change a destination's permission state there. Unset in production.
        fault::boundary("before-planning");
        // Unit-level arm for the same window: it changes one destination's mode here, with the
        // inode, name and link count unchanged. Never armed outside tests.
        fault::before_planning();
        // Plan the private backup namespace without creating anything: the intent has to name every
        // directory and every link before the first one exists. The plan compares every destination
        // with the state the validation captured and refuses a mismatch instead of re-baselining.
        let mut plan = BackupPlan::plan(outputs, validated)?;
        // Write-ahead ordering: the intent is durable before the first hard link exists, and it
        // names every link this restore is about to create. Soft rollback and successful
        // completion clear it; a hard kill leaves it for the next Cache::open.
        fault::boundary("before-intent");
        self.write_restore_intent(outputs, &plan)?;
        fault::boundary("after-intent");
        // Create the namespace exclusively. A name that is already occupied is never adopted: the
        // sequence moves on and the intent is rewritten before any link exists, so a pre-existing
        // file can neither become a backup nor be named by a later kill as one.
        if let Err(error) = self.install_backup_namespace(outputs, validated, &mut plan) {
            remove_backup_namespace(&plan);
            let _ = self.clear_restore_intent();
            return Err(error);
        }
        let mut created = 0_usize;
        for (index, output) in outputs.iter().enumerate() {
            let Some(backup) = plan.backups[index].as_ref() else {
                continue;
            };
            if let Err(source) = fault::link_destination(&output.path, &backup.path) {
                // The write-ahead namespace must be provably gone before a refusal is reported: a
                // link left behind keeps the destination multi-linked (and refused from then on),
                // and a live intent names a transaction nobody will finish.
                //
                // Cleanup attempts every planned link, not only up to the first failure, and keeps
                // the first failure for reporting. A namespace that still holds a link keeps its
                // ownership token, and the intent is cleared **only** after cleanup is complete:
                // while the token and the intent exist, recovery can still name the links this
                // transaction owns. An incomplete cleanup therefore stays fatal and reports what
                // could not be undone. Each diagnostic is collected, so one never overwrites
                // another.
                let mut reasons = Vec::new();
                match remove_backup_namespace_checked(&plan) {
                    Ok(()) => {
                        if let Err(error) = self.clear_restore_intent() {
                            reasons
                                .push(format!("the restore intent could not be cleared: {error}"));
                        }
                    }
                    Err(error) => reasons.push(format!(
                        "the backup namespace could not be removed: {error}; the restore intent \
                         was kept so recovery can still name the remaining backups"
                    )),
                }
                if !reasons.is_empty() {
                    return Err(CacheError::RestorationRollback {
                        reason: format!(
                            "the backup link for {} failed ({source}) and {}",
                            output.path.display(),
                            reasons.join(", and ")
                        ),
                    });
                }
                // A destination that lost its last link between planning and this link is an
                // invalidated restoration precondition, not an operational failure: `linkat`
                // refuses an inode whose link count already reached zero, which a foreign rename
                // over the destination produces. The path is the destination, because the core
                // uses it to tell a refused replacement from a refused deletion. Every other
                // link error stays a fatal I/O error.
                if source.kind() == io::ErrorKind::NotFound {
                    return Err(CacheError::OutputPrecondition {
                        path: output.path.clone(),
                        reason: format!(
                            "the destination was replaced or removed before its backup link was \
                             created ({source})"
                        ),
                    });
                }
                return Err(io_error(&backup.path, source));
            }
            created += 1;
            if created == 1 {
                fault::boundary("after-first-backup");
            }
        }
        fault::boundary("after-all-backups");
        // Identity of each staged inode, captured before it is renamed into place. The publication
        // check proves the destination now names exactly this inode.
        let staged_identities: Vec<Option<(u64, u64)>> = staged
            .iter()
            .map(|staged| match staged {
                StagedOutput::Content(temporary) => fs::metadata(temporary.path())
                    .ok()
                    .map(|metadata| file_identity(&metadata)),
                StagedOutput::Absence => None,
            })
            .collect();
        let mut applied: Vec<AppliedOutput> = Vec::new();
        for (index, ((output, staged), backup)) in outputs
            .iter()
            .zip(staged)
            .zip(plan.backups.iter().cloned())
            .enumerate()
        {
            // Test hooks: TRACEJIT_TEST_RESTORE_FAIL_PATH / TRACEJIT_TEST_RESTORE_PAUSE_PATH.
            // Unset in production. Pause exists so a harness can SIGKILL mid-apply.
            fault::maybe_pause(&output.path);
            if fault::should_fail(&output.path) {
                let error = CacheError::OutputPrecondition {
                    path: output.path.clone(),
                    reason: "injected restoration failure".into(),
                };
                let error = self.finish_failed_restore(&plan, &applied, error);
                return Err(error);
            }
            // Prepublication, inside the transaction: the destination must still be the state
            // this restore planned for and backed up. The plan and the rollback link were made
            // before the loop reached this output, so a destination replaced, relinked or given a
            // write-independent metadata change in between must not be overwritten, and its new
            // state must not be silently replaced by a rollback of the older one.
            if let Err(error) =
                verify_destination_before_publication(output, plan.backups[index].as_ref())
            {
                let error = self.finish_failed_restore(&plan, &applied, error);
                return Err(error);
            }
            match apply_output(output, staged, backup.map(|backup| backup.path)) {
                Ok(Some(entry)) => applied.push(entry),
                Ok(None) => {}
                Err(error) => {
                    let error = self.finish_failed_restore(&plan, &applied, error);
                    return Err(error);
                }
            }
        }
        // Publication, after the apply and before the hit is exposed: every destination must now
        // carry exactly the artifact's metadata. A rename publishes atomically, but a writer
        // racing the restore can still change the published inode's mode or replace the name; a
        // mismatch rolls the whole restore back from the same private backups the apply loop uses.
        // This is a different property from the prepublication check above: that one establishes
        // what is about to be replaced, this one what was exposed.
        for (index, output) in outputs.iter().enumerate() {
            if let Err(error) = verify_published_metadata(
                output,
                staged_identities[index],
                plan.backups[index].as_ref(),
            ) {
                let error = self.finish_failed_restore(&plan, &applied, error);
                return Err(error);
            }
        }
        // Delete the hard-link backups before clearing the intent: while the intent exists a
        // killed restore is recoverable, and the next run can name the links it has to remove.
        // A kill part-way through leaves some names that no longer exist, which recovery skips.
        let mut removed = 0_usize;
        for entry in std::mem::take(&mut applied) {
            if let AppliedOutput::Replaced(_, backup) = entry {
                fs::remove_file(&backup).map_err(|source| io_error(&backup, source))?;
                removed += 1;
                if removed == 1 {
                    fault::boundary("cleanup-after-first-backup");
                }
            }
        }
        // The links are gone, so the private directories are empty and can be removed before the
        // intent is cleared. A directory that still holds a link (a failed rollback) is kept: the
        // link is the caller's only copy of the previous bytes.
        remove_backup_directories(&plan);
        fault::boundary("before-intent-removal");
        self.clear_restore_intent()?;
        Ok(())
    }

    /// Undoes the applied outputs after a failed restore step and cleans up the backups the
    /// transaction no longer needs.
    ///
    /// Every backup whose rollback failed is kept: it is then the only name of the caller's
    /// previous bytes. The restore intent is cleared only when the rollback and its cleanup fully
    /// unwound the transaction, so a surviving link always stays named for recovery.
    fn finish_failed_restore(
        &self,
        plan: &BackupPlan,
        applied: &[AppliedOutput],
        error: CacheError,
    ) -> CacheError {
        let (error, fully_unwound) = unwind_failed_restore(plan, applied, error);
        if fully_unwound {
            let _ = self.clear_restore_intent();
        }
        error
    }

    fn write_restore_intent(
        &self,
        outputs: &[OutputArtifact],
        plan: &BackupPlan,
    ) -> Result<(), CacheError> {
        let pid = std::process::id();
        let starttime = process_starttime(pid).ok_or_else(|| CacheError::OutputPrecondition {
            path: self.restore_intent_path(),
            reason: "could not read /proc/self starttime for restore-intent".into(),
        })?;
        let intent = RestoreIntent {
            version: RESTORE_INTENT_VERSION,
            pid,
            starttime,
            destinations: outputs.iter().map(|output| output.path.clone()).collect(),
            backup_directories: plan.namespaces.clone(),
            backups: plan.backups.iter().flatten().cloned().collect(),
        };
        let path = self.restore_intent_path();
        let bytes = serde_json::to_vec(&intent)?;
        let mut temporary =
            NamedTempFile::new_in(&self.root).map_err(|source| io_error(&self.root, source))?;
        temporary
            .write_all(&bytes)
            .map_err(|source| io_error(temporary.path(), source))?;
        temporary
            .as_file()
            .sync_data()
            .map_err(|source| io_error(temporary.path(), source))?;
        temporary
            .persist(&path)
            .map_err(|error| io_error(&path, error.error))?;
        // Persist the directory entry that names the intent.
        sync_dir(&self.root)?;
        Ok(())
    }

    /// Create the private backup directories, moving to a fresh name when one is occupied.
    ///
    /// Creation is exclusive (`create_dir`, mode 0700): if anything already sits at the planned
    /// name the restore does **not** adopt it. It picks the next sequence and rewrites the intent
    /// before any link exists, so the durable marker never names a path this transaction did not
    /// create.
    fn install_backup_namespace(
        &self,
        outputs: &[OutputArtifact],
        validated: &[ValidatedDestination],
        plan: &mut BackupPlan,
    ) -> Result<(), CacheError> {
        let mut attempts = 0_u64;
        loop {
            match create_backup_namespaces(&plan.namespaces) {
                Ok(()) => return Ok(()),
                Err(Some(occupied)) => {
                    attempts += 1;
                    if attempts > MAX_BACKUP_NAMESPACE_ATTEMPTS {
                        return Err(CacheError::OutputPrecondition {
                            path: occupied,
                            reason: "could not create an exclusive backup directory: every \
                                     candidate name is occupied by another entry"
                                .into(),
                        });
                    }
                    plan.resequence(outputs, validated, plan.sequence.wrapping_add(1))?;
                    self.write_restore_intent(outputs, plan)?;
                }
                Err(None) => {
                    return Err(CacheError::OutputPrecondition {
                        path: self.root.clone(),
                        reason: "could not create a private backup directory".into(),
                    })
                }
            }
        }
    }

    fn clear_restore_intent(&self) -> Result<(), CacheError> {
        let path = self.restore_intent_path();
        match fs::remove_file(&path) {
            Ok(()) => Ok(()),
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
            Err(source) => Err(io_error(&path, source)),
        }
    }

    /// Verifies one cached output and stages it without touching the destination.
    fn stage_output(&self, output: &OutputArtifact) -> Result<StagedOutput, CacheError> {
        if output.artifact_version != OUTPUT_ARTIFACT_VERSION {
            return Err(CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: format!(
                    "output artifact schema version {} is not current ({}); retracing",
                    output.artifact_version, OUTPUT_ARTIFACT_VERSION
                ),
            });
        }
        validate_artifact_shape(output)?;
        let parent = output
            .path
            .parent()
            .ok_or_else(|| CacheError::InvalidOutputPath(output.path.clone()))?;
        match output.kind {
            OutputKind::Deleted => Ok(StagedOutput::Absence),
            OutputKind::File => {
                let hash = output
                    .content
                    .ok_or_else(|| CacheError::InvalidOutputPath(output.path.clone()))?;
                // Stream CAS → staging while hashing so large objects are not held twice in
                // memory. The digest must match the object name before any destination mutate.
                let source_path = self.objects.join(hash.to_string());
                // Same rule as `get_bytes`: a missing object is a record that cannot be served,
                // not an operational failure. Without this mapping a pruned, partially copied or
                // interrupted-eviction object aborts the user's command instead of retracing it,
                // so the command never runs at all. The Phase AA real-world harness found this on
                // an output-file workload (gzip -9 -k); the stream path already retraced, the
                // output path did not. Regression: `a_missing_cached_output_object_retraces`.
                let mut source = match File::open(&source_path) {
                    Ok(file) => file,
                    Err(source) if source.kind() == io::ErrorKind::NotFound => {
                        return Err(CacheError::CorruptObject { hash });
                    }
                    Err(source) => return Err(io_error(&source_path, source)),
                };
                // Test hook for the prune-versus-restore window: mutates the object *after*
                // this descriptor is open. Unset in normal use.
                fault::maybe_mutate_object(&source_path);
                let mut temporary =
                    NamedTempFile::new_in(parent).map_err(|source| io_error(parent, source))?;
                let mut hasher = blake3::Hasher::new();
                let mut buffer = [0_u8; 64 * 1024];
                loop {
                    let read = source
                        .read(&mut buffer)
                        .map_err(|source| io_error(&source_path, source))?;
                    if read == 0 {
                        break;
                    }
                    hasher.update(&buffer[..read]);
                    temporary
                        .write_all(&buffer[..read])
                        .map_err(|source| io_error(temporary.path(), source))?;
                }
                if Hash::from(hasher.finalize()) != hash {
                    return Err(CacheError::CorruptObject { hash });
                }
                // Flush file *data* before rename. Full `sync_all` also waits on inode metadata of
                // the temporary name; that metadata is not part of Obs(E) and is discarded on
                // rename. CAS object puts still use `sync_all`. Crash before rename remains
                // fail-closed (retrace); multi-output hard-kill atomicity is unchanged.
                temporary
                    .as_file()
                    .sync_data()
                    .map_err(|source| io_error(temporary.path(), source))?;
                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    // Ownership first: chown clears setuid/setgid bits, so restoring the mode must
                    // be the last metadata operation except for timestamps.
                    if let (Some(uid), Some(gid)) = (output.unix_uid, output.unix_gid) {
                        std::os::unix::fs::chown(temporary.path(), Some(uid), Some(gid))
                            .map_err(|source| io_error(temporary.path(), source))?;
                    }
                    if let Some(mode) = output.unix_mode {
                        temporary
                            .as_file()
                            .set_permissions(fs::Permissions::from_mode(mode))
                            .map_err(|source| io_error(temporary.path(), source))?;
                    }
                    if let Some(times) = recorded_file_times(output)? {
                        temporary
                            .as_file()
                            .set_times(times)
                            .map_err(|source| io_error(temporary.path(), source))?;
                    }
                }
                verify_staged_metadata(&temporary, output)?;
                Ok(StagedOutput::Content(temporary))
            }
        }
    }

    /// Does this destination already hold the recorded post-state?
    ///
    /// Fields that must match, per file: regular-file type, permission bits (`0o7777`), uid, gid,
    /// link count 1, size, a dense block count, mtime, and the content digest over a full read. The
    /// record stores no size, so the CAS object's length is the recorded size: it is the bytes the
    /// artifact was captured from. The access time is deliberately **not** compared, because the
    /// comparison read itself moves it (`relatime`) and because it is not a fixpoint of this
    /// implementation; it is re-applied from the record instead.
    ///
    /// Anything this function cannot establish is `NotApplicable`, which materializes the file as
    /// before. That includes a probe failure: the destination is then replaced by verified bytes
    /// instead of being trusted.
    ///
    /// **One file description.** Every probe, the digest and the timestamps the elision then sets
    /// run on the descriptor this function opens (`O_NOFOLLOW`), not on two lookups of the same
    /// name. The `fstat`, the hash, the `set_times` and the second `fstat` therefore describe and
    /// change one file. What this cannot exclude is a writer that already holds the destination
    /// open, and the exposure does not end with the read: it lasts as long as that writer holds the
    /// inode, including after the hit is reported. A same-size write before `set_times` is masked
    /// by the elision's own `set_times`, so the second `fstat` cannot report it, and a same-size
    /// write after the second `fstat` is never read again. Nothing on this path closes it: a second
    /// full read only moves the point at which the writer can act, and `flock` is advisory, so it
    /// cannot bind a writer that does not take it. Only publishing a new inode closes it, and that
    /// is what the default restore does — the remedy is the default path, which is why this flag is
    /// opt-in. Disclosed in `research/tj-restore-001/README.md` §2.
    fn destination_matches_post_state(
        &self,
        output: &OutputArtifact,
        observed_metadata_paths: &[PathBuf],
    ) -> PostStateComparison {
        if output.kind != OutputKind::File {
            // A recorded deletion must still be applied.
            return PostStateComparison::NotApplicable;
        }
        // The elision does not call `stage_output`, so it applies that function's gates itself: a
        // record of a schema this build does not write, and one whose shape disagrees with its
        // kind, are restored rather than compared. `stage_output` refuses both before any
        // destination is touched.
        if output.artifact_version != OUTPUT_ARTIFACT_VERSION
            || validate_artifact_shape(output).is_err()
        {
            return PostStateComparison::NotApplicable;
        }
        if observed_metadata_paths
            .iter()
            .any(|path| path == &output.path)
        {
            // This record guarded this path's metadata, which includes `ctime` and the inode
            // number. Neither is reproducible by a restore or an elision, so nothing can be
            // claimed about that observation.
            return PostStateComparison::NotApplicable;
        }
        let (
            Some(expected_content),
            Some(expected_mode),
            Some(expected_type),
            Some(expected_uid),
            Some(expected_gid),
            Some(expected_modified),
            Some(_expected_accessed),
        ) = (
            output.content,
            output.unix_mode,
            output.unix_file_type,
            output.unix_uid,
            output.unix_gid,
            output.unix_modified_ns,
            output.unix_accessed_ns,
        )
        else {
            return PostStateComparison::NotApplicable;
        };
        // The recorded size, derived from the recorded content. One stat on the CAS object; the
        // comparison read below is then bounded by the bytes the restore would itself read and
        // write, and a destination of a different size is refused without any read at all.
        let recorded_size = match fs::metadata(self.objects.join(expected_content.to_string())) {
            Ok(metadata) => metadata.len(),
            Err(_) => return PostStateComparison::NotApplicable,
        };
        #[cfg(unix)]
        {
            // One descriptor for the whole decision and for the publication: the `fstat`,
            // the digest, the `set_times` and the re-check in `compare_open_destination` all name
            // this one file description.
            let descriptor = match open_destination(&output.path) {
                Ok(descriptor) => descriptor,
                Err(_) => return PostStateComparison::NotApplicable,
            };
            compare_open_destination(
                &RecordedPostState {
                    content: expected_content,
                    mode: expected_mode,
                    file_type: expected_type,
                    uid: expected_uid,
                    gid: expected_gid,
                    modified: expected_modified,
                    recorded_size,
                },
                descriptor,
            )
        }
        #[cfg(not(unix))]
        {
            let _ = (
                expected_mode,
                expected_type,
                expected_uid,
                expected_gid,
                expected_modified,
            );
            PostStateComparison::NotApplicable
        }
    }

    /// The cost history for one cache identity, if one has been recorded.
    pub fn admission_cost(&self, lookup_key: Hash) -> Result<Option<AdmissionCost>, CacheError> {
        self.connection
            .query_row(
                "SELECT direct_ns, hit_ns, cold_ns, hits, skips, deopts, updated_unix_ms \
                 FROM admission WHERE lookup_key = ?1",
                [lookup_key.to_string()],
                |row| {
                    Ok(AdmissionCost {
                        // INTEGER columns via rusqlite `fallible_uint`: u64 ↔ i64 try_from.
                        direct_ns: row.get(0)?,
                        hit_ns: row.get(1)?,
                        cold_ns: row.get(2)?,
                        hits: row.get(3)?,
                        skips: row.get(4)?,
                        deopts: row.get(5)?,
                        updated_ms: row.get::<_, String>(6)?.parse().unwrap_or_default(),
                    })
                },
            )
            .optional()
            .map_err(CacheError::from)
    }

    /// Records one native direct-runtime sample for this identity.
    ///
    /// **Only a native execution may call this.** `direct_ns` is the estimate of what running the
    /// command without a trace costs, so a traced runtime must never enter it. Revision 2 blended
    /// every sample 3:1 into this column, including the traced child's runtime, and after one trace
    /// and one hit the stored "direct" cost was 8 % above the only native run ever measured. The
    /// sample is stored as measured: no blend, no average, no model state elsewhere.
    /// A cost observation is never part of a cache key.
    pub fn record_native_direct(&self, lookup_key: Hash, direct_ns: u64) -> Result<(), CacheError> {
        self.admission_write_allowed()?;
        self.connection.execute(
            "INSERT INTO admission
                 (lookup_key, direct_ns, hit_ns, cold_ns, hits, skips, deopts, updated_unix_ms)
             VALUES (?1, ?2, 0, 0, 0, 1, 0, ?3)
             ON CONFLICT(lookup_key) DO UPDATE SET
                 direct_ns=excluded.direct_ns,
                 skips=skips + 1,
                 updated_unix_ms=excluded.updated_unix_ms",
            params![lookup_key.to_string(), direct_ns, now_unix_ms().to_string()],
        )?;
        Ok(())
    }

    /// Records the measured cost of one served hit. The row is created when it is absent.
    pub fn record_hit(&self, lookup_key: Hash, hit_ns: u64) -> Result<(), CacheError> {
        self.admission_write_allowed()?;
        self.connection.execute(
            "INSERT INTO admission
                 (lookup_key, direct_ns, hit_ns, cold_ns, hits, skips, deopts, updated_unix_ms)
             VALUES (?1, 0, ?2, 0, 1, 0, 0, ?3)
             ON CONFLICT(lookup_key) DO UPDATE SET
                 hit_ns=excluded.hit_ns,
                 hits=hits + 1,
                 updated_unix_ms=excluded.updated_unix_ms",
            params![lookup_key.to_string(), hit_ns, now_unix_ms().to_string()],
        )?;
        Ok(())
    }

    /// Records the measured cost of a traced (cold) invocation for one identity.
    ///
    /// This fills the cold sample, which no other path can measure, and counts a deoptimisation.
    /// It is a cost observation, never part of a cache key. The row is created when it is absent,
    /// so a traced invocation that had no admission row still leaves the sample behind; a bare
    /// `UPDATE` used to change zero rows and report success.
    pub fn record_cold(
        &self,
        lookup_key: Hash,
        cold_ns: u64,
        deoptimized: bool,
    ) -> Result<(), CacheError> {
        if cold_ns == 0 && !deoptimized {
            return Ok(());
        }
        self.admission_write_allowed()?;
        self.connection.execute(
            "INSERT INTO admission
                 (lookup_key, direct_ns, hit_ns, cold_ns, hits, skips, deopts, updated_unix_ms)
             VALUES (?1, 0, 0, ?2, 0, 0, ?3, ?4)
             ON CONFLICT(lookup_key) DO UPDATE SET
                 cold_ns=CASE WHEN excluded.cold_ns = 0 THEN cold_ns ELSE excluded.cold_ns END,
                 deopts=deopts + excluded.deopts,
                 updated_unix_ms=excluded.updated_unix_ms",
            params![
                lookup_key.to_string(),
                cold_ns,
                u64::from(deoptimized),
                now_unix_ms().to_string()
            ],
        )?;
        Ok(())
    }

    /// Marks this identity's record abandoned after measured evidence showed that serving it would
    /// lose again. The stamp is written once and never cleared: an abandoned record is not served
    /// and not retraced, so the decision cannot oscillate.
    pub fn abandon_admission(&self, lookup_key: Hash) -> Result<(), CacheError> {
        let stamp = now_unix_ms().to_string();
        let result = self.admission_write_allowed().and_then(|()| {
            self.connection
                .execute(
                    "INSERT INTO admission
                         (lookup_key, direct_ns, hit_ns, cold_ns, hits, skips, deopts,
                          abandoned_unix_ms, updated_unix_ms)
                     VALUES (?1, 0, 0, 0, 0, 0, 0, ?2, ?2)
                     ON CONFLICT(lookup_key) DO UPDATE SET
                         abandoned_unix_ms=CASE
                             WHEN abandoned_unix_ms = 0 THEN excluded.abandoned_unix_ms
                             ELSE abandoned_unix_ms END",
                    params![lookup_key.to_string(), stamp],
                )
                .map_err(CacheError::from)
        });
        if result.is_err() {
            // The stamp did not persist, so the durable state cannot refuse the record. Refuse it
            // in this process instead: the record was judged a loser on measurement, and serving
            // it again would lose again.
            self.remember_refused_stamp(lookup_key);
        }
        result.map(|_| ())
    }

    /// Whether measured evidence has abandoned this identity's record.
    ///
    /// A stamp whose write failed is remembered for the life of this process (see
    /// [`refused_stamps`]), so a refused stamp still refuses the record here.
    pub fn is_abandoned(&self, lookup_key: Hash) -> Result<bool, CacheError> {
        Ok(matches!(
            self.admission_block(lookup_key)?,
            Some(AdmissionBlock::Abandoned)
        ))
    }

    /// Why this identity's record must not be reused, from durable state, in one query.
    ///
    /// The abandonment stamp is written by measured evidence. The pending evaluation is a durable
    /// claim written *before* an adaptive hit that needs a decision (see
    /// [`Self::begin_admission_evaluation`]); a claim that was never cleared means the decision
    /// that authorises reuse was never recorded, so the record is refused from then on. Both are
    /// durable and survive the process, which is the point: `tracejit run` is one process per
    /// command, so a refusal held only in memory bounds nothing (review finding B19).
    pub fn admission_block(&self, lookup_key: Hash) -> Result<Option<AdmissionBlock>, CacheError> {
        let (stamp, pending): (i64, bool) = self
            .connection
            .query_row(
                "SELECT COALESCE(
                     (SELECT abandoned_unix_ms FROM admission WHERE lookup_key = ?1), 0),
                     EXISTS(SELECT 1 FROM admission_pending WHERE lookup_key = ?1)",
                [lookup_key.to_string()],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .map_err(CacheError::from)?;
        if stamp > 0 || self.stamp_was_refused_in_memory(lookup_key) {
            return Ok(Some(AdmissionBlock::Abandoned));
        }
        Ok(pending.then_some(AdmissionBlock::PendingEvaluation))
    }

    /// Durably claims the right to serve one adaptive hit under a measured decision.
    ///
    /// The row is written before any cached output is restored. If it cannot be written, the
    /// caller must run the command natively instead of serving the hit: a hit that cannot be
    /// judged durably would be judged again on the next invocation. A row that is still present
    /// later is a claim that was never cleared, and [`Self::admission_block`] refuses the record.
    pub fn begin_admission_evaluation(&self, lookup_key: Hash) -> Result<(), CacheError> {
        self.pending_write_allowed()?;
        self.connection
            .execute(
                "INSERT INTO admission_pending (lookup_key, marked_unix_ms) VALUES (?1, ?2)",
                params![lookup_key.to_string(), now_unix_ms().to_string()],
            )
            .map_err(CacheError::from)?;
        Ok(())
    }

    /// Releases the pending evaluation after its decision is durably recorded.
    ///
    /// The caller must call this only after the cost history and, when the rule abandoned the
    /// record, the abandonment stamp are committed. A failed clear leaves the record refused.
    pub fn clear_admission_evaluation(&self, lookup_key: Hash) -> Result<(), CacheError> {
        self.connection
            .execute(
                "DELETE FROM admission_pending WHERE lookup_key = ?1",
                [lookup_key.to_string()],
            )
            .map_err(CacheError::from)?;
        Ok(())
    }

    fn remember_refused_stamp(&self, lookup_key: Hash) {
        if let Ok(mut refused) = refused_stamps().lock() {
            refused.insert(stamp_memory_key(&self.root, lookup_key));
        }
    }

    fn stamp_was_refused_in_memory(&self, lookup_key: Hash) -> bool {
        refused_stamps()
            .lock()
            .map(|refused| refused.contains(&stamp_memory_key(&self.root, lookup_key)))
            .unwrap_or(false)
    }

    /// The supervisor's fault-injection hook for the admission table. Unset in normal use; it
    /// exists so a test can prove that a bookkeeping failure never replaces a completed result.
    fn admission_write_allowed(&self) -> Result<(), CacheError> {
        match std::env::var_os("TRACEJIT_TEST_ADMISSION_FAIL") {
            Some(value) if !value.is_empty() => Err(CacheError::InjectedAdmissionFailure),
            _ => Ok(()),
        }
    }

    /// The supervisor's fault-injection hook for the execution record. Unset in normal use; it
    /// exists so a test can prove that a refused record write never replaces a completed result.
    fn record_write_allowed(&self) -> Result<(), CacheError> {
        match std::env::var_os("TRACEJIT_TEST_RECORD_FAIL") {
            Some(value) if !value.is_empty() => Err(CacheError::InjectedRecordWriteFailure),
            _ => Ok(()),
        }
    }

    /// The supervisor's fault-injection hook for the pending-evaluation claim. Unset in normal
    /// use; it exists so a test can prove that a claim which cannot be written runs natively.
    fn pending_write_allowed(&self) -> Result<(), CacheError> {
        match std::env::var_os("TRACEJIT_TEST_PENDING_FAIL") {
            Some(value) if !value.is_empty() => Err(CacheError::InjectedPendingFailure),
            _ => Ok(()),
        }
    }

    /// Reserves `charge_ns` of the adaptive admission exploration budget.
    ///
    /// Returns `false` when the charge would take the cumulative reservation past `budget_ns`. The
    /// check and the write are one statement, so two concurrent invocations cannot both take the
    /// last of the budget. The reservation is what bounds exploration spend per cache; it is a
    /// policy quantity and is never part of a cache key.
    pub fn reserve_admission_bootstrap(
        &self,
        charge_ns: u64,
        budget_ns: u64,
    ) -> Result<bool, CacheError> {
        let reserved = self.connection.execute(
            "UPDATE admission_budget
                 SET reserved_ns = reserved_ns + ?1, bootstrap_traces = bootstrap_traces + 1
             WHERE id = 1 AND reserved_ns + ?1 <= ?2",
            params![charge_ns, budget_ns],
        )?;
        Ok(reserved == 1)
    }

    /// `(reserved_ns, bootstrap_traces)` for the adaptive admission exploration budget.
    pub fn admission_bootstrap_budget(&self) -> Result<(u64, u64), CacheError> {
        self.connection
            .query_row(
                "SELECT reserved_ns, bootstrap_traces FROM admission_budget WHERE id = 1",
                [],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .map_err(CacheError::from)
    }

    pub fn stats(&self) -> Result<CacheStats, CacheError> {
        let executions =
            self.connection
                .query_row("SELECT COUNT(*) FROM executions", [], |row| row.get(0))?;
        let mut objects = 0_u64;
        let mut object_bytes = 0_u64;
        for entry in
            fs::read_dir(&self.objects).map_err(|source| io_error(&self.objects, source))?
        {
            let entry = entry.map_err(|source| io_error(&self.objects, source))?;
            if entry
                .file_type()
                .map_err(|source| io_error(entry.path(), source))?
                .is_file()
            {
                objects += 1;
                object_bytes += entry
                    .metadata()
                    .map_err(|source| io_error(entry.path(), source))?
                    .len();
            }
        }
        Ok(CacheStats {
            executions,
            objects,
            object_bytes,
        })
    }

    pub fn clear(self) -> Result<(), CacheError> {
        drop(self.connection);
        let marker = self.root.join(".tracejit-cache-v1");
        if !marker.is_file() {
            return Err(CacheError::UnsafeRoot {
                path: self.root,
                reason: "cache ownership marker is missing".into(),
            });
        }
        for directory in [&self.objects, &self.executions] {
            if directory.exists() {
                fs::remove_dir_all(directory).map_err(|source| io_error(directory, source))?;
            }
        }
        for name in [
            "db.sqlite3",
            "db.sqlite3-wal",
            "db.sqlite3-shm",
            "db.sqlite3-journal",
            ".tracejit-cache-v1",
        ] {
            let path = self.root.join(name);
            match fs::remove_file(&path) {
                Ok(()) => {}
                Err(error) if error.kind() == io::ErrorKind::NotFound => {}
                Err(source) => return Err(io_error(&path, source)),
            }
        }
        match fs::remove_dir(&self.root) {
            Ok(()) => {}
            Err(error)
                if matches!(
                    error.kind(),
                    io::ErrorKind::DirectoryNotEmpty | io::ErrorKind::NotFound
                ) => {}
            Err(source) => return Err(io_error(&self.root, source)),
        }
        Ok(())
    }

    fn verify_object(&self, hash: Hash) -> Result<(), CacheError> {
        let path = self.objects.join(hash.to_string());
        let file = File::open(&path).map_err(|source| io_error(&path, source))?;
        let actual = hash_reader(file).map_err(|source| io_error(&path, source))?;
        if actual != hash {
            return Err(CacheError::CorruptObject { hash });
        }
        Ok(())
    }
}

fn prepare_root(root: &Path) -> Result<(), CacheError> {
    if let Ok(metadata) = fs::symlink_metadata(root) {
        if metadata.file_type().is_symlink() || !metadata.is_dir() {
            return Err(CacheError::UnsafeRoot {
                path: root.to_path_buf(),
                reason: "root must be a real directory, not a symlink or file".into(),
            });
        }
    } else {
        create_dir_all(root)?;
    }
    let marker = root.join(".tracejit-cache-v1");
    if marker.is_file() {
        return Ok(());
    }
    // The marker is our own file, so it is never "unrelated content". Listing it here closes a
    // first-initialization race: two processes starting against the same fresh root both observe
    // `marker.is_file() == false`, and the peer that writes the marker between that check and this
    // enumeration would otherwise look like foreign content, abort the run with "unsafe cache
    // root", and never execute the command it was invoked for. Observed in
    // crates/tracejit-cli/tests/linux_integration.rs::concurrent_identical_runs_neither_fail_nor_reuse_unsafely.
    let allowed = [
        "objects",
        "executions",
        "db.sqlite3",
        "db.sqlite3-wal",
        "db.sqlite3-shm",
        "db.sqlite3-journal",
        ".tracejit-cache-v1",
    ];
    for entry in fs::read_dir(root).map_err(|source| io_error(root, source))? {
        let entry = entry.map_err(|source| io_error(root, source))?;
        if !allowed.iter().any(|name| entry.file_name() == *name) {
            return Err(CacheError::UnsafeRoot {
                path: root.to_path_buf(),
                reason: format!("unexpected existing entry: {}", entry.path().display()),
            });
        }
    }
    // A peer may have created the marker since the check above. Adopt it without writing to it:
    // writing would follow whatever now sits at that path, including a symlink.
    if fs::symlink_metadata(&marker).is_ok() {
        return Ok(());
    }
    fs::write(&marker, b"TraceJIT cache v1\n").map_err(|source| io_error(&marker, source))
}

/// Creates the multi-candidate schema, migrating a v1 cache without dropping its records.
///
/// The old table made `lookup_key` the primary key, which silently replaced an alternate input
/// state. SQLite cannot drop that constraint in place, so the migration copies every old row into
/// a new table keyed by `execution_id` inside one transaction. A crash leaves the old table and
/// `user_version` untouched.
fn initialize_schema(connection: &mut Connection) -> Result<(), CacheError> {
    connection.execute_batch(
        "PRAGMA busy_timeout=10000;
         PRAGMA journal_mode=WAL;
         PRAGMA synchronous=FULL;
         CREATE TABLE IF NOT EXISTS executions (
             lookup_key TEXT PRIMARY KEY NOT NULL,
             execution_id TEXT NOT NULL,
             record_json BLOB NOT NULL,
             updated_unix_ms TEXT NOT NULL
         );",
    )?;
    let transaction = connection.transaction()?;
    transaction.execute_batch(
        "CREATE TABLE executions_candidates (
             lookup_key TEXT NOT NULL,
             execution_id TEXT PRIMARY KEY NOT NULL,
             record_json BLOB NOT NULL,
             updated_unix_ms TEXT NOT NULL
         );
         INSERT OR REPLACE INTO executions_candidates
             (lookup_key, execution_id, record_json, updated_unix_ms)
             SELECT lookup_key, execution_id, record_json, updated_unix_ms
             FROM executions
             ORDER BY CAST(updated_unix_ms AS INTEGER) ASC, rowid ASC;
         DROP TABLE executions;
         ALTER TABLE executions_candidates RENAME TO executions;
         CREATE INDEX IF NOT EXISTS executions_lookup_key
             ON executions(lookup_key, updated_unix_ms);
         CREATE TABLE IF NOT EXISTS admission (
             lookup_key TEXT PRIMARY KEY NOT NULL,
             direct_ns INTEGER NOT NULL,
             hit_ns INTEGER NOT NULL,
             cold_ns INTEGER NOT NULL,
             hits INTEGER NOT NULL,
             skips INTEGER NOT NULL,
             deopts INTEGER NOT NULL DEFAULT 0,
             abandoned_unix_ms INTEGER NOT NULL DEFAULT 0,
             updated_unix_ms TEXT NOT NULL
         );
         CREATE TABLE IF NOT EXISTS admission_budget (
             id INTEGER PRIMARY KEY CHECK (id = 1),
             reserved_ns INTEGER NOT NULL,
             bootstrap_traces INTEGER NOT NULL
         );
         INSERT OR IGNORE INTO admission_budget (id, reserved_ns, bootstrap_traces) VALUES (1, 0, 0);
         CREATE TABLE IF NOT EXISTS admission_pending (
             lookup_key TEXT PRIMARY KEY NOT NULL,
             marked_unix_ms TEXT NOT NULL
         );
         PRAGMA user_version=5;",
    )?;
    transaction.commit()?;
    // Older caches predate the deoptimisation counter; adding it is idempotent and ignored when
    // the column already exists.
    let _ = connection.execute(
        "ALTER TABLE admission ADD COLUMN deopts INTEGER NOT NULL DEFAULT 0",
        [],
    );
    // Schema 4 adds the abandonment stamp. A record abandoned on measured evidence is never
    // served again; the stamp is not part of any cache key.
    let _ = connection.execute(
        "ALTER TABLE admission ADD COLUMN abandoned_unix_ms INTEGER NOT NULL DEFAULT 0",
        [],
    );
    Ok(())
}

pub fn output_from_path(
    cache: &Cache,
    path: &Path,
    deleted: bool,
    allows_create: bool,
) -> Result<OutputArtifact, CacheError> {
    output_from_path_with_permission(cache, path, deleted, allows_create, None)
}

pub fn output_from_path_with_permission(
    cache: &Cache,
    path: &Path,
    deleted: bool,
    allows_create: bool,
    permission: Option<tracejit_effects::PermissionArtifact>,
) -> Result<OutputArtifact, CacheError> {
    if deleted || !path.exists() {
        return Ok(OutputArtifact {
            path: path.to_path_buf(),
            kind: OutputKind::Deleted,
            content: None,
            unix_mode: None,
            unix_file_type: None,
            permission,
            unix_uid: None,
            unix_gid: None,
            unix_accessed_ns: None,
            unix_modified_ns: None,
            artifact_version: OUTPUT_ARTIFACT_VERSION,
            allows_create: false,
        });
    }
    // Capture metadata before hashing: reading the file updates its atime (subject to
    // relatime), and the artifact must record the tool's final effects, not the cache's read.
    #[cfg(unix)]
    let (
        unix_mode,
        unix_file_type,
        unix_uid,
        unix_gid,
        unix_accessed_ns,
        unix_modified_ns,
        inspected,
    ) = {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        let metadata = fs::metadata(path).map_err(|source| io_error(path, source))?;
        let mode = metadata.permissions().mode();
        (
            Some(mode & 0o7777),
            Some(mode & 0o170000),
            Some(metadata.uid()),
            Some(metadata.gid()),
            Some(i128::from(metadata.atime()) * 1_000_000_000 + i128::from(metadata.atime_nsec())),
            Some(i128::from(metadata.mtime()) * 1_000_000_000 + i128::from(metadata.mtime_nsec())),
            Some(metadata),
        )
    };
    #[cfg(not(unix))]
    let (
        unix_mode,
        unix_file_type,
        unix_uid,
        unix_gid,
        unix_accessed_ns,
        unix_modified_ns,
        inspected,
    ) = (None, None, None, None, None, None, None);
    // Metadata the artifact cannot restore exactly. A POSIX ACL, a capability attribute or an
    // immutable/append-only inode flag changes authority or mutability without changing the mode,
    // so a record that carries one is not a supported output. Refused here, at capture, so the
    // record is ineligible instead of being restored with the extension silently dropped.
    #[cfg(unix)]
    {
        for (present, detail) in [
            (
                getxattr_present(path, "system.posix_acl_access"),
                "the output carries a POSIX access ACL",
            ),
            (
                capability_attribute_present(path),
                "the output carries security.capability",
            ),
            (
                inode_restriction_present(path, inspected.as_ref()),
                "the output carries an immutable or append-only inode flag",
            ),
        ] {
            let present = present.map_err(|detail| CacheError::OutputPrecondition {
                path: path.to_path_buf(),
                reason: detail,
            })?;
            if present {
                return Err(CacheError::OutputPrecondition {
                    path: path.to_path_buf(),
                    reason: format!("{detail}; this execution is not cacheable"),
                });
            }
        }
    }
    // A mode with no owner-read bit (for example `umask(0777)` followed by a 0666 creation)
    // cannot be read back after the process exits. The execution itself succeeded; only the
    // capture is impossible, so this is a typed refusal rather than a cache I/O failure that
    // aborts the user's command. The caller marks the record ineligible and re-executes later.
    let bytes = fs::read(path).map_err(|source| CacheError::OutputPrecondition {
        path: path.to_path_buf(),
        reason: format!(
            "the output cannot be read back for caching ({source}); this execution is not \
             cacheable"
        ),
    })?;
    let content = cache.put_bytes(&bytes)?;
    Ok(OutputArtifact {
        path: path.to_path_buf(),
        kind: OutputKind::File,
        content: Some(content),
        unix_mode,
        unix_file_type,
        permission,
        unix_uid,
        unix_gid,
        unix_accessed_ns,
        unix_modified_ns,
        artifact_version: OUTPUT_ARTIFACT_VERSION,
        allows_create,
    })
}

/// Rejects a version-2 artifact that does not carry the complete effect record that version
/// promises. `serde(default)` keeps older records readable, but a file artifact missing an owner
/// or timestamp must not be replayed as though that side effect never happened, and a deletion
/// must not carry content or metadata.
fn validate_artifact_shape(output: &OutputArtifact) -> Result<(), CacheError> {
    let reason = match output.kind {
        OutputKind::File => {
            if output.content.is_none() {
                Some("file artifact has no content hash".to_string())
            } else {
                #[cfg(unix)]
                {
                    if output.unix_mode.is_some_and(|mode| mode & !0o7777 != 0) {
                        return Err(CacheError::OutputPrecondition {
                            path: output.path.clone(),
                            reason: format!(
                                "artifact mode {:#o} has bits outside 07777",
                                output.unix_mode.unwrap_or_default()
                            ),
                        });
                    }
                    if output.artifact_version >= 3 && output.unix_file_type != Some(0o100000) {
                        return Err(CacheError::OutputPrecondition {
                            path: output.path.clone(),
                            reason: "version-3 file artifact is not a regular file type".into(),
                        });
                    }
                    let missing: Vec<&str> = [
                        (output.unix_mode.is_none(), "mode"),
                        (output.unix_uid.is_none(), "uid"),
                        (output.unix_gid.is_none(), "gid"),
                        (output.unix_accessed_ns.is_none(), "atime"),
                        (output.unix_modified_ns.is_none(), "mtime"),
                    ]
                    .into_iter()
                    .filter_map(|(absent, name)| absent.then_some(name))
                    .collect();
                    (!missing.is_empty()).then(|| {
                        format!(
                            "file artifact is missing required metadata: {}",
                            missing.join(", ")
                        )
                    })
                }
                #[cfg(not(unix))]
                {
                    None
                }
            }
        }
        OutputKind::Deleted => {
            if output.content.is_some()
                || output.unix_mode.is_some()
                || output.unix_file_type.is_some()
                || output.unix_uid.is_some()
                || output.unix_gid.is_some()
                || output.unix_accessed_ns.is_some()
                || output.unix_modified_ns.is_some()
            {
                Some("deletion artifact carries file content or metadata".to_string())
            } else {
                None
            }
        }
    };
    match reason {
        Some(reason) => Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason,
        }),
        None => Ok(()),
    }
}

/// Validate every destination and retain the metadata each validation inspected.
///
/// The retained state is the state the validation applied to, so no second sample can sit between
/// a successful validation and the snapshot the plan compares against.
fn validate_destinations(
    outputs: &[OutputArtifact],
) -> Result<Vec<ValidatedDestination>, CacheError> {
    let mut validated = Vec::with_capacity(outputs.len());
    for output in outputs {
        let metadata = validate_output_precondition(output)?;
        validate_destination_inspection(output, metadata.as_ref())?;
        validated.push(ValidatedDestination::from_validated(output, metadata));
    }
    Ok(validated)
}

/// Refuse a retained destination that is not the state the permission guards authorized.
///
/// The comparison is against the guard's own observation, not against the artifact's final mode:
/// a creation, a write pre-state and a metadata transition legitimately differ in the state reuse
/// is authorized against, so only the observed pre-state can be compared here.
fn verify_authorized_destinations(
    validated: &[ValidatedDestination],
    authorized: &[AuthorizedDestination],
) -> Result<(), CacheError> {
    if authorized.len() != validated.len() {
        return Err(CacheError::OutputPrecondition {
            path: PathBuf::new(),
            reason: "the permission authorization does not name every destination".into(),
        });
    }
    for (retained, authorized) in validated.iter().zip(authorized) {
        if retained.path != authorized.path {
            return Err(CacheError::OutputPrecondition {
                path: retained.path.clone(),
                reason: "the permission authorization names another destination".into(),
            });
        }
        if retained.state != authorized.state {
            return Err(CacheError::OutputPrecondition {
                path: retained.path.clone(),
                reason: format!(
                    "the destination's permission state changed after the permission guards \
                     authorized reuse and before the restore validated it (authorized {}, \
                     now {}); retracing",
                    describe_destination_state(authorized.state),
                    describe_destination_state(retained.state)
                ),
            });
        }
    }
    Ok(())
}

fn describe_destination_state(state: Option<DestinationState>) -> String {
    match state {
        Some(state) => format!(
            "{:04o} uid {} gid {} inode {}:{}, {} link(s)",
            state.mode, state.uid, state.gid, state.device, state.inode, state.nlink
        ),
        None => "absent".to_owned(),
    }
}

/// Validate one destination and return the metadata this validation inspected.
///
/// The returned value is the state the checks below actually applied to, and the caller retains it
/// as the authorized pre-state. It is deliberately not re-read afterwards: a second sample would
/// let a `chmod` between a successful validation and the snapshot become the baseline the restore
/// compares against, without ever having been validated.
///
/// Correctness invariant: an existing file destination is a single-link regular file, and the
/// write-only open that confirms the traced open would still succeed returns **that same inode**
/// without waiting on a non-regular replacement. `lstat` alone cannot bind the name to the inode
/// the open receives, so the opened descriptor is checked against the inspected metadata.
fn validate_output_precondition(
    output: &OutputArtifact,
) -> Result<Option<fs::Metadata>, CacheError> {
    let parent = output
        .path
        .parent()
        .ok_or_else(|| CacheError::InvalidOutputPath(output.path.clone()))?;
    validate_output_parent(output, parent)?;
    if output.kind == OutputKind::Deleted {
        // The traced run removed this path. Re-creating that state is only safe while
        // the path is still absent, or is still a single-link regular file, so a path
        // replaced by a directory or a symlink after tracing fails closed instead of
        // being unlinked.
        return match fs::symlink_metadata(&output.path) {
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
            Err(source) => Err(io_error(&output.path, source)),
            Ok(metadata) if metadata.file_type().is_file() && link_count(&metadata) == 1 => {
                Ok(Some(metadata))
            }
            Ok(_) => Err(CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: "the path to delete is no longer the regular file the traced run removed"
                    .into(),
            }),
        };
    }
    let metadata = match fs::symlink_metadata(&output.path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == io::ErrorKind::NotFound && output.allows_create => {
            return Ok(None)
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => {
            return Err(CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: "the original writable open required an existing file".into(),
            })
        }
        Err(source) => return Err(io_error(&output.path, source)),
    };
    if !metadata.file_type().is_file() {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "the current output is not a regular file".into(),
        });
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if metadata.nlink() != 1 {
            return Err(CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: "the current output has multiple hard links".into(),
            });
        }
    }
    // Test hook: swaps the destination after `lstat` and before the writable open. Unset in
    // production. The open must not wait on a non-regular replacement, and its descriptor must be
    // the regular file `lstat` inspected.
    fault::after_lstat_before_open(&output.path);
    let descriptor = {
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            fs::OpenOptions::new()
                .write(true)
                .custom_flags(libc::O_NONBLOCK)
                .open(&output.path)
        }
        #[cfg(not(unix))]
        {
            fs::OpenOptions::new().write(true).open(&output.path)
        }
    }
    .map_err(|error| CacheError::OutputPrecondition {
        path: output.path.clone(),
        reason: format!("the original writable open would fail: {error}"),
    })?;
    let opened = descriptor
        .metadata()
        .map_err(|error| CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: format!("the opened destination could not be inspected: {error}"),
        })?;
    drop(descriptor);
    if !opened.file_type().is_file()
        || link_count(&opened) != 1
        || file_identity(&opened) != file_identity(&metadata)
    {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "the writable open did not return the single-link regular file the \
                     validation inspected"
                .into(),
        });
    }
    // Test hook: changes the destination after its metadata was inspected and validated, before the
    // caller retains it. Unset in production.
    fault::after_validation_sample(&output.path);
    Ok(Some(metadata))
}

enum StagedOutput {
    /// New content, fully written and synced in the destination directory.
    Content(NamedTempFile),
    /// The cached result is that the path does not exist.
    Absence,
}

enum AppliedOutput {
    /// The destination did not exist before this restoration.
    Created(PathBuf),
    /// The destination existed; `backup` holds a hard link to its previous state.
    Replaced(PathBuf, PathBuf),
}

impl AppliedOutput {
    fn path(&self) -> &Path {
        match self {
            Self::Created(path) | Self::Replaced(path, _) => path,
        }
    }
}

fn sync_dir(path: &Path) -> Result<(), CacheError> {
    let dir = File::open(path).map_err(|source| io_error(path, source))?;
    dir.sync_all().map_err(|source| io_error(path, source))?;
    Ok(())
}

fn parse_restore_intent_pid(name: &str) -> Option<u32> {
    let rest = name.strip_prefix(RESTORE_INTENT_PREFIX)?;
    let pid = rest.strip_suffix(RESTORE_INTENT_SUFFIX)?;
    pid.parse().ok()
}

fn process_is_alive(pid: u32) -> bool {
    if pid == 0 {
        return false;
    }
    // V1 is Linux-only; /proc/<pid> avoids a libc production dependency in this crate.
    Path::new(&format!("/proc/{pid}")).exists()
}

/// Field 22 of `/proc/<pid>/stat`: clock ticks after boot when the process started.
fn process_starttime(pid: u32) -> Option<u64> {
    let stat = fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
    // `comm` may contain spaces and parentheses; fields after the final `)` are stable.
    let close = stat.rfind(')')?;
    let mut fields = stat[close + 1..].split_whitespace();
    // After `)`: state(3) … starttime(22) → skip 19 tokens, take the 20th.
    for _ in 0..19 {
        fields.next()?;
    }
    fields.next()?.parse().ok()
}

/// An intent is interrupted when its writer is gone **or** the PID was reused
/// (starttime mismatch / missing). Live same-starttime writers are in-progress restores.
fn restore_intent_is_interrupted(path: &Path, pid: u32) -> bool {
    let Ok(bytes) = fs::read(path) else {
        return false;
    };
    let Ok(intent) = serde_json::from_slice::<RestoreIntent>(&bytes) else {
        // Unreadable marker: fail closed.
        return true;
    };
    if intent.pid != pid || intent.starttime == 0 {
        return true;
    }
    if !process_is_alive(pid) {
        return true;
    }
    match process_starttime(pid) {
        Some(starttime) => starttime != intent.starttime,
        None => true,
    }
}

/// Whether `name` is a marker whose payload this build cannot validate.
///
/// Schema 1 names bare backup paths; schema 2 names directories and link identities but no
/// namespace ownership token. Neither can prove that a path belongs to the writer, so recovery
/// consumes the marker and acts on nothing in it.
fn is_unverifiable_restore_intent_name(name: &str) -> bool {
    [LEGACY_RESTORE_INTENT_PREFIX, PREVIOUS_RESTORE_INTENT_PREFIX]
        .iter()
        .filter_map(|prefix| name.strip_prefix(prefix))
        .filter_map(|rest| rest.strip_suffix(RESTORE_INTENT_SUFFIX))
        .any(|pid| pid.parse::<u32>().is_ok())
}

fn dead_restore_intents_present(root: &Path) -> bool {
    let Ok(entries) = fs::read_dir(root) else {
        return false;
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let Some(name) = name.to_str() else {
            continue;
        };
        // A schema-1 marker cannot be validated, so it is always treated as an interruption: the
        // caller refuses one HIT, retraces, and the marker is consumed. Fail closed, never guess.
        if is_unverifiable_restore_intent_name(name) {
            return true;
        }
        let Some(pid) = parse_restore_intent_pid(name) else {
            continue;
        };
        if restore_intent_is_interrupted(&entry.path(), pid) {
            return true;
        }
    }
    false
}

fn clear_dead_restore_intents(root: &Path) {
    let Ok(entries) = fs::read_dir(root) else {
        return;
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let Some(name) = name.to_str() else {
            continue;
        };
        if is_unverifiable_restore_intent_name(name) {
            // A schema-1 marker (unreleased alpha development build) records bare backup paths, and
            // a schema-2 marker records no per-namespace ownership token: in neither case can
            // anything be proven to be this transaction's link or directory. Consume the marker and
            // delete nothing. A stale link it left behind is reported by the next restoration as a
            // refused multi-linked destination rather than being guessed away.
            let _ = fs::remove_file(entry.path());
            continue;
        }
        let Some(pid) = parse_restore_intent_pid(name) else {
            continue;
        };
        if !restore_intent_is_interrupted(&entry.path(), pid) {
            continue;
        }
        // The writer is gone, so the links it recorded can never be rolled back or cleaned
        // up by it. Leaving them behind would keep every destination multi-linked and
        // therefore unrestorable; the caller is about to retrace, which rewrites them.
        if let Ok(bytes) = fs::read(entry.path()) {
            if let Ok(intent) = serde_json::from_slice::<RestoreIntent>(&bytes) {
                if intent.version == RESTORE_INTENT_VERSION {
                    for backup in &intent.backups {
                        remove_recorded_backup(&intent, backup);
                    }
                    for namespace in &intent.backup_directories {
                        // Only a directory whose recorded token proves this transaction created it,
                        // and that holds nothing but that token, can be removed here.
                        remove_owned_backup_namespace(&intent, namespace);
                    }
                }
            }
        }
        let _ = fs::remove_file(entry.path());
    }
}

/// Fsync each distinct parent directory that holds staged temps / destinations.
fn sync_staged_parents(outputs: &[OutputArtifact]) -> Result<(), CacheError> {
    let mut parents = BTreeSet::new();
    for output in outputs {
        if let Some(parent) = output.path.parent() {
            parents.insert(parent.to_path_buf());
        }
    }
    for parent in parents {
        sync_dir(&parent)?;
    }
    Ok(())
}

/// Applies one prepared output mutation, returning `None` when there is nothing to undo.
fn apply_output(
    output: &OutputArtifact,
    staged: StagedOutput,
    backup: Option<PathBuf>,
) -> Result<Option<AppliedOutput>, CacheError> {
    match (staged, backup) {
        (StagedOutput::Content(temporary), backup) => {
            // rename(2) replaces the directory entry itself, so a symlink substituted
            // between validation and this call is replaced rather than followed.
            temporary
                .persist(&output.path)
                .map_err(|error| io_error(&output.path, error.error))?;
            Ok(Some(match backup {
                Some(backup) => AppliedOutput::Replaced(output.path.clone(), backup),
                None => AppliedOutput::Created(output.path.clone()),
            }))
        }
        (StagedOutput::Absence, None) => match fs::remove_file(&output.path) {
            Ok(()) => Ok(None),
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
            Err(source) => Err(io_error(&output.path, source)),
        },
        (StagedOutput::Absence, Some(backup)) => {
            fs::remove_file(&output.path).map_err(|source| io_error(&output.path, source))?;
            Ok(Some(AppliedOutput::Replaced(output.path.clone(), backup)))
        }
    }
}

/// The permission state a destination carried when the restore validated it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct DestinationState {
    device: u64,
    inode: u64,
    mode: u32,
    uid: u32,
    gid: u32,
    nlink: u64,
}

/// A destination state that the production permission guards authorized.
///
/// Carried from the guard pass into the restore so the retained snapshot can be checked against
/// the state reuse was actually granted for. The fields are the observed pre-state only; the
/// artifact's final metadata is not the authorization.
#[derive(Clone, Debug)]
pub struct AuthorizedDestination {
    path: PathBuf,
    state: Option<DestinationState>,
}

impl AuthorizedDestination {
    /// The state a permission guard observed and admitted.
    #[allow(clippy::too_many_arguments)]
    pub fn observed(
        path: PathBuf,
        device: u64,
        inode: u64,
        mode: u32,
        uid: u32,
        gid: u32,
        nlink: u64,
    ) -> Self {
        Self {
            path,
            state: Some(DestinationState {
                device,
                inode,
                mode,
                uid,
                gid,
                nlink,
            }),
        }
    }

    /// The guard observed the path absent.
    pub fn absent(path: PathBuf) -> Self {
        Self { path, state: None }
    }
}

/// One destination as the validation boundary observed it.
///
/// The restore validates the outputs, stages their contents, synchronizes the staged parents and
/// only then plans the backup, and namespace collision handling re-plans the whole set. Each later
/// read is compared with this capture, so a permission change in that window is a refusal rather
/// than a new baseline the record was never authorized against. This binds the plan to the
/// validation boundary; it is not a filesystem atomicity guarantee against a writer that acts
/// after the comparison.
#[derive(Clone, Debug)]
struct ValidatedDestination {
    path: PathBuf,
    /// `None` when the validation confirmed the path is absent.
    state: Option<DestinationState>,
}

impl ValidatedDestination {
    /// Retain the state validation actually inspected.
    ///
    /// The caller passes the metadata the validation returned, so the snapshot is the state the
    /// authorization applied to. Re-sampling here would let a change between a successful
    /// validation and the snapshot become the authorized pre-state without being validated.
    fn from_validated(output: &OutputArtifact, metadata: Option<fs::Metadata>) -> Self {
        Self {
            path: output.path.clone(),
            state: metadata.as_ref().map(destination_state),
        }
    }

    /// Test helper: the validated state of one output, taken through the validation itself.
    #[cfg(test)]
    fn capture(output: &OutputArtifact) -> Result<Self, CacheError> {
        let metadata = validate_output_precondition(output)?;
        Ok(Self::from_validated(output, metadata))
    }

    /// Refuses a live destination that is no longer the state this restore validated.
    fn check(&self, live: Option<&fs::Metadata>) -> Result<(), CacheError> {
        match (self.state, live) {
            (None, None) => Ok(()),
            (None, Some(_)) => Err(CacheError::OutputPrecondition {
                path: self.path.clone(),
                reason: "the destination appeared after it was validated as absent and before it \
                         was backed up"
                    .into(),
            }),
            (Some(validated), None) => Err(CacheError::OutputPrecondition {
                path: self.path.clone(),
                reason: format!(
                    "the destination validated as inode {}:{} was removed before it was backed up",
                    validated.device, validated.inode
                ),
            }),
            (Some(validated), Some(metadata)) => {
                let live = destination_state(metadata);
                if (live.device, live.inode) != (validated.device, validated.inode) {
                    return Err(CacheError::OutputPrecondition {
                        path: self.path.clone(),
                        reason: format!(
                            "the destination no longer names the inode this restore validated ({}:{})",
                            validated.device, validated.inode
                        ),
                    });
                }
                if live != validated {
                    return Err(CacheError::OutputPrecondition {
                        path: self.path.clone(),
                        reason: format!(
                            "the destination's permission state changed after it was validated and \
                             before it was backed up (validated {:04o} {}:{}, now {:04o} {}:{})",
                            validated.mode, validated.uid, validated.gid, live.mode, live.uid, live.gid
                        ),
                    });
                }
                Ok(())
            }
        }
    }
}

fn destination_state(metadata: &fs::Metadata) -> DestinationState {
    let (device, inode) = file_identity(metadata);
    #[cfg(unix)]
    let (mode, uid, gid) = {
        use std::os::unix::fs::MetadataExt;
        (metadata.mode() & 0o7777, metadata.uid(), metadata.gid())
    };
    #[cfg(not(unix))]
    let (mode, uid, gid) = (0, 0, 0);
    DestinationState {
        device,
        inode,
        mode,
        uid,
        gid,
        nlink: link_count(metadata),
    }
}

/// The private rollback namespace a restore is about to create.
///
/// One directory per distinct destination parent, holding one hard link per destination that
/// existed at planning time. The directory, not the link name, is the ownership boundary: it is
/// created exclusively, so a path inside it cannot already be an unrelated file.
struct BackupPlan {
    namespaces: Vec<BackupNamespace>,
    backups: Vec<Option<RestoreBackup>>,
    sequence: u64,
}

impl BackupPlan {
    fn plan(
        outputs: &[OutputArtifact],
        validated: &[ValidatedDestination],
    ) -> Result<Self, CacheError> {
        Self::plan_with_sequence(outputs, validated, fault::backup_sequence())
    }

    fn plan_with_sequence(
        outputs: &[OutputArtifact],
        validated: &[ValidatedDestination],
        sequence: u64,
    ) -> Result<Self, CacheError> {
        let mut plan = Self {
            namespaces: Vec::new(),
            backups: Vec::with_capacity(outputs.len()),
            sequence,
        };
        for (index, output) in outputs.iter().enumerate() {
            let validated = validated
                .get(index)
                .ok_or_else(|| CacheError::OutputPrecondition {
                    path: output.path.clone(),
                    reason: "the backup plan has no validated destination for this output".into(),
                })?;
            if validated.path != output.path {
                return Err(CacheError::OutputPrecondition {
                    path: output.path.clone(),
                    reason: "the validated destination list does not match the output list".into(),
                });
            }
            // The live metadata is read only to be compared with the validation boundary. The state
            // the plan keeps is the validated state, so a later sampling cannot become the
            // authorization baseline.
            let metadata = match fs::symlink_metadata(&output.path) {
                Ok(metadata) => Some(metadata),
                Err(error) if error.kind() == io::ErrorKind::NotFound => None,
                Err(source) => return Err(io_error(&output.path, source)),
            };
            validated.check(metadata.as_ref())?;
            let Some(state) = validated.state else {
                plan.backups.push(None);
                continue;
            };
            let parent = output
                .path
                .parent()
                .ok_or_else(|| CacheError::InvalidOutputPath(output.path.clone()))?;
            let namespace = match plan
                .namespaces
                .iter()
                .find(|namespace| namespace.path.parent() == Some(parent))
            {
                Some(namespace) => namespace.clone(),
                None => {
                    let path = backup_directory_for(parent, sequence);
                    // The token is generated before the directory exists so the durable intent can
                    // name it first: recovery may only remove a directory whose token file holds
                    // exactly this value.
                    let token = namespace_token().map_err(|source| io_error(&path, source))?;
                    let namespace = BackupNamespace { path, token };
                    plan.namespaces.push(namespace.clone());
                    namespace
                }
            };
            plan.backups.push(Some(RestoreBackup {
                path: namespace.path.join(index.to_string()),
                device: state.device,
                inode: state.inode,
                mode: state.mode,
                uid: state.uid,
                gid: state.gid,
            }));
        }
        Ok(plan)
    }

    /// Re-names the whole namespace with `sequence`, before any link exists.
    ///
    /// Resequencing re-plans the whole set, so it takes the same validation capture: a destination
    /// whose permission state changed since the validation is refused here too, instead of being
    /// sampled a second time and adopted.
    fn resequence(
        &mut self,
        outputs: &[OutputArtifact],
        validated: &[ValidatedDestination],
        sequence: u64,
    ) -> Result<(), CacheError> {
        *self = Self::plan_with_sequence(outputs, validated, sequence)?;
        Ok(())
    }
}

#[cfg(unix)]
fn nanos(seconds: i64, nanoseconds: i64) -> i128 {
    i128::from(seconds) * 1_000_000_000 + i128::from(nanoseconds)
}

/// The timestamps the record owns, converted once for both the restore and the elision.
fn recorded_file_times(output: &OutputArtifact) -> Result<Option<fs::FileTimes>, CacheError> {
    let (Some(accessed), Some(modified)) = (output.unix_accessed_ns, output.unix_modified_ns)
    else {
        return Ok(None);
    };
    let seconds = |value: i128| u64::try_from(value).map(std::time::Duration::from_nanos);
    let (Ok(accessed), Ok(modified)) = (seconds(accessed), seconds(modified)) else {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "recorded timestamp is before the Unix epoch".into(),
        });
    };
    let accessed = std::time::UNIX_EPOCH.checked_add(accessed).ok_or_else(|| {
        CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "recorded access time is out of range".into(),
        }
    })?;
    let modified = std::time::UNIX_EPOCH.checked_add(modified).ok_or_else(|| {
        CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "recorded modification time is out of range".into(),
        }
    })?;
    Ok(Some(
        fs::FileTimes::new()
            .set_accessed(accessed)
            .set_modified(modified),
    ))
}

/// Opens a destination for the comparison without following a symlink and without waiting. The
/// descriptor is kept for the digest and for the timestamps, so every step of an elision names one
/// file description.
///
/// `O_NONBLOCK` is what makes a destination swapped for a FIFO after `validate_output_precondition`
/// a refusal instead of a wait: `open(O_RDONLY)` on a FIFO blocks until a writer opens it, and the
/// validation `lstat` cannot bind the name to the inode this open receives. With the flag the open
/// returns at once, and the `fstat` in [`compare_open_destination`] refuses the FIFO as not a
/// regular file. It does not change how a regular file is opened or read.
fn open_destination(path: &Path) -> io::Result<File> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        fs::OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
            .open(path)
    }
    #[cfg(not(unix))]
    {
        File::open(path)
    }
}

/// The recorded post-state the comparison needs, gathered so that the descriptor probe is handed
/// the state and the file description and nothing else. It carries no path on purpose.
#[cfg(unix)]
struct RecordedPostState {
    content: Hash,
    mode: u32,
    file_type: u32,
    uid: u32,
    gid: u32,
    modified: i128,
    recorded_size: u64,
}

/// Compares one **already open** destination with the recorded post-state.
///
/// It takes the file description, not a path: every field is read from that description and the
/// digest is read from it, so a name replaced after the open cannot make a different file look like
/// the record. Binding the name to this inode is the elision's last step
/// ([`apply_elided_post_state`]); a name that was swapped fails there.
#[cfg(unix)]
fn compare_open_destination(state: &RecordedPostState, descriptor: File) -> PostStateComparison {
    use std::os::unix::fs::MetadataExt;
    let metadata = match descriptor.metadata() {
        Ok(metadata) => metadata,
        Err(_) => return PostStateComparison::NotApplicable,
    };
    if post_state_mismatch(
        state.mode,
        state.file_type,
        state.uid,
        state.gid,
        state.recorded_size,
        &metadata,
    )
    .is_some()
    {
        return PostStateComparison::NotApplicable;
    }
    if nanos(metadata.mtime(), metadata.mtime_nsec()) != state.modified {
        return PostStateComparison::NotApplicable;
    }
    // The timestamps this destination had before the read below moved its access time, kept so a
    // failed fallback can put them back. A destination whose previous timestamps cannot be
    // represented is not one this elision may touch.
    let previous = (
        nanos(metadata.atime(), metadata.atime_nsec()),
        nanos(metadata.mtime(), metadata.mtime_nsec()),
    );
    if file_times_from_nanos(previous.0, previous.1).is_none() {
        return PostStateComparison::NotApplicable;
    }
    // Content, by digest over a full read of the same descriptor and bounded by the recorded size.
    // Nothing cheaper is sound: the record has no size field to prefilter on (the CAS length is the
    // substitute), and `(size, mtime)` alone cannot see a same-size rewrite with a preserved mtime.
    match hash_descriptor(&descriptor, state.recorded_size) {
        Ok(actual) if actual == state.content => PostStateComparison::Identical {
            descriptor,
            previous,
            recorded_size: state.recorded_size,
        },
        Ok(_) => PostStateComparison::Differs,
        Err(_) => PostStateComparison::NotApplicable,
    }
}

/// The fields a `stat` of the destination can settle, against the recorded post-state. `None`
/// means the destination carries all of them. Timestamps are not part of this list: the access
/// time is deliberately not compared, and the modification time is compared by the caller, which
/// is also where it is re-applied and re-checked.
#[cfg(unix)]
fn post_state_mismatch(
    expected_mode: u32,
    expected_type: u32,
    expected_uid: u32,
    expected_gid: u32,
    recorded_size: u64,
    metadata: &fs::Metadata,
) -> Option<String> {
    use std::os::unix::fs::MetadataExt;
    let actual_type = metadata.mode() & 0o170000;
    if !metadata.file_type().is_file() || actual_type != expected_type || actual_type != 0o100000 {
        return Some("not a regular file of the recorded type".into());
    }
    if metadata.mode() & 0o7777 != expected_mode {
        return Some(format!(
            "permission bits {:#o} are not the recorded {:#o}",
            metadata.mode() & 0o7777,
            expected_mode
        ));
    }
    if metadata.uid() != expected_uid {
        return Some(format!(
            "owner {} is not the recorded {expected_uid}",
            metadata.uid()
        ));
    }
    if metadata.gid() != expected_gid {
        return Some(format!(
            "group {} is not the recorded {expected_gid}",
            metadata.gid()
        ));
    }
    if metadata.nlink() != 1 {
        return Some(format!("link count {} is not 1", metadata.nlink()));
    }
    if metadata.len() != recorded_size {
        return Some(format!(
            "size {} is not the recorded {recorded_size}",
            metadata.len()
        ));
    }
    // A restore publishes the artifact written densely into a fresh inode. A sparse or preallocated
    // destination would publish a different `st_blocks`, which a guarded `stat` compares, so it is
    // materialized instead. The expectation is the allocation this filesystem makes for these bytes
    // written densely: `size` rounded up to the destination's own block size.
    let block_size = metadata.blksize();
    let dense_blocks = if block_size == 0 {
        None
    } else {
        Some(
            recorded_size
                .div_ceil(block_size)
                .saturating_mul(block_size)
                / 512,
        )
    };
    if Some(metadata.blocks()) != dense_blocks {
        return Some(format!(
            "block allocation {} is not the dense {dense_blocks:?}",
            metadata.blocks()
        ));
    }
    None
}

/// The whole content of the destination, by BLAKE3, read through the descriptor that was already
/// `fstat`ed. The comparison read is the only sound content test, and it is bounded by the recorded
/// size taken from the CAS object: a destination that grows during the read is refused rather than
/// hashed.
fn hash_descriptor(file: &File, limit: u64) -> std::io::Result<Hash> {
    let mut reader = file;
    let mut hasher = blake3::Hasher::new();
    let mut buffer = [0_u8; 64 * 1024];
    let mut total = 0_u64;
    loop {
        let read = reader.read(&mut buffer)?;
        if read == 0 {
            break;
        }
        total = total.saturating_add(u64::try_from(read).unwrap_or(u64::MAX));
        if total > limit {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "the destination grew past its recorded size during the comparison read",
            ));
        }
        hasher.update(&buffer[..read]);
    }
    Ok(Hash::from(hasher.finalize()))
}

/// `(atime, mtime)` as `FileTimes`, or `None` when a value is outside the range the type can
/// represent. A destination whose previous timestamps cannot be put back is not one this elision
/// may touch.
fn file_times_from_nanos(accessed: i128, modified: i128) -> Option<fs::FileTimes> {
    let seconds = |value: i128| u64::try_from(value).ok().map(Duration::from_nanos);
    let accessed = UNIX_EPOCH.checked_add(seconds(accessed)?)?;
    let modified = UNIX_EPOCH.checked_add(seconds(modified)?)?;
    Some(
        fs::FileTimes::new()
            .set_accessed(accessed)
            .set_modified(modified),
    )
}

/// Re-applies the timestamps the record owns to a destination whose content already matches, then
/// confirms on the same descriptor that the recorded post-state is what the name now resolves to.
///
/// `set_times` also advances `ctime`, exactly as the restore's rename does. Both paths therefore
/// leave a `ctime` that no record can name: the artifact stores none, and `ctime` cannot be set.
/// The access time is re-applied unconditionally, because the comparison read itself moved it.
///
/// This is the second half of one elision: it changes no content and creates no backup link and no
/// intent entry, because the descriptor it runs on is the one the digest was read from.
fn apply_elided_post_state(candidate: &ElisionCandidate<'_>) -> Result<(), CacheError> {
    let output = candidate.output;
    let times = recorded_file_times(output)?.ok_or_else(|| CacheError::OutputPrecondition {
        path: output.path.clone(),
        reason: "file artifact has no recorded timestamps to re-apply".into(),
    })?;
    candidate
        .descriptor
        .set_times(times)
        .map_err(|source| io_error(&output.path, source))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        // `fstat` of the same file description the digest was read from and `set_times` just
        // changed. A writer that replaced the name cannot appear here, and neither can a same-size
        // write that landed before the `set_times` above: it has just written the recorded `mtime`
        // over that write's, so what this `fstat` can report is a change of size, type, mode, owner
        // or link count. A same-size write that lands after it is never read again; the exposure is
        // the writer's open descriptor, not this read, and it lasts while the writer holds that
        // inode (README §2). No check here closes it; the default path does, by publishing a new
        // inode.
        let metadata = candidate
            .descriptor
            .metadata()
            .map_err(|source| io_error(&output.path, source))?;
        verify_elided_timestamps(output, &metadata)?;
        let (
            Some(expected_mode),
            Some(expected_type),
            Some(expected_uid),
            Some(expected_gid),
            Some(expected_modified),
        ) = (
            output.unix_mode,
            output.unix_file_type,
            output.unix_uid,
            output.unix_gid,
            output.unix_modified_ns,
        )
        else {
            return Err(CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: "file artifact lost a required metadata field after the comparison".into(),
            });
        };
        if nanos(metadata.mtime(), metadata.mtime_nsec()) != expected_modified {
            return Err(CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: "the elided output's modification time moved while the timestamps were \
                         re-applied"
                    .into(),
            });
        }
        if let Some(reason) = post_state_mismatch(
            expected_mode,
            expected_type,
            expected_uid,
            expected_gid,
            candidate.recorded_size,
            &metadata,
        ) {
            return Err(CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: format!(
                    "the elided output is no longer in the recorded post-state: {reason}"
                ),
            });
        }
        // The name must still resolve to the inode this descriptor names, and carry no ACL, no
        // capability and no immutable/append-only flag, exactly as a published restore must.
        verify_published_metadata(output, Some(file_identity(&metadata)), None)
    }
    #[cfg(not(unix))]
    {
        let _ = candidate;
        Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "the restore elision is implemented on Unix only".into(),
        })
    }
}

/// The elided file must now carry exactly the recorded access and modification times, read from the
/// descriptor the elision changed.
#[cfg(unix)]
fn verify_elided_timestamps(
    output: &OutputArtifact,
    metadata: &fs::Metadata,
) -> Result<(), CacheError> {
    use std::os::unix::fs::MetadataExt;
    let accessed = nanos(metadata.atime(), metadata.atime_nsec());
    let modified = nanos(metadata.mtime(), metadata.mtime_nsec());
    if Some(accessed) != output.unix_accessed_ns || Some(modified) != output.unix_modified_ns {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: format!(
                "the elided output's timestamps ({accessed}, {modified}) are not the recorded ones"
            ),
        });
    }
    Ok(())
}

/// Puts back the `(atime, mtime)` a candidate had before the comparison read and the elision moved
/// them, through the descriptor the comparison read, so a put-back cannot land on a foreign inode.
/// Returns the first failure: the caller then reports that the workspace may keep re-applied
/// timestamps instead of claiming a rollback it did not get.
fn roll_back_elided_times(candidates: &[ElisionCandidate<'_>]) -> Option<CacheError> {
    let mut failure = None;
    for candidate in candidates {
        let Some(times) = file_times_from_nanos(candidate.previous.0, candidate.previous.1) else {
            failure.get_or_insert_with(|| CacheError::OutputPrecondition {
                path: candidate.output.path.clone(),
                reason: "the destination's pre-hit timestamps cannot be represented".into(),
            });
            continue;
        };
        if let Err(source) = candidate.descriptor.set_times(times) {
            failure.get_or_insert_with(|| io_error(&candidate.output.path, source));
        }
    }
    failure
}

/// The elision failed and so did the full restore that replaced it. Both are named, and so is the
/// state of the put-back, so the caller's error does not claim a workspace state that may not hold.
fn elision_fallback_failure(
    path: &Path,
    elision: &CacheError,
    fallback: &CacheError,
    rollback: Option<&CacheError>,
) -> CacheError {
    let mut reason = format!(
        "the elided restore of this output failed ({elision}) and the full restore that replaced it \
         also failed ({fallback})"
    );
    match rollback {
        Some(rollback) => reason.push_str(&format!(
            "; the timestamps of the outputs already elided could not all be put back ({rollback}), \
             so the workspace may keep re-applied timestamps"
        )),
        None => reason.push_str("; the timestamps of every output already elided were put back"),
    }
    // The error keeps the class the fallback failed with. A fallback that only refused a
    // destination stays an `OutputPrecondition`, which `tracejit-core` retraces exactly as it does
    // on the default path; anything else becomes `RestorationRollback`, which core treats as fatal.
    // Reporting a failed rollback as a precondition would let a hit be retraced over a workspace a
    // restore may have left half written.
    //
    // The path must be the one the *fallback* refused, not `path`, the elided output whose
    // `apply_elided_post_state` failed. Core decides fatality from this path: a refused precondition
    // is retraced unless some recorded output with that path has `content.is_none()`, and a refused
    // recorded deletion stays fatal (`crates/tracejit-core/src/lib.rs:829-843`, merged rule: "a
    // refused deletion stays fatal", `docs/FINAL_CORRECTNESS_CONTRACT.md:187`). Naming the elided
    // output here would turn a refused deletion into a retrace of the substituted path. The
    // fallback's own reason is already in `reason` above, so only the path changes.
    match fallback {
        CacheError::OutputPrecondition { path: refused, .. } => CacheError::OutputPrecondition {
            path: refused.clone(),
            reason,
        },
        _ => CacheError::RestorationRollback {
            reason: format!("{}: {reason}", path.display()),
        },
    }
}

/// A restore failed after the elision moved a destination's timestamps. A failed put-back is
/// appended to the reason, never dropped. An `OutputPrecondition` stays one, so a hit core would
/// retrace is still retraced; every other error becomes `RestorationRollback`, which core treats as
/// fatal, exactly as it treats the error it replaces. That is a change of variant, not of retrace
/// class: the path and source a `CacheError::Io` carried now appear only in the reason text.
fn with_rollback_note(error: CacheError, rollback: Option<CacheError>) -> CacheError {
    match rollback {
        None => error,
        Some(rollback) => match error {
            CacheError::OutputPrecondition { path, reason } => CacheError::OutputPrecondition {
                path,
                reason: format!(
                    "{reason}; the timestamps of the outputs already elided could not all be put \
                     back ({rollback})"
                ),
            },
            error => CacheError::RestorationRollback {
                reason: format!(
                    "{error}; the timestamps of the outputs already elided could not all be put \
                     back ({rollback})"
                ),
            },
        },
    }
}

fn file_identity(metadata: &fs::Metadata) -> (u64, u64) {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        (metadata.dev(), metadata.ino())
    }
    #[cfg(not(unix))]
    {
        let _ = metadata;
        (0, 0)
    }
}

/// Creates a private backup directory. Exclusively: fails if the name is taken.
fn create_private_directory(path: &Path) -> io::Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        fs::DirBuilder::new().mode(0o700).create(path)
    }
    #[cfg(not(unix))]
    {
        fs::create_dir(path)
    }
}

/// Reads the ownership token written inside a private backup directory.
fn read_backup_ownership_token(directory: &Path) -> Option<String> {
    let bytes = fs::read(directory.join(BACKUP_OWNERSHIP_FILE)).ok()?;
    let token = String::from_utf8(bytes).ok()?;
    let token = token.trim_end_matches('\n').to_string();
    is_well_formed_token(&token).then_some(token)
}

/// Whether `token` has the shape this build generates (128 bits, lower-case hex).
fn is_well_formed_token(token: &str) -> bool {
    token.len() == BACKUP_OWNERSHIP_TOKEN_BYTES * 2
        && token
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}

/// Generates one namespace ownership token from the kernel's random source.
///
/// `/dev/urandom` is the only source used: a guessable token would make the token check no stronger
/// than the name and mode checks it replaces, so a failure to read randomness fails the restore
/// instead of falling back to a value derived from the clock or the PID.
fn namespace_token() -> io::Result<String> {
    #[cfg(unix)]
    {
        use std::io::Read;
        let mut bytes = [0_u8; BACKUP_OWNERSHIP_TOKEN_BYTES];
        File::open("/dev/urandom")?.read_exact(&mut bytes)?;
        Ok(bytes.iter().map(|byte| format!("{byte:02x}")).collect())
    }
    #[cfg(not(unix))]
    {
        Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "no random source for a backup namespace token",
        ))
    }
}

/// Writes the ownership token into a freshly created private directory.
fn write_backup_ownership_token(directory: &Path, token: &str) -> io::Result<()> {
    let path = directory.join(BACKUP_OWNERSHIP_FILE);
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&path)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600))?;
    }
    file.write_all(token.as_bytes())?;
    file.write_all(b"\n")?;
    file.sync_all()
}

/// Creates one private directory and establishes its ownership token.
fn install_backup_namespace(namespace: &BackupNamespace) -> io::Result<()> {
    create_private_directory(&namespace.path)?;
    match write_backup_ownership_token(&namespace.path, &namespace.token) {
        Ok(()) => Ok(()),
        Err(error) => {
            let _ = fs::remove_dir(&namespace.path);
            Err(error)
        }
    }
}

/// Removes a directory this process just created itself (never one it merely found).
fn discard_backup_namespace(namespace: &BackupNamespace) {
    let _ = fs::remove_file(namespace.path.join(BACKUP_OWNERSHIP_FILE));
    let _ = fs::remove_dir(&namespace.path);
}

/// Creates every directory of the namespace, or reports the occupied name after undoing itself.
///
/// `Err(Some(path))` is a namespace collision (an entry already occupies the planned name) and is
/// retryable with a fresh sequence; `Err(None)` is an I/O failure that cannot be retried.
fn create_backup_namespaces(namespaces: &[BackupNamespace]) -> Result<(), Option<PathBuf>> {
    let mut created: Vec<&BackupNamespace> = Vec::new();
    for namespace in namespaces {
        match install_backup_namespace(namespace) {
            Ok(()) => created.push(namespace),
            Err(error) => {
                for namespace in created {
                    discard_backup_namespace(namespace);
                }
                return if error.kind() == io::ErrorKind::AlreadyExists {
                    Err(Some(namespace.path.clone()))
                } else {
                    Err(None)
                };
            }
        }
    }
    Ok(())
}

/// Removes every planned link, then every private directory that is now empty.
fn remove_backup_namespace(plan: &BackupPlan) {
    for backup in plan.backups.iter().flatten() {
        let _ = fs::remove_file(&backup.path);
    }
    remove_backup_directories(plan);
}

/// Removes every planned link and then every private directory, reporting the first failure.
///
/// [`remove_backup_namespace`] ignores errors because the caller is already reporting a fatal
/// rollback failure. The backup-link refusal path is different: it reports a *harmless* refusal, so
/// it must establish that the transaction was actually unwound. A link named by the plan but never
/// created is expected (write-ahead planning names links the failing iteration never reached) and is
/// not an error.
///
/// Every planned link is attempted, because each one is independently removable: stopping at the
/// first failure would leave a sibling destination multi-linked, and a link that survives keeps the
/// destination refused from then on. The first failure is retained for reporting. A private
/// directory that still holds a link keeps its ownership token (see [`remove_namespace_if_empty`]),
/// so the caller can leave the intent in place and recovery can still tell which links belong to
/// this transaction.
fn remove_backup_namespace_checked(plan: &BackupPlan) -> io::Result<()> {
    remove_backup_namespace_except(plan, &[])
}

/// Removes every planned link except the links `keep` names, then every private directory that is
/// now empty. Reports the first failure like [`remove_backup_namespace_checked`].
///
/// A kept link is the only copy of a destination whose rollback failed, so it is never unlinked.
/// Its directory keeps its ownership token and the caller keeps the restore intent, which together
/// let recovery name the surviving link.
fn remove_backup_namespace_except(plan: &BackupPlan, keep: &[PathBuf]) -> io::Result<()> {
    let mut first: Option<io::Error> = None;
    for backup in plan.backups.iter().flatten() {
        if keep.contains(&backup.path) {
            continue;
        }
        match fault::remove_planned_backup(&backup.path) {
            Ok(()) => {}
            Err(error) if error.kind() == io::ErrorKind::NotFound => {}
            Err(error) => {
                if first.is_none() {
                    first = Some(error);
                }
            }
        }
    }
    for namespace in &plan.namespaces {
        if let Err(error) = remove_namespace_if_empty(namespace) {
            if first.is_none() {
                first = Some(error);
            }
        }
    }
    match first {
        Some(error) => Err(error),
        None => Ok(()),
    }
}

/// Removes one private directory, but only when it holds nothing except its ownership token.
///
/// The token marks every link in the directory as transaction-owned. It is removed only when no
/// link is left, so an incomplete cleanup keeps both the surviving link and the name that proves
/// which transaction created it. A directory that is already gone is not an error.
fn remove_namespace_if_empty(namespace: &BackupNamespace) -> io::Result<()> {
    match namespace_holds_links(&namespace.path) {
        Ok(false) => {}
        Ok(true) => {
            return Err(io::Error::new(
                io::ErrorKind::DirectoryNotEmpty,
                format!("{} still holds a backup link", namespace.path.display()),
            ))
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(()),
        Err(error) => return Err(error),
    }
    match fs::remove_file(namespace.path.join(BACKUP_OWNERSHIP_FILE)) {
        Ok(()) => {}
        Err(error) if error.kind() == io::ErrorKind::NotFound => {}
        Err(error) => return Err(error),
    }
    match fs::remove_dir(&namespace.path) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(error),
    }
}

/// Whether a private namespace holds an entry other than its ownership token.
fn namespace_holds_links(namespace: &Path) -> io::Result<bool> {
    for entry in fs::read_dir(namespace)? {
        let entry = entry?;
        if entry.file_name() != std::ffi::OsStr::new(BACKUP_OWNERSHIP_FILE) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Removes the private directories that hold no link any more.
///
/// This runs only in the process that created them, from its in-memory plan. The ownership token is
/// consumed first; `remove_dir` then refuses a directory that still holds a link, so a backup whose
/// rollback failed keeps both the link and its directory — the link is the only copy of the
/// caller's previous bytes.
fn remove_backup_directories(plan: &BackupPlan) {
    for namespace in &plan.namespaces {
        discard_backup_namespace(namespace);
    }
}

/// What [`rollback_restoration`] did to the applied outputs.
struct RollbackOutcome {
    /// The original error, or one that also names every rollback failure.
    error: CacheError,
    /// True when every applied output returned to its pre-restore state.
    complete: bool,
    /// Backups whose rollback rename failed. Each is now the only copy of the previous bytes and
    /// must not be unlinked.
    kept_backups: Vec<PathBuf>,
}

/// Undoes the applied outputs in reverse order and reports the original error, an error that also
/// names every failure to roll back, and the backups that must survive.
fn rollback_restoration(applied: &[AppliedOutput], error: CacheError) -> RollbackOutcome {
    let mut failures = Vec::new();
    let mut kept_backups = Vec::new();
    for entry in applied.iter().rev() {
        let result = match entry {
            AppliedOutput::Created(path) => match fs::remove_file(path) {
                Ok(()) => Ok(()),
                Err(source) if source.kind() == io::ErrorKind::NotFound => Ok(()),
                Err(source) => Err(source),
            },
            AppliedOutput::Replaced(path, backup) => match fs::rename(backup, path) {
                Ok(()) => Ok(()),
                Err(source) => {
                    kept_backups.push(backup.clone());
                    Err(source)
                }
            },
        };
        if let Err(source) = result {
            failures.push(format!("{}: {source}", entry.path().display()));
        }
    }
    let complete = failures.is_empty();
    let error = if complete {
        error
    } else {
        CacheError::RestorationRollback {
            reason: format!("{error}; rollback also failed for {}", failures.join("; ")),
        }
    };
    RollbackOutcome {
        error,
        complete,
        kept_backups,
    }
}

/// Rolls back the applied outputs and releases every backup the failed restore no longer needs.
///
/// Returns the error to report and whether the transaction was fully unwound. A backup whose
/// rollback failed is kept, and any cleanup failure is reported as `RestorationRollback` so the
/// caller keeps the restore intent alongside the surviving link.
fn unwind_failed_restore(
    plan: &BackupPlan,
    applied: &[AppliedOutput],
    error: CacheError,
) -> (CacheError, bool) {
    let rolled_back = rollback_restoration(applied, error);
    match remove_backup_namespace_except(plan, &rolled_back.kept_backups) {
        Ok(()) => (rolled_back.error, rolled_back.complete),
        Err(cleanup) => {
            let reason = match rolled_back.error {
                CacheError::RestorationRollback { reason } => reason,
                other => format!("{other}"),
            };
            (
                CacheError::RestorationRollback {
                    reason: format!(
                        "{reason}; the backup namespace could not be removed: {cleanup}; the \
                         restore intent was kept so recovery can still name the remaining backups"
                    ),
                },
                false,
            )
        }
    }
}

/// The private directory a restore's rollback links for `parent` will live in.
///
/// A link is used instead of a copy so rollback is cheap and preserves the previous inode, mode,
/// ownership, and timestamps. The name is derived here, before the directory exists, so the
/// durable restore intent can record it first. The directory is created exclusively, so a path
/// inside it cannot already hold an unrelated file; [`recorded_backup_namespace`] re-checks the
/// recorded ownership token when recovery decides whether a recorded path may be unlinked or a
/// directory removed.
fn backup_directory_for(parent: &Path, sequence: u64) -> PathBuf {
    parent.join(format!(
        "{RESTORE_BACKUP_PREFIX}{}.{sequence}{RESTORE_BACKUP_DIRECTORY_SUFFIX}",
        std::process::id()
    ))
}

/// The namespace entry this intent recorded at `directory`, when `directory` is provably the
/// transaction's own.
///
/// Passing every check is *established ownership*, not recognition: the intent names the path and
/// the token, the name encodes this intent's PID and a numeric sequence, the entry is a real
/// directory owned by the current effective UID with no group/other bits, and it contains the token
/// the intent recorded. A pre-existing empty directory that happens to carry the same name, owner
/// and mode holds no such token and is therefore never owned.
fn recorded_backup_namespace<'a>(
    intent: &'a RestoreIntent,
    directory: &Path,
) -> Option<&'a BackupNamespace> {
    let namespace = intent
        .backup_directories
        .iter()
        .find(|recorded| recorded.path == directory)?;
    // The namespace lives in a destination's own directory; a recorded directory anywhere else is
    // not one this restore would have created.
    let owned_parent = intent
        .destinations
        .iter()
        .any(|destination| destination.parent() == directory.parent() && destination != directory);
    if !owned_parent {
        return None;
    }
    let name = directory.file_name()?.to_str()?;
    let rest = name.strip_prefix(RESTORE_BACKUP_PREFIX)?;
    let rest = rest.strip_suffix(RESTORE_BACKUP_DIRECTORY_SUFFIX)?;
    let parts = rest.split('.').collect::<Vec<_>>();
    if parts.len() != 2 {
        return None;
    }
    // The encoded PID must be the intent's writer: a directory left by another transaction is not
    // ours to delete, even if it sits in the right place with a generated name.
    if parts[0].parse::<u32>().ok()? != intent.pid || parts[1].parse::<u64>().is_err() {
        return None;
    }
    let metadata = fs::symlink_metadata(directory).ok()?;
    if !metadata.file_type().is_dir() || !is_private_owner(&metadata) {
        return None;
    }
    if !is_well_formed_token(&namespace.token) {
        return None;
    }
    let recorded = read_backup_ownership_token(directory)?;
    (recorded == namespace.token).then_some(namespace)
}

/// Whether `metadata` describes an entry this user owns with no group/other permission bits.
///
/// A supporting check only: the ownership token is what establishes that the entry was created by
/// this transaction. The token can be checked only after the entry is known to be a real directory
/// or file, which this refuses for a symlink (its metadata is the link, not its target).
fn is_private_owner(metadata: &fs::Metadata) -> bool {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        // SAFETY: `geteuid` reads no memory and cannot fail.
        metadata.uid() == unsafe { libc::geteuid() } && metadata.mode() & 0o077 == 0
    }
    #[cfg(not(unix))]
    {
        let _ = metadata;
        false
    }
}

/// Removes a private backup directory this intent established, and nothing else.
///
/// The directory must pass [`recorded_backup_namespace`] and then hold exactly one entry: its own
/// ownership token, a regular file owned by this user with no group/other bits. A directory that is
/// empty, that holds a different token, or that holds anything else is left exactly as it is. The
/// cost of leaving an uncertain directory is one hidden name; the cost of guessing wrong is the
/// caller's data.
fn remove_owned_backup_namespace(intent: &RestoreIntent, namespace: &BackupNamespace) {
    if recorded_backup_namespace(intent, &namespace.path).is_none() {
        return;
    }
    let Ok(entries) = fs::read_dir(&namespace.path) else {
        return;
    };
    let mut entries = entries.filter_map(|entry| entry.ok());
    let Some(entry) = entries.next() else {
        return;
    };
    if entries.next().is_some() {
        return;
    }
    if entry.file_name() != BACKUP_OWNERSHIP_FILE {
        return;
    }
    let Ok(metadata) = fs::symlink_metadata(entry.path()) else {
        return;
    };
    if !metadata.file_type().is_file() || !is_private_owner(&metadata) {
        return;
    }
    let _ = fs::remove_file(entry.path());
    let _ = fs::remove_dir(&namespace.path);
}

/// Removes one backup link named by a dead writer's intent — and nothing else.
///
/// The intent is an ordinary file in the cache directory, so it is treated as data, not as
/// authority. A recorded path is unlinked only when all of these hold: it is listed in the intent,
/// it sits directly inside a namespace directory the intent records and this transaction
/// established by token, its
/// name is a destination index, it is a regular file (never a symlink, directory or device), and
/// its `(device, inode)` is exactly the identity recorded for that planned link, which can only be
/// the destination's pre-restore inode. A truncated, hand-edited or hostile intent, a pre-existing
/// unrelated file and a file that merely looks like a backup name are all left exactly where they
/// are.
fn remove_recorded_backup(intent: &RestoreIntent, backup: &RestoreBackup) {
    if !intent.backups.iter().any(|recorded| recorded == backup) {
        return;
    }
    let Some(directory) = backup.path.parent() else {
        return;
    };
    if recorded_backup_namespace(intent, directory).is_none() {
        return;
    }
    let Some(name) = backup.path.file_name().and_then(|name| name.to_str()) else {
        return;
    };
    if name.parse::<u64>().is_err() {
        return;
    }
    let Ok(metadata) = fs::symlink_metadata(&backup.path) else {
        return;
    };
    if !metadata.file_type().is_file() || file_identity(&metadata) != (backup.device, backup.inode)
    {
        return;
    }
    // Already-removed names (a kill part-way through cleanup) and names that were recorded but
    // never created are not errors.
    let _ = fs::remove_file(&backup.path);
}

fn link_count(metadata: &fs::Metadata) -> u64 {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        metadata.nlink()
    }
    #[cfg(not(unix))]
    {
        let _ = metadata;
        1
    }
}

/// The restore pause hook shared by the test and non-test builds of [`fault`].
///
/// `TRACEJIT_TEST_RESTORE_PAUSE_PATH` names the one output whose apply must block.
/// With `TRACEJIT_TEST_RESTORE_PAUSE_MARKER` also set, the hook performs a
/// deterministic handshake instead of sleeping: it creates `<marker>.paused` and
/// then waits (bounded) for `<marker>.resume`, so a harness observes the exact
/// partial workspace without racing a timer. Every variable here is a supervisor
/// control: `tracejit_core` removes the ones it lists in `SUPERVISOR_INSTRUMENTATION`
/// from the traced command's environment, so they are both absent from the child and
/// absent from the cache identity, and exporting them cannot turn a HIT into a miss.
fn restore_pause_hook(path: &Path) {
    let Some(value) = std::env::var_os("TRACEJIT_TEST_RESTORE_PAUSE_PATH") else {
        return;
    };
    if Path::new(&value) != path {
        return;
    }
    restore_handshake();
}

/// Blocks at one named boundary of the restoration protocol.
///
/// `TRACEJIT_TEST_RESTORE_PAUSE_AT` selects the boundary; the same marker handshake as the
/// per-output pause then makes the stop point observable without a timer. The boundaries are the
/// points a process-kill experiment must reach: `before-intent`, `after-intent`,
/// `after-first-backup`, `after-all-backups`, `cleanup-after-first-backup`,
/// `before-intent-removal` (the per-output `TRACEJIT_TEST_RESTORE_PAUSE_PATH` covers a kill between
/// two renames), and `before-planning`, the window between output validation and backup planning.
/// There is deliberately no boundary between "all backups created" and "intent
/// persisted": the intent is written first, so that window does not exist.
fn restore_boundary_hook(boundary: &str) {
    let Some(selected) = std::env::var_os("TRACEJIT_TEST_RESTORE_PAUSE_AT") else {
        return;
    };
    if selected != boundary {
        return;
    }
    restore_handshake();
}

fn restore_handshake() {
    if let Some(marker) = std::env::var_os("TRACEJIT_TEST_RESTORE_PAUSE_MARKER") {
        let ready = PathBuf::from(format!("{}.paused", marker.to_string_lossy()));
        let resume = PathBuf::from(format!("{}.resume", marker.to_string_lossy()));
        let _ = fs::write(&ready, b"paused at a restoration boundary\n");
        let deadline = Instant::now() + Duration::from_secs(60);
        while Instant::now() < deadline {
            if resume.exists() {
                break;
            }
            std::thread::sleep(Duration::from_millis(5));
        }
        return;
    }
    std::thread::sleep(Duration::from_secs(30));
}

/// Restoration fault-injection hooks for unit tests and Phase K4 harnesses.
///
/// Environment variables (unset in normal use):
/// - `TRACEJIT_TEST_RESTORE_FAIL_PATH` — absolute path that fails before apply
/// - `TRACEJIT_TEST_RESTORE_PAUSE_PATH` — absolute path that sleeps before apply
///   so an external harness can SIGKILL the process mid-restore
/// - `TRACEJIT_TEST_RESTORE_PAUSE_AT` — named restoration boundary that sleeps
/// - `TRACEJIT_TEST_CAS_PATH` + `TRACEJIT_TEST_CAS_ACTION` (`delete`, `truncate`,
///   `replace`) — mutates that CAS object after it has been opened and before
///   its bytes are streamed, which is the only way to test the prune-versus-
///   restore window deterministically
#[cfg(test)]
mod fault {
    use std::cell::{Cell, RefCell};
    use std::io;
    use std::path::{Path, PathBuf};

    thread_local! {
        static FAIL_PATH: RefCell<Option<PathBuf>> = const { RefCell::new(None) };
        static FORCED_SEQUENCE: Cell<Option<u64>> = const { Cell::new(None) };
        /// One injected `io::Error` for the backup hard link of one destination.
        static LINK_FAULT: RefCell<Option<(PathBuf, io::ErrorKind)>> = const { RefCell::new(None) };
        /// One injected `io::Error` for the removal of one planned backup link, by file name.
        static CLEANUP_FAULT: RefCell<Option<(String, io::ErrorKind)>> =
            const { RefCell::new(None) };
        static BEFORE_PLANNING: RefCell<Option<(PathBuf, u32)>> = const { RefCell::new(None) };
        static AFTER_VALIDATION_SAMPLE: RefCell<Option<(PathBuf, u32)>> = const { RefCell::new(None) };
        static SWAP_AFTER_LSTAT: RefCell<Option<(PathBuf, bool)>> = const { RefCell::new(None) };
        static SWAP_READER: RefCell<Option<std::fs::File>> = const { RefCell::new(None) };
    }

    /// Replaces one destination with a FIFO after `lstat` and before the writable open.
    ///
    /// `with_reader` holds a non-blocking read descriptor open, so a write-only open of the FIFO
    /// succeeds and the descriptor-identity check is exercised. Without a reader the open itself
    /// must return instead of waiting.
    pub fn arm_fifo_swap_after_lstat(path: PathBuf, with_reader: bool) {
        SWAP_AFTER_LSTAT.with(|slot| *slot.borrow_mut() = Some((path, with_reader)));
    }

    pub fn after_lstat_before_open(path: &Path) {
        #[cfg(unix)]
        {
            use std::os::unix::ffi::OsStrExt;
            use std::os::unix::fs::OpenOptionsExt;
            let armed = SWAP_AFTER_LSTAT.with(|slot| {
                let mut slot_ref = slot.borrow_mut();
                match slot_ref.as_ref() {
                    Some((armed, with_reader)) if armed == path => {
                        let with_reader = *with_reader;
                        *slot_ref = None;
                        Some(with_reader)
                    }
                    _ => None,
                }
            });
            let Some(with_reader) = armed else {
                return;
            };
            let _ = std::fs::remove_file(path);
            let name = std::ffi::CString::new(path.as_os_str().as_bytes()).unwrap();
            // SAFETY: `name` is a NUL-terminated path in a directory owned by the test, and
            // `mkfifo` reads only that string and its mode.
            let result = unsafe { libc::mkfifo(name.as_ptr(), 0o600) };
            assert_eq!(
                result,
                0,
                "test hook could not create a FIFO at {}",
                path.display()
            );
            if with_reader {
                let reader = std::fs::OpenOptions::new()
                    .read(true)
                    .custom_flags(libc::O_NONBLOCK)
                    .open(path)
                    .expect("test hook could not open the FIFO reader");
                SWAP_READER.with(|slot| *slot.borrow_mut() = Some(reader));
            }
        }
        #[cfg(not(unix))]
        {
            let _ = path;
        }
    }

    /// Changes one destination's mode after its metadata was inspected and validated, before the
    /// caller retains that state. The regression needs the interval the review found: a second
    /// sample would adopt the new mode, so the same call must be refused.
    pub fn arm_after_validation_sample(path: PathBuf, mode: u32) {
        AFTER_VALIDATION_SAMPLE.with(|slot| *slot.borrow_mut() = Some((path, mode)));
    }

    pub fn after_validation_sample(path: &Path) {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            AFTER_VALIDATION_SAMPLE.with(|slot| {
                let mut slot_ref = slot.borrow_mut();
                if let Some((armed, mode)) = slot_ref.as_ref() {
                    if armed == path {
                        let _ =
                            std::fs::set_permissions(path, std::fs::Permissions::from_mode(*mode));
                        *slot_ref = None;
                    }
                }
            });
        }
        #[cfg(not(unix))]
        {
            let _ = (
                path,
                AFTER_VALIDATION_SAMPLE.with(|slot| slot.borrow_mut().take()),
            );
        }
    }

    /// Changes one destination's mode immediately before backup planning.
    ///
    /// The regression needs the exact window between output validation and `BackupPlan::plan`, with
    /// the destination's inode, name and link count unchanged. The arm is thread-local so parallel
    /// tests never see it.
    pub fn arm_before_planning(path: PathBuf, mode: u32) {
        BEFORE_PLANNING.with(|slot| *slot.borrow_mut() = Some((path, mode)));
    }

    pub fn before_planning() {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            BEFORE_PLANNING.with(|slot| {
                if let Some((path, mode)) = slot.borrow_mut().take() {
                    let _ = std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode));
                }
            });
        }
        #[cfg(not(unix))]
        {
            let _ = BEFORE_PLANNING.with(|slot| slot.borrow_mut().take());
        }
    }

    pub fn arm(path: PathBuf) {
        FAIL_PATH.with(|slot| *slot.borrow_mut() = Some(path));
    }

    pub fn disarm() {
        FAIL_PATH.with(|slot| *slot.borrow_mut() = None);
        SWAP_AFTER_LSTAT.with(|slot| *slot.borrow_mut() = None);
        SWAP_READER.with(|slot| *slot.borrow_mut() = None);
    }

    pub fn should_fail(path: &Path) -> bool {
        if FAIL_PATH.with(|slot| slot.borrow().as_deref() == Some(path)) {
            return true;
        }
        matches!(
            std::env::var_os("TRACEJIT_TEST_RESTORE_FAIL_PATH"),
            Some(value) if Path::new(&value) == path
        )
    }

    pub fn maybe_pause(path: &Path) {
        super::restore_pause_hook(path);
    }

    pub fn boundary(name: &str) {
        super::restore_boundary_hook(name);
    }

    /// The sequence that names the next private backup namespace.
    ///
    /// Tests can pin the first candidate so a collision with a pre-existing entry is exercised at a
    /// known name instead of depending on the process PID or on how many restores ran first.
    pub fn backup_sequence() -> u64 {
        FORCED_SEQUENCE.with(|slot| match slot.get() {
            Some(value) => value,
            None => super::BACKUP_SEQUENCE.fetch_add(1, std::sync::atomic::Ordering::Relaxed),
        })
    }

    pub fn force_backup_sequence(value: u64) {
        FORCED_SEQUENCE.with(|slot| slot.set(Some(value)));
    }

    pub fn clear_forced_backup_sequence() {
        FORCED_SEQUENCE.with(|slot| slot.set(None));
    }

    /// Arms one `io::Error` for the backup hard link of `path`.
    ///
    /// The *operation* is what fails, with the error a kernel failure would return, so the code
    /// under test takes its production branch. State is thread-local and single-use, so tests that
    /// run in parallel cannot see each other's fault and a stale arm cannot leak into a later call.
    pub fn arm_link_failure(path: &Path, kind: io::ErrorKind) {
        LINK_FAULT.with(|slot| *slot.borrow_mut() = Some((path.to_path_buf(), kind)));
    }

    pub fn disarm_link_failure() {
        LINK_FAULT.with(|slot| *slot.borrow_mut() = None);
    }

    /// Arms one `io::Error` for the removal of the planned backup whose file name is `name`.
    ///
    /// The planned names are `"0"`, `"1"`, ... inside the private namespace. Arming by name makes
    /// the failing removal addressable from a test without exposing the process id or the backup
    /// sequence. State is thread-local and single-use, like [`arm_link_failure`].
    pub fn arm_cleanup_failure(name: &str, kind: io::ErrorKind) {
        CLEANUP_FAULT.with(|slot| *slot.borrow_mut() = Some((name.to_owned(), kind)));
    }

    pub fn disarm_cleanup_failure() {
        CLEANUP_FAULT.with(|slot| *slot.borrow_mut() = None);
    }

    /// The removal of one planned backup link, with one injection point for the failure branch.
    pub fn remove_planned_backup(path: &Path) -> io::Result<()> {
        let armed = CLEANUP_FAULT.with(|slot| match slot.borrow().as_ref() {
            Some((name, kind)) if path.file_name() == Some(std::ffi::OsStr::new(name.as_str())) => {
                Some(*kind)
            }
            _ => None,
        });
        if let Some(kind) = armed {
            disarm_cleanup_failure();
            return Err(io::Error::new(kind, "injected cleanup failure"));
        }
        std::fs::remove_file(path)
    }

    /// The backup hard link, with one injection point for the failure branch.
    pub fn link_destination(source: &Path, destination: &Path) -> io::Result<()> {
        let armed = LINK_FAULT.with(|slot| match slot.borrow().as_ref() {
            Some((path, kind)) if path == source => Some(*kind),
            _ => None,
        });
        if let Some(kind) = armed {
            disarm_link_failure();
            return Err(io::Error::new(kind, "injected hard-link failure"));
        }
        std::fs::hard_link(source, destination)
    }

    /// Mutates a CAS object immediately after `restore_outputs` opened it.
    ///
    /// `delete` exercises the open-descriptor case (the inode survives the
    /// unlink, so the verified bytes are still readable); `truncate` and
    /// `replace` exercise content mutation behind the descriptor.
    pub fn maybe_mutate_object(path: &Path) {
        let Some(action) = std::env::var_os("TRACEJIT_TEST_CAS_ACTION") else {
            return;
        };
        let Some(target) = std::env::var_os("TRACEJIT_TEST_CAS_PATH") else {
            return;
        };
        if Path::new(&target) != path {
            return;
        }
        match action.to_str() {
            Some("delete") => {
                let _ = std::fs::remove_file(path);
            }
            Some("truncate") => {
                if let Ok(file) = std::fs::OpenOptions::new().write(true).open(path) {
                    let _ = file.set_len(0);
                }
            }
            Some("replace") => {
                let _ = std::fs::write(path, b"substituted cached object bytes");
            }
            _ => {}
        }
    }
}

#[cfg(not(test))]
mod fault {
    use std::path::Path;

    /// No-op outside tests: the production path must not mutate CAS objects.
    pub fn maybe_mutate_object(_path: &Path) {}

    /// No-op outside tests: production never mutates a destination before planning or between
    /// a validation and the state it authorized.
    pub fn before_planning() {}

    pub fn after_validation_sample(_path: &Path) {}

    pub fn after_lstat_before_open(_path: &Path) {}

    pub fn should_fail(path: &Path) -> bool {
        matches!(
            std::env::var_os("TRACEJIT_TEST_RESTORE_FAIL_PATH"),
            Some(value) if Path::new(&value) == path
        )
    }

    pub fn maybe_pause(path: &Path) {
        super::restore_pause_hook(path);
    }

    pub fn boundary(name: &str) {
        super::restore_boundary_hook(name);
    }

    pub fn backup_sequence() -> u64 {
        super::BACKUP_SEQUENCE.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
    }

    /// Production build: the restore always takes the real link. There is no way to arm a failure
    /// from outside this crate, and no environment variable reaches this decision.
    pub fn link_destination(source: &Path, destination: &Path) -> std::io::Result<()> {
        std::fs::hard_link(source, destination)
    }

    /// Production build: cleanup always removes the real link. The test-only injection point has no
    /// counterpart here, so a non-test build cannot be made to fail this removal.
    pub fn remove_planned_backup(path: &Path) -> std::io::Result<()> {
        std::fs::remove_file(path)
    }
}

#[cfg(target_os = "linux")]
fn validate_output_parent(output: &OutputArtifact, parent: &Path) -> Result<(), CacheError> {
    for ancestor in parent.ancestors() {
        let metadata =
            fs::symlink_metadata(ancestor).map_err(|error| CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: format!(
                    "output ancestor {} is unavailable: {error}",
                    ancestor.display()
                ),
            })?;
        if metadata.file_type().is_symlink() || !metadata.is_dir() {
            return Err(CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: format!(
                    "output ancestor {} is not a real directory",
                    ancestor.display()
                ),
            });
        }
    }
    Ok(())
}

#[cfg(not(target_os = "linux"))]
fn validate_output_parent(output: &OutputArtifact, parent: &Path) -> Result<(), CacheError> {
    let metadata =
        fs::symlink_metadata(parent).map_err(|error| CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: format!("output parent is unavailable: {error}"),
        })?;
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "output parent is not a real directory".into(),
        });
    }
    Ok(())
}

fn atomic_write(path: &Path, bytes: &[u8]) -> Result<(), CacheError> {
    let parent = path
        .parent()
        .ok_or_else(|| CacheError::InvalidOutputPath(path.to_path_buf()))?;
    create_dir_all(parent)?;
    let mut temporary = NamedTempFile::new_in(parent).map_err(|source| io_error(parent, source))?;
    temporary
        .write_all(bytes)
        .and_then(|()| temporary.as_file().sync_all())
        .map_err(|source| io_error(temporary.path(), source))?;
    temporary
        .persist(path)
        .map_err(|error| io_error(path, error.error))?;
    Ok(())
}

fn create_dir_all(path: &Path) -> Result<(), CacheError> {
    fs::create_dir_all(path).map_err(|source| io_error(path, source))
}

fn io_error(path: impl AsRef<Path>, source: io::Error) -> CacheError {
    CacheError::Io {
        path: path.as_ref().to_path_buf(),
        source,
    }
}

fn u64_nanos(started: Instant) -> u64 {
    u64::try_from(started.elapsed().as_nanos()).unwrap_or(u64::MAX)
}

pub fn now_unix_ms() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis()
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;
    use std::os::unix::fs::MetadataExt;

    #[test]
    fn cas_deduplicates_and_detects_corruption() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path()).unwrap();
        let first = cache.put_bytes(b"same").unwrap();
        let second = cache.put_bytes(b"same").unwrap();
        assert_eq!(first, second);
        assert_eq!(cache.stats().unwrap().objects, 1);
        fs::write(
            directory.path().join("objects").join(first.to_string()),
            b"bad",
        )
        .unwrap();
        assert!(matches!(
            cache.get_bytes(first),
            Err(CacheError::CorruptObject { .. })
        ));
    }

    /// A traced invocation can be the first thing the cache ever records for an identity, and the
    /// cold sample used to be a bare `UPDATE` that changed zero rows and reported success.
    #[test]
    fn a_cold_cost_sample_creates_the_admission_row_it_needs() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let key = Hash::from(blake3::hash(b"cold-sample-creates-row"));
        cache.record_cold(key, 41_000_000, false).unwrap();
        let cost = cache.admission_cost(key).unwrap().expect("row created");
        assert_eq!(cost.cold_ns, 41_000_000);
        assert_eq!(cost.direct_ns, 0);
        assert_eq!(cost.hits, 0);
        // A later direct sample must not erase the measured cold cost.
        cache.record_native_direct(key, 30_000_000).unwrap();
        let cost = cache.admission_cost(key).unwrap().expect("row present");
        assert_eq!(cost.cold_ns, 41_000_000);
        assert_eq!(cost.direct_ns, 30_000_000);
        assert_eq!(cost.skips, 1);
    }

    /// The direct column is the native sample, exactly, whatever else is recorded. Revision 2
    /// blended every sample into it, so one trace and one hit moved a 97.35 ms native run to
    /// 105.18 ms; a direct estimate must describe not tracing.
    #[test]
    fn the_direct_column_holds_only_the_native_sample() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let key = Hash::from(blake3::hash(b"direct-is-native-only"));
        cache.record_native_direct(key, 97_352_770).unwrap();
        cache.record_cold(key, 115_248_717, false).unwrap();
        cache.record_hit(key, 2_050_000).unwrap();
        let cost = cache.admission_cost(key).unwrap().expect("row present");
        assert_eq!(
            cost.direct_ns, 97_352_770,
            "a traced or hit sample moved it"
        );
        assert_eq!(cost.cold_ns, 115_248_717);
        assert_eq!(cost.hit_ns, 2_050_000);
        assert_eq!(cost.hits, 1);
        assert_eq!(cost.skips, 1);
    }

    #[test]
    fn abandonment_is_a_one_way_stamp() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let key = Hash::from(blake3::hash(b"abandonment-is-sticky"));
        assert!(!cache.is_abandoned(key).unwrap());
        cache.abandon_admission(key).unwrap();
        assert!(cache.is_abandoned(key).unwrap());
        // A later native sample keeps the stamp: abandonment is not a per-invocation flag.
        cache.record_native_direct(key, 12_000_000).unwrap();
        assert!(cache.is_abandoned(key).unwrap());
        assert_eq!(
            cache.admission_cost(key).unwrap().expect("row").direct_ns,
            12_000_000
        );
    }

    /// B19: a stamp that cannot be written still refuses the record, for the life of this process.
    ///
    /// A cache that reads but cannot write is a real state (a full disk). The stamp is the only
    /// bound on reconsideration, so its failure must not mean the record keeps being served. The
    /// refusal is remembered in memory: the record is refused from now on, including through a new
    /// `Cache` handle opened in the same process. The durable row stays unstamped, which is the
    /// honest limit of a read-only database, and §13.3 of the record states what that costs across
    /// processes.
    #[test]
    fn a_refused_stamp_refuses_the_record_for_the_life_of_the_process() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().join("cache");
        let cache = Cache::open(&root).unwrap();
        let key = Hash::from(blake3::hash(b"refused-stamp"));
        cache.record_native_direct(key, 100_000).unwrap();
        cache.record_hit(key, 5_000_000).unwrap();
        assert!(!cache.is_abandoned(key).unwrap());
        // A database that can be read but not written: the stamp write is refused for real.
        cache
            .connection
            .execute_batch("PRAGMA query_only=ON")
            .unwrap();
        let error = cache.abandon_admission(key).unwrap_err();
        assert!(
            matches!(error, CacheError::Database(_)),
            "expected a refused write, got {error}"
        );
        // The durable row holds no stamp, so only the in-memory refusal can refuse it.
        let durable: i64 = cache
            .connection
            .query_row(
                "SELECT abandoned_unix_ms FROM admission WHERE lookup_key = ?1",
                [key.to_string()],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(durable, 0, "the refused write must not stamp the row");
        assert!(
            cache.is_abandoned(key).unwrap(),
            "a refused stamp must still refuse the record in this process"
        );
        drop(cache);
        // The memory belongs to the process, not to one handle: a later open still refuses it.
        let reopened = Cache::open(&root).unwrap();
        assert!(reopened.is_abandoned(key).unwrap());
        // Another identity is not affected by the refusal.
        let other = Hash::from(blake3::hash(b"another-identity"));
        assert!(!reopened.is_abandoned(other).unwrap());
    }

    /// B19: a pending evaluation is durable, refuses the record, and is released only by a clear.
    ///
    /// The claim is written before an adaptive hit is served, so a later process can see it. A
    /// claim that is never cleared must refuse the record: the decision that authorises reuse was
    /// never recorded. The row outlives the handle that wrote it, which is the whole point.
    #[test]
    fn a_pending_evaluation_refuses_the_record_until_it_is_cleared() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().join("cache");
        let cache = Cache::open(&root).unwrap();
        let key = Hash::from(blake3::hash(b"pending-evaluation"));
        assert_eq!(cache.admission_block(key).unwrap(), None);
        cache.begin_admission_evaluation(key).unwrap();
        assert_eq!(
            cache.admission_block(key).unwrap(),
            Some(AdmissionBlock::PendingEvaluation)
        );
        // A second claim is refused: the row is a claim, not a counter, and a concurrent
        // invocation must not take over a decision another process has not recorded.
        assert!(cache.begin_admission_evaluation(key).is_err());
        drop(cache);
        // The claim is durable: a new handle in the same process sees it, and so would a new
        // process, because it is a row in the cache database.
        let reopened = Cache::open(&root).unwrap();
        assert_eq!(
            reopened.admission_block(key).unwrap(),
            Some(AdmissionBlock::PendingEvaluation)
        );
        let other = Hash::from(blake3::hash(b"another-pending-identity"));
        assert_eq!(reopened.admission_block(other).unwrap(), None);
        reopened.clear_admission_evaluation(key).unwrap();
        assert_eq!(reopened.admission_block(key).unwrap(), None);
    }

    /// The exploration budget is charged and checked in one statement, and it is cumulative across
    /// identities, so two admissions cannot both take the last of the budget.
    #[test]
    fn the_exploration_budget_is_cumulative_and_bounded() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        assert_eq!(cache.admission_bootstrap_budget().unwrap(), (0, 0));
        assert!(cache
            .reserve_admission_bootstrap(600_000_000, 1_000_000_000)
            .unwrap());
        assert!(cache
            .reserve_admission_bootstrap(400_000_000, 1_000_000_000)
            .unwrap());
        assert_eq!(
            cache.admission_bootstrap_budget().unwrap(),
            (1_000_000_000, 2)
        );
        // The third charge would pass the cap, so it is refused and nothing is added.
        assert!(!cache.reserve_admission_bootstrap(1, 1_000_000_000).unwrap());
        assert_eq!(
            cache.admission_bootstrap_budget().unwrap(),
            (1_000_000_000, 2)
        );
    }

    /// Admission INTEGER columns use rusqlite `fallible_uint` (u64 ↔ i64 try_from).
    /// Values in 0..=i64::MAX round-trip bit-exactly; above i64::MAX fails closed on write
    /// (same convention as rusqlite 0.32).
    #[test]
    fn admission_u64_columns_round_trip_or_fail_closed() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let key = Hash::from(blake3::hash(b"admission-u64-roundtrip"));

        cache.record_native_direct(key, i64::MAX as u64).unwrap();
        cache.record_hit(key, 42).unwrap();
        let cost = cache.admission_cost(key).unwrap().expect("row present");
        assert_eq!(cost.direct_ns, i64::MAX as u64);
        assert_eq!(cost.hit_ns, 42);
        assert_eq!(cost.hits, 1);

        let over = (i64::MAX as u64).saturating_add(1);
        assert!(
            over > i64::MAX as u64,
            "precondition: sample exceeds signed INTEGER domain"
        );
        // A fresh key, so no earlier row can hide a failed insert.
        let over_key = Hash::from(blake3::hash(b"admission-u64-over-max"));
        let err = cache
            .record_native_direct(over_key, over)
            .expect_err("u64 > i64::MAX must fail closed on write");
        assert!(
            matches!(err, CacheError::Database(_)),
            "expected Database/ToSql failure, got {err:?}"
        );
        assert!(
            cache.admission_cost(over_key).unwrap().is_none(),
            "failed write must not leave a partial admission row"
        );

        // Negative INTEGER on disk (corrupt/legacy) must fail closed on read, not clamp to 0.
        cache
            .connection
            .execute(
                "UPDATE admission SET direct_ns = -1 WHERE lookup_key = ?1",
                [key.to_string()],
            )
            .unwrap();
        let read_err = cache
            .admission_cost(key)
            .expect_err("negative INTEGER must fail closed on u64 FromSql");
        assert!(
            matches!(read_err, CacheError::Database(_)),
            "expected Database/FromSql failure, got {read_err:?}"
        );
    }

    #[test]
    fn output_restoration_is_content_checked() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let output = directory.path().join("output.txt");
        fs::write(&output, b"expected").unwrap();
        let artifact = output_from_path(&cache, &output, false, false).unwrap();
        fs::write(&output, b"changed").unwrap();
        cache
            .restore_outputs(&[artifact], RestorePolicy::default())
            .unwrap();
        assert_eq!(fs::read(&output).unwrap(), b"expected");
    }

    #[test]
    fn restoration_respects_create_precondition() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let output = directory.path().join("output.txt");
        fs::write(&output, b"expected").unwrap();
        let cannot_create = output_from_path(&cache, &output, false, false).unwrap();
        let can_create = output_from_path(&cache, &output, false, true).unwrap();
        fs::remove_file(&output).unwrap();
        assert!(matches!(
            cache.restore_outputs(&[cannot_create], RestorePolicy::default()),
            Err(CacheError::OutputPrecondition { .. })
        ));
        cache
            .restore_outputs(&[can_create], RestorePolicy::default())
            .unwrap();
        assert_eq!(fs::read(&output).unwrap(), b"expected");
    }

    #[cfg(unix)]
    #[test]
    fn restoration_rejects_symlink_substitution() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let output = directory.path().join("output.txt");
        let target = directory.path().join("target.txt");
        fs::write(&output, b"expected").unwrap();
        fs::write(&target, b"target").unwrap();
        let artifact = output_from_path(&cache, &output, false, true).unwrap();
        fs::remove_file(&output).unwrap();
        std::os::unix::fs::symlink(&target, &output).unwrap();
        assert!(matches!(
            cache.restore_outputs(&[artifact], RestorePolicy::default()),
            Err(CacheError::OutputPrecondition { .. })
        ));
        assert_eq!(fs::read(&target).unwrap(), b"target");
    }

    fn captured_outputs(cache: &Cache, paths: &[(&Path, bool)]) -> Vec<OutputArtifact> {
        paths
            .iter()
            .map(|(path, deleted)| output_from_path(cache, path, *deleted, true).unwrap())
            .collect()
    }

    fn temporary_files(directory: &Path) -> usize {
        fs::read_dir(directory)
            .unwrap()
            .filter_map(|entry| entry.ok())
            .filter(|entry| entry.file_name().to_string_lossy().starts_with(".tmp"))
            .count()
    }

    #[test]
    fn restores_multiple_outputs_over_existing_content() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let first = directory.path().join("a.txt");
        let second = directory.path().join("b.txt");
        fs::write(&first, b"cached-a").unwrap();
        fs::write(&second, b"cached-b").unwrap();
        let artifacts = captured_outputs(&cache, &[(&first, false), (&second, false)]);
        fs::write(&first, b"user-a").unwrap();
        fs::write(&second, b"user-b").unwrap();
        cache
            .restore_outputs(&artifacts, RestorePolicy::default())
            .unwrap();
        assert_eq!(fs::read(&first).unwrap(), b"cached-a");
        assert_eq!(fs::read(&second).unwrap(), b"cached-b");
        assert_eq!(temporary_files(directory.path()), 0);
    }

    #[test]
    fn failure_during_a_later_replacement_rolls_the_first_one_back() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let first = directory.path().join("a.txt");
        let second = directory.path().join("b.txt");
        fs::write(&first, b"cached-a").unwrap();
        fs::write(&second, b"cached-b").unwrap();
        let artifacts = captured_outputs(&cache, &[(&first, false), (&second, false)]);
        fs::write(&first, b"user-a").unwrap();
        fs::write(&second, b"user-b").unwrap();
        fault::arm(second.clone());
        let error = cache
            .restore_outputs(&artifacts, RestorePolicy::default())
            .unwrap_err();
        fault::disarm();
        assert!(matches!(error, CacheError::OutputPrecondition { .. }));
        // The failed restoration left the workspace exactly as the caller had it.
        assert_eq!(fs::read(&first).unwrap(), b"user-a");
        assert_eq!(fs::read(&second).unwrap(), b"user-b");
        assert_eq!(temporary_files(directory.path()), 0);
        // Soft rollback must clear this process's restore intent so the next open is not blocked.
        assert!(!cache.restore_intent_path().is_file());
    }

    #[test]
    fn restoring_no_outputs_writes_no_restore_intent() {
        let directory = tempfile::tempdir().unwrap();
        let cache_root = directory.path().join("cache");
        let cache = Cache::open(&cache_root).unwrap();
        // A pure filter has no workspace destination. The restore intent protects renames that
        // are about to happen; with none, writing it would only add fsyncs to every hit.
        cache
            .restore_outputs(&[], RestorePolicy::default())
            .unwrap();
        let intents = fs::read_dir(&cache_root)
            .unwrap()
            .filter_map(|entry| entry.ok())
            .filter(|entry| {
                entry
                    .file_name()
                    .to_string_lossy()
                    .starts_with(RESTORE_INTENT_PREFIX)
            })
            .count();
        assert_eq!(intents, 0);
        let reopened = Cache::open(&cache_root).unwrap();
        assert!(!reopened.has_interrupted_restore());
        assert_eq!(temporary_files(&cache_root), 0);
    }

    #[test]
    fn successful_restore_clears_intent_and_never_leaves_partial_ok() {
        let directory = tempfile::tempdir().unwrap();
        let cache_root = directory.path().join("cache");
        let cache = Cache::open(&cache_root).unwrap();
        let first = directory.path().join("a.txt");
        let second = directory.path().join("b.txt");
        fs::write(&first, b"cached-a").unwrap();
        fs::write(&second, b"cached-b").unwrap();
        let artifacts = captured_outputs(&cache, &[(&first, false), (&second, false)]);
        fs::write(&first, b"user-a").unwrap();
        fs::write(&second, b"user-b").unwrap();
        cache
            .restore_outputs(&artifacts, RestorePolicy::default())
            .unwrap();
        assert_eq!(fs::read(&first).unwrap(), b"cached-a");
        assert_eq!(fs::read(&second).unwrap(), b"cached-b");
        assert!(!cache.restore_intent_path().is_file());
    }

    /// Recovery removes the links a dead restore created, and nothing a malformed intent names.
    ///
    /// The intent is an ordinary file in the cache directory, so recovery must treat it as data
    /// rather than authority. Recovery deletes a recorded path only when it is the recorded
    /// *identity* inside a private directory this transaction owns.
    ///
    /// The intent names every kind of path a malformed, edited or hostile marker could point at,
    /// and only the one real backup link goes. An unrelated file with the right name, a path
    /// outside the namespace, the destination itself, a symlink, a directory, a namespace from
    /// another PID, a namespace with the wrong mode and a namespace whose token does not match are
    /// all left exactly where they are.
    #[cfg(unix)]
    #[test]
    fn recovery_removes_only_transaction_owned_backups() {
        use std::os::unix::fs::MetadataExt;

        let directory = tempfile::tempdir().unwrap();
        let cache_root = directory.path().join("cache");
        let _cache = Cache::open(&cache_root).unwrap();
        let destination = directory.path().join("a.txt");
        fs::write(&destination, b"user-a").unwrap();
        let identity = file_identity(&fs::symlink_metadata(&destination).unwrap());

        let dead_pid = 2_147_483_646_u32;
        assert!(
            !process_is_alive(dead_pid),
            "fixture pid must be dead for this test"
        );
        // The real namespace this transaction would have created.
        let owned = backup_directory_for(directory.path(), 7);
        let owned = PathBuf::from(
            owned
                .to_string_lossy()
                .replace(&format!("{}", std::process::id()), &dead_pid.to_string()),
        );
        let owned_token = "11111111111111111111111111111111";
        create_private_directory(&owned).unwrap();
        write_backup_ownership_token(&owned, owned_token).unwrap();
        let owned_namespace = BackupNamespace {
            path: owned.clone(),
            token: owned_token.into(),
        };
        let backup = owned.join("0");
        fs::hard_link(&destination, &backup).unwrap();
        assert_eq!(link_count(&fs::symlink_metadata(&destination).unwrap()), 2);
        // A regular file inside the owned namespace that is *not* the recorded identity.
        let unrelated_in_namespace = owned.join("1");
        fs::write(&unrelated_in_namespace, b"keep").unwrap();
        let symlink_in_namespace = owned.join("2");
        std::os::unix::fs::symlink(&unrelated_in_namespace, &symlink_in_namespace).unwrap();

        // A namespace with the generated shape but another writer's PID.
        let foreign = directory.path().join(format!(
            "{RESTORE_BACKUP_PREFIX}1.9{RESTORE_BACKUP_DIRECTORY_SUFFIX}"
        ));
        let foreign_token = "22222222222222222222222222222222";
        create_private_directory(&foreign).unwrap();
        write_backup_ownership_token(&foreign, foreign_token).unwrap();
        let foreign_namespace = BackupNamespace {
            path: foreign.clone(),
            token: foreign_token.into(),
        };
        let foreign_link = foreign.join("0");
        fs::hard_link(&unrelated_in_namespace, &foreign_link).unwrap();
        // A namespace whose name is right but whose mode is not private.
        let public = directory.path().join(format!(
            "{RESTORE_BACKUP_PREFIX}{dead_pid}.8{RESTORE_BACKUP_DIRECTORY_SUFFIX}"
        ));
        let public_token = "33333333333333333333333333333333";
        create_private_directory(&public).unwrap();
        write_backup_ownership_token(&public, public_token).unwrap();
        fs::set_permissions(&public, std::os::unix::fs::PermissionsExt::from_mode(0o755)).unwrap();
        let public_namespace = BackupNamespace {
            path: public.clone(),
            token: public_token.into(),
        };
        let public_link = public.join("0");
        fs::hard_link(&unrelated_in_namespace, &public_link).unwrap();

        // The pre-namespace flat name: no longer authority for anything.
        let legacy_target = directory.path().join("legacy.txt");
        fs::write(&legacy_target, b"keep").unwrap();
        let legacy_link = directory
            .path()
            .join(format!("{RESTORE_BACKUP_PREFIX}{dead_pid}.7.0"));
        fs::hard_link(&legacy_target, &legacy_link).unwrap();

        let unrelated = directory.path().join("unrelated.txt");
        fs::write(&unrelated, b"keep").unwrap();
        let outside = cache_root.join("keep.txt");
        fs::write(&outside, b"keep").unwrap();

        let intent_path = cache_root.join(format!(
            "{RESTORE_INTENT_PREFIX}{dead_pid}{RESTORE_INTENT_SUFFIX}"
        ));
        let backup_of = |path: PathBuf, device: u64, inode: u64| RestoreBackup {
            path,
            device,
            inode,
            mode: 0o644,
            uid: 0,
            gid: 0,
        };
        fs::write(
            &intent_path,
            serde_json::to_vec(&RestoreIntent {
                version: RESTORE_INTENT_VERSION,
                pid: dead_pid,
                starttime: 1,
                destinations: vec![destination.clone()],
                backup_directories: vec![owned_namespace, foreign_namespace, public_namespace],
                backups: vec![
                    backup_of(backup.clone(), identity.0, identity.1),
                    backup_of(unrelated_in_namespace.clone(), identity.0, identity.1),
                    backup_of(symlink_in_namespace.clone(), identity.0, identity.1),
                    backup_of(destination.clone(), identity.0, identity.1),
                    backup_of(legacy_link.clone(), identity.0, identity.1),
                    backup_of(foreign_link.clone(), identity.0, identity.1),
                    backup_of(public_link.clone(), identity.0, identity.1),
                    backup_of(outside.clone(), identity.0, identity.1),
                ],
            })
            .unwrap(),
        )
        .unwrap();

        let mut reopened = Cache::open(&cache_root).unwrap();
        assert!(reopened.has_interrupted_restore());
        assert!(reopened.consume_interrupted_restore());

        assert!(
            !backup.exists(),
            "the recorded backup link must be removed, or the destination stays unrestorable"
        );
        assert_eq!(
            link_count(&fs::symlink_metadata(&destination).unwrap()),
            1,
            "the destination must be a single link again"
        );
        assert_eq!(fs::read(&destination).unwrap(), b"user-a");
        for kept in [
            &unrelated_in_namespace,
            &legacy_link,
            &foreign_link,
            &public_link,
            &unrelated,
            &outside,
        ] {
            assert!(kept.is_file(), "{} must be preserved", kept.display());
            assert_eq!(fs::read(kept).unwrap(), b"keep", "{}", kept.display());
        }
        assert!(
            fs::symlink_metadata(&symlink_in_namespace).is_ok(),
            "a symlink must never be unlinked by recovery"
        );
        assert!(
            owned.is_dir(),
            "the namespace stays while it still holds the files recovery must not touch"
        );
        assert!(
            foreign.is_dir() && public.is_dir(),
            "a namespace recovery cannot prove it owns is left in place"
        );
        assert!(!intent_path.is_file(), "the dead intent is consumed");
        assert_eq!(
            fs::symlink_metadata(&legacy_target).unwrap().ino(),
            fs::symlink_metadata(&legacy_link).unwrap().ino(),
            "the legacy link is still a link of its own target"
        );
    }

    /// A pre-existing empty directory at a recorded namespace path survives recovery.
    ///
    /// A name, an owner and a mode are not ownership: a directory can carry the exact generated
    /// name, belong to this user and be `0700` without ever having been created by the transaction
    /// that recorded the name. The schema-3 intent records an unguessable token written inside each
    /// directory the transaction created, and recovery removes a directory only when it holds
    /// *that* token and nothing else. Every other shape below is left exactly as it is found: the
    /// cost of leaving an uncertain directory is one hidden name, the cost of guessing wrong is the
    /// caller's data.
    #[cfg(unix)]
    #[test]
    fn a_preexisting_empty_namespace_at_a_recorded_path_is_never_removed() {
        let directory = tempfile::tempdir().unwrap();
        let cache_root = directory.path().join("cache");
        let _cache = Cache::open(&cache_root).unwrap();
        let destination = directory.path().join("a.txt");
        fs::write(&destination, b"user-a").unwrap();

        let dead_pid = 2_147_483_646_u32;
        assert!(
            !process_is_alive(dead_pid),
            "fixture pid must be dead for this test"
        );
        let namespace_for = |sequence: u64| {
            directory.path().join(format!(
                "{RESTORE_BACKUP_PREFIX}{dead_pid}.{sequence}{RESTORE_BACKUP_DIRECTORY_SUFFIX}"
            ))
        };
        // Generated name, current owner, mode 0700, empty, and no token inside it.
        let empty = namespace_for(1);
        create_private_directory(&empty).unwrap();
        // Generated name and a token file, but a token this intent never recorded.
        let foreign_token = namespace_for(2);
        create_private_directory(&foreign_token).unwrap();
        write_backup_ownership_token(&foreign_token, "99999999999999999999999999999999").unwrap();
        // The recorded token, but the directory also holds someone else's content.
        let with_content = namespace_for(3);
        create_private_directory(&with_content).unwrap();
        write_backup_ownership_token(&with_content, "66666666666666666666666666666666").unwrap();
        fs::write(with_content.join("keep.txt"), b"keep").unwrap();
        // A directory this transaction established: recorded token, nothing else inside.
        let established = namespace_for(4);
        create_private_directory(&established).unwrap();
        write_backup_ownership_token(&established, "77777777777777777777777777777777").unwrap();

        let namespaces = [
            (&empty, "44444444444444444444444444444444"),
            (&foreign_token, "22222222222222222222222222222222"),
            (&with_content, "66666666666666666666666666666666"),
            (&established, "77777777777777777777777777777777"),
        ];
        let intent_path = cache_root.join(format!(
            "{RESTORE_INTENT_PREFIX}{dead_pid}{RESTORE_INTENT_SUFFIX}"
        ));
        fs::write(
            &intent_path,
            serde_json::to_vec(&RestoreIntent {
                version: RESTORE_INTENT_VERSION,
                pid: dead_pid,
                starttime: 1,
                destinations: vec![destination.clone()],
                backup_directories: namespaces
                    .iter()
                    .map(|(path, token)| BackupNamespace {
                        path: path.to_path_buf(),
                        token: token.to_string(),
                    })
                    .collect(),
                backups: Vec::new(),
            })
            .unwrap(),
        )
        .unwrap();

        let mut reopened = Cache::open(&cache_root).unwrap();
        assert!(reopened.consume_interrupted_restore());

        for (path, _) in namespaces.iter().take(3) {
            assert!(
                path.is_dir(),
                "recovery removed a directory it did not establish: {}",
                path.display()
            );
        }
        assert!(
            empty.read_dir().unwrap().next().is_none(),
            "the pre-existing empty directory must still exist and still be empty"
        );
        assert_eq!(fs::read(with_content.join("keep.txt")).unwrap(), b"keep");
        assert!(
            !established.exists(),
            "a directory holding exactly its recorded token is transaction-owned and removed"
        );
        assert!(!intent_path.is_file(), "the dead intent is consumed");
    }

    /// A schema-2 marker from the unqualified beta candidate is consumed and deletes nothing.
    ///
    /// Schema 2 recorded namespace directories and link identities but no per-directory ownership
    /// token, so no directory and no link can be proven to be the writer's. Such a marker is an
    /// interruption that is consumed without acting on anything it names.
    #[cfg(unix)]
    #[test]
    fn previous_schema_marker_is_consumed_without_deleting_anything() {
        let directory = tempfile::tempdir().unwrap();
        let cache_root = directory.path().join("cache");
        let _cache = Cache::open(&cache_root).unwrap();
        let destination = directory.path().join("a.txt");
        fs::write(&destination, b"user-a").unwrap();
        let identity = file_identity(&fs::symlink_metadata(&destination).unwrap());
        let dead_pid = 2_147_483_646_u32;
        let namespace = directory.path().join(format!(
            "{RESTORE_BACKUP_PREFIX}{dead_pid}.5{RESTORE_BACKUP_DIRECTORY_SUFFIX}"
        ));
        create_private_directory(&namespace).unwrap();
        let link = namespace.join("0");
        fs::hard_link(&destination, &link).unwrap();
        let marker = cache_root.join(format!(
            "{PREVIOUS_RESTORE_INTENT_PREFIX}{dead_pid}{RESTORE_INTENT_SUFFIX}"
        ));
        fs::write(
            &marker,
            format!(
                r#"{{"version":2,"pid":{dead_pid},"starttime":1,"destinations":["{}"],"backup_directories":["{}"],"backups":[{{"path":"{}","device":{},"inode":{}}}]}}"#,
                destination.display(),
                namespace.display(),
                link.display(),
                identity.0,
                identity.1
            ),
        )
        .unwrap();

        let mut reopened = Cache::open(&cache_root).unwrap();
        assert!(
            reopened.has_interrupted_restore(),
            "a schema-2 marker must be refused once, never ignored"
        );
        assert!(reopened.consume_interrupted_restore());
        assert!(!marker.is_file(), "the schema-2 marker is consumed");
        assert!(
            link.is_file(),
            "a schema-2 marker records no ownership token, so nothing it names may be deleted"
        );
        assert!(
            namespace.is_dir(),
            "a namespace cannot be proven to be the writer's without its token"
        );
        assert_eq!(link_count(&fs::symlink_metadata(&link).unwrap()), 2);
    }

    /// A pre-existing entry at the next planned namespace name is never adopted or deleted.
    ///
    /// Recovery protects a file that sits where a *future* transaction would put its namespace. The
    /// planner must also refuse to adopt it while restoring: the name is taken, so the restore
    /// moves to a fresh sequence, rewrites the intent before creating anything, and leaves both the
    /// squatter and the destination correct.
    #[cfg(unix)]
    #[test]
    fn a_preexisting_entry_at_the_planned_namespace_name_is_never_adopted() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let destination = directory.path().join("a.txt");
        fs::write(&destination, b"cached-a").unwrap();
        let artifacts = captured_outputs(&cache, &[(&destination, false)]);
        fs::write(&destination, b"user-a").unwrap();

        fault::force_backup_sequence(4_242);
        let squatter = backup_directory_for(directory.path(), 4_242);
        fs::write(&squatter, b"pre-existing unrelated file").unwrap();
        let result = cache.restore_outputs(&artifacts, RestorePolicy::default());
        fault::clear_forced_backup_sequence();
        result.unwrap();

        assert_eq!(fs::read(&destination).unwrap(), b"cached-a");
        assert_eq!(
            fs::read(&squatter).unwrap(),
            b"pre-existing unrelated file",
            "a pre-existing file at a generated name is not a backup namespace"
        );
        assert!(!cache.restore_intent_path().is_file());
        assert!(
            !backup_directory_for(directory.path(), 4_243).exists(),
            "the namespace of this restore is cleaned up"
        );
        assert_eq!(link_count(&fs::symlink_metadata(&destination).unwrap()), 1);
    }

    /// A schema-1 marker from an unreleased alpha build is consumed and deletes nothing.
    ///
    /// Its payload records bare paths and no identity, so it cannot prove that any file is a
    /// backup this transaction created. Refusing it as an interruption is the safe outcome; the
    /// marker is removed so it stops blocking reuse, and every path it names is left in place.
    #[cfg(unix)]
    #[test]
    fn legacy_schema_one_marker_is_consumed_without_deleting_anything() {
        let directory = tempfile::tempdir().unwrap();
        let cache_root = directory.path().join("cache");
        let _cache = Cache::open(&cache_root).unwrap();
        let destination = directory.path().join("a.txt");
        fs::write(&destination, b"user-a").unwrap();
        let legacy_link = directory
            .path()
            .join(format!("{RESTORE_BACKUP_PREFIX}1.0.0"));
        fs::hard_link(&destination, &legacy_link).unwrap();
        let dead_pid = 2_147_483_646_u32;
        let marker = cache_root.join(format!(
            "{LEGACY_RESTORE_INTENT_PREFIX}{dead_pid}{RESTORE_INTENT_SUFFIX}"
        ));
        fs::write(
            &marker,
            format!(
                r#"{{"version":1,"pid":{dead_pid},"starttime":1,"destinations":["{}"],"backups":["{}"]}}"#,
                destination.display(),
                legacy_link.display()
            ),
        )
        .unwrap();
        let mut reopened = Cache::open(&cache_root).unwrap();
        assert!(
            reopened.has_interrupted_restore(),
            "a schema-1 marker must be refused once, never ignored"
        );
        assert!(reopened.consume_interrupted_restore());
        assert!(!marker.is_file(), "the legacy marker is consumed");
        assert!(
            legacy_link.is_file(),
            "nothing a schema-1 marker names may be deleted: it records no identity"
        );
        assert_eq!(link_count(&fs::symlink_metadata(&legacy_link).unwrap()), 2);
    }

    #[test]
    fn leftover_intent_is_detected_on_open_and_consumable() {
        let directory = tempfile::tempdir().unwrap();
        let cache_root = directory.path().join("cache");
        let _cache = Cache::open(&cache_root).unwrap();
        // Simulate hard-kill of another pid: plant a dead-pid intent marker.
        let dead_pid = 2_147_483_646_u32;
        assert!(
            !process_is_alive(dead_pid),
            "fixture pid must be dead for this test"
        );
        let intent_path = cache_root.join(format!(
            "{RESTORE_INTENT_PREFIX}{dead_pid}{RESTORE_INTENT_SUFFIX}"
        ));
        fs::write(
            &intent_path,
            serde_json::to_vec(&RestoreIntent {
                version: RESTORE_INTENT_VERSION,
                pid: dead_pid,
                starttime: 1,
                destinations: vec![PathBuf::from("/tmp/synthetic")],
                backup_directories: Vec::new(),
                backups: Vec::new(),
            })
            .unwrap(),
        )
        .unwrap();
        let mut reopened = Cache::open(&cache_root).unwrap();
        assert!(reopened.has_interrupted_restore());
        assert!(reopened.consume_interrupted_restore());
        assert!(!reopened.has_interrupted_restore());
        assert!(!intent_path.is_file());
    }

    #[test]
    fn recycled_pid_intent_with_mismatched_starttime_is_interrupted() {
        let directory = tempfile::tempdir().unwrap();
        let cache_root = directory.path().join("cache");
        let _cache = Cache::open(&cache_root).unwrap();
        let live_pid = std::process::id();
        let real_start = process_starttime(live_pid).expect("self starttime");
        let intent_path = cache_root.join(format!(
            "{RESTORE_INTENT_PREFIX}{live_pid}{RESTORE_INTENT_SUFFIX}"
        ));
        // Simulate hard-kill then PID reuse: same pid, wrong starttime.
        fs::write(
            &intent_path,
            serde_json::to_vec(&RestoreIntent {
                version: RESTORE_INTENT_VERSION,
                pid: live_pid,
                starttime: real_start.saturating_add(1_000_000),
                destinations: vec![PathBuf::from("/tmp/synthetic")],
                backup_directories: Vec::new(),
                backups: Vec::new(),
            })
            .unwrap(),
        )
        .unwrap();
        let mut reopened = Cache::open(&cache_root).unwrap();
        assert!(
            reopened.has_interrupted_restore(),
            "PID reuse must not hide an interrupted restore"
        );
        assert!(reopened.consume_interrupted_restore());
        assert!(!intent_path.is_file());
    }

    #[test]
    fn legacy_intent_without_starttime_is_interrupted() {
        let directory = tempfile::tempdir().unwrap();
        let cache_root = directory.path().join("cache");
        let _cache = Cache::open(&cache_root).unwrap();
        let live_pid = std::process::id();
        let intent_path = cache_root.join(format!(
            "{RESTORE_INTENT_PREFIX}{live_pid}{RESTORE_INTENT_SUFFIX}"
        ));
        // Pre-starttime markers omit the field (serde default 0) → fail closed.
        fs::write(
            &intent_path,
            format!(r#"{{"version":1,"pid":{live_pid},"destinations":["/tmp/synthetic"]}}"#),
        )
        .unwrap();
        let mut reopened = Cache::open(&cache_root).unwrap();
        assert!(reopened.has_interrupted_restore());
        assert!(reopened.consume_interrupted_restore());
        assert!(!intent_path.is_file());
    }

    #[test]
    fn live_peer_intent_does_not_count_as_interrupted() {
        let directory = tempfile::tempdir().unwrap();
        let cache_root = directory.path().join("cache");
        let cache = Cache::open(&cache_root).unwrap();
        let outputs = [OutputArtifact {
            path: PathBuf::from("out.txt"),
            kind: OutputKind::File,
            content: None,
            unix_file_type: Some(0o100000),
            permission: None,
            unix_mode: None,
            unix_uid: None,
            unix_gid: None,
            unix_accessed_ns: None,
            unix_modified_ns: None,
            artifact_version: OUTPUT_ARTIFACT_VERSION,
            allows_create: true,
        }];
        // A relative path with no ancestor: this test only needs the plan and the intent, so the
        // validated state is absence, exactly as a validation that found no destination records.
        let validated = vec![ValidatedDestination {
            path: PathBuf::from("out.txt"),
            state: None,
        }];
        let plan = BackupPlan::plan(&outputs, &validated).unwrap();
        cache.write_restore_intent(&outputs, &plan).unwrap();
        // Same-process intent is live; a fresh open must not treat it as a dead writer.
        let reopened = Cache::open(&cache_root).unwrap();
        assert!(!reopened.has_interrupted_restore());
        cache.clear_restore_intent().unwrap();
    }

    #[test]
    fn mixed_file_and_deletion_restoration_rolls_both_back() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let created = directory.path().join("created.txt");
        let deleted = directory.path().join("deleted.txt");
        let failing = directory.path().join("failing.txt");
        fs::write(&created, b"cached-created").unwrap();
        fs::write(&deleted, b"cached-deleted").unwrap();
        fs::write(&failing, b"cached-failing").unwrap();
        let artifacts = vec![
            output_from_path(&cache, &created, false, true).unwrap(),
            output_from_path(&cache, &deleted, true, false).unwrap(),
            output_from_path(&cache, &failing, false, true).unwrap(),
        ];
        fs::remove_file(&created).unwrap();
        fs::write(&deleted, b"user-deleted").unwrap();
        fs::write(&failing, b"user-failing").unwrap();
        fault::arm(failing.clone());
        assert!(cache
            .restore_outputs(&artifacts, RestorePolicy::default())
            .is_err());
        fault::disarm();
        // The re-created file was removed again and the deleted file was put back.
        assert!(!created.exists());
        assert_eq!(fs::read(&deleted).unwrap(), b"user-deleted");
        assert_eq!(fs::read(&failing).unwrap(), b"user-failing");
        assert_eq!(temporary_files(directory.path()), 0);
    }

    #[test]
    fn a_corrupt_object_fails_before_any_destination_is_touched() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let first = directory.path().join("a.txt");
        let second = directory.path().join("b.txt");
        fs::write(&first, b"cached-a").unwrap();
        fs::write(&second, b"cached-b").unwrap();
        let artifacts = captured_outputs(&cache, &[(&first, false), (&second, false)]);
        let corrupted = artifacts[1].content.unwrap();
        fs::write(
            directory
                .path()
                .join("cache")
                .join("objects")
                .join(corrupted.to_string()),
            b"tampered",
        )
        .unwrap();
        fs::write(&first, b"user-a").unwrap();
        fs::write(&second, b"user-b").unwrap();
        assert!(matches!(
            cache.restore_outputs(&artifacts, RestorePolicy::default()),
            Err(CacheError::CorruptObject { .. })
        ));
        assert_eq!(fs::read(&first).unwrap(), b"user-a");
        assert_eq!(fs::read(&second).unwrap(), b"user-b");
    }

    #[test]
    fn a_symlink_substituted_before_the_swap_cannot_redirect_the_write() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let output = directory.path().join("output.txt");
        let victim = directory.path().join("victim.txt");
        fs::write(&output, b"cached").unwrap();
        fs::write(&victim, b"victim").unwrap();
        let artifact = output_from_path(&cache, &output, false, true).unwrap();
        let staged = cache.stage_output(&artifact).unwrap();
        // The substitution happens after validation and staging, immediately before the
        // swap. rename(2) replaces the link itself instead of following it.
        fs::remove_file(&output).unwrap();
        std::os::unix::fs::symlink(&victim, &output).unwrap();
        apply_output(&artifact, staged, None).unwrap().unwrap();
        assert_eq!(fs::read(&victim).unwrap(), b"victim");
        assert_eq!(fs::read(&output).unwrap(), b"cached");
        assert!(!fs::symlink_metadata(&output)
            .unwrap()
            .file_type()
            .is_symlink());
    }

    #[test]
    fn deleting_a_path_replaced_by_a_directory_fails_closed() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("gone.txt");
        fs::write(&path, b"gone").unwrap();
        let artifact = output_from_path(&cache, &path, true, false).unwrap();
        fs::remove_file(&path).unwrap();
        fs::create_dir(&path).unwrap();
        assert!(matches!(
            cache.restore_outputs(&[artifact], RestorePolicy::default()),
            Err(CacheError::OutputPrecondition { .. })
        ));
        assert!(
            path.is_dir(),
            "the replacement directory must be left alone"
        );
    }

    #[test]
    fn a_second_attempt_after_a_failed_restoration_recovers() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let first = directory.path().join("a.txt");
        let second = directory.path().join("b.txt");
        fs::write(&first, b"cached-a").unwrap();
        fs::write(&second, b"cached-b").unwrap();
        let artifacts = captured_outputs(&cache, &[(&first, false), (&second, false)]);
        fs::write(&first, b"user-a").unwrap();
        fs::write(&second, b"user-b").unwrap();
        fault::arm(second.clone());
        assert!(cache
            .restore_outputs(&artifacts, RestorePolicy::default())
            .is_err());
        fault::disarm();
        cache
            .restore_outputs(&artifacts, RestorePolicy::default())
            .unwrap();
        assert_eq!(fs::read(&first).unwrap(), b"cached-a");
        assert_eq!(fs::read(&second).unwrap(), b"cached-b");
        assert_eq!(temporary_files(directory.path()), 0);
    }

    #[test]
    fn legacy_artifact_without_a_schema_version_fails_closed() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"user").unwrap();
        let artifact = OutputArtifact {
            path: path.clone(),
            kind: OutputKind::File,
            content: Some(cache.put_bytes(b"cached").unwrap()),
            unix_file_type: Some(0o100000),
            permission: None,
            unix_mode: Some(0o600),
            unix_uid: Some(0),
            unix_gid: Some(0),
            unix_accessed_ns: Some(1),
            unix_modified_ns: Some(1),
            artifact_version: OUTPUT_ARTIFACT_VERSION,
            allows_create: true,
        };
        let mut encoded = serde_json::to_value(&artifact).unwrap();
        encoded.as_object_mut().unwrap().remove("artifact_version");
        let legacy: OutputArtifact = serde_json::from_value(encoded).unwrap();
        assert_eq!(
            legacy.artifact_version, 0,
            "absent field must decode as legacy"
        );
        assert!(matches!(
            cache.restore_outputs(&[legacy], RestorePolicy::default()),
            Err(CacheError::OutputPrecondition { .. })
        ));
        assert_eq!(fs::read(&path).unwrap(), b"user");
        assert_eq!(temporary_files(directory.path()), 0);
    }

    #[test]
    fn a_version_two_file_artifact_without_complete_metadata_fails_closed() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"cached").unwrap();
        let mut artifact = output_from_path(&cache, &path, false, true).unwrap();
        artifact.unix_accessed_ns = None;
        fs::write(&path, b"user").unwrap();
        assert!(matches!(
            cache.restore_outputs(&[artifact], RestorePolicy::default()),
            Err(CacheError::OutputPrecondition { .. })
        ));
        assert_eq!(fs::read(&path).unwrap(), b"user");
        assert_eq!(temporary_files(directory.path()), 0);
    }

    #[test]
    fn a_deletion_artifact_with_metadata_fails_closed() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("gone.txt");
        fs::write(&path, b"gone").unwrap();
        let mut artifact = output_from_path(&cache, &path, true, false).unwrap();
        artifact.unix_mode = Some(0o644);
        fs::remove_file(&path).unwrap();
        assert!(matches!(
            cache.restore_outputs(&[artifact], RestorePolicy::default()),
            Err(CacheError::OutputPrecondition { .. })
        ));
        assert!(!path.exists());
        assert_eq!(temporary_files(directory.path()), 0);
    }

    // --- TJ-RESTORE-001: the opt-in elision of an identical destination ---------------------- #

    #[cfg(unix)]
    fn eliding() -> RestorePolicy<'static> {
        RestorePolicy {
            elide_identical: true,
            observed_metadata_paths: &[],
        }
    }

    #[cfg(unix)]
    fn inode_of(path: &Path) -> u64 {
        use std::os::unix::fs::MetadataExt;
        fs::symlink_metadata(path).unwrap().ino()
    }

    #[cfg(unix)]
    fn writable(path: &Path) -> fs::File {
        fs::OpenOptions::new().write(true).open(path).unwrap()
    }

    #[cfg(unix)]
    fn timestamp_ns(path: &Path, accessed: bool) -> i128 {
        use std::os::unix::fs::MetadataExt;
        let metadata = fs::symlink_metadata(path).unwrap();
        if accessed {
            nanos(metadata.atime(), metadata.atime_nsec())
        } else {
            nanos(metadata.mtime(), metadata.mtime_nsec())
        }
    }

    #[cfg(unix)]
    fn recorded_modified(output: &OutputArtifact) -> std::time::SystemTime {
        use std::time::{Duration, UNIX_EPOCH};
        let value = u64::try_from(output.unix_modified_ns.unwrap()).unwrap();
        UNIX_EPOCH + Duration::from_nanos(value)
    }

    /// The measured opportunity: the destination already holds the recorded post-state.
    ///
    /// The first restore materializes, as every hit does today. The second one compares and does
    /// not rewrite: the inode is the same one, and the access time the comparison read itself moved
    /// is re-applied from the record.
    #[cfg(unix)]
    #[test]
    fn an_output_that_already_matches_the_recorded_post_state_is_not_rewritten() {
        use std::time::{Duration, UNIX_EPOCH};
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        cache
            .restore_outputs(std::slice::from_ref(&artifact), RestorePolicy::default())
            .unwrap();
        // Move only the access time: it is not a comparison field, because the comparison read
        // moves it whatever the record says.
        writable(&path)
            .set_times(
                fs::FileTimes::new().set_accessed(UNIX_EPOCH + Duration::from_secs(1_000_000)),
            )
            .unwrap();
        assert_ne!(Some(timestamp_ns(&path, true)), artifact.unix_accessed_ns);
        let inode = inode_of(&path);
        let outcome = cache
            .restore_outputs(std::slice::from_ref(&artifact), eliding())
            .unwrap();
        assert_eq!(outcome.elided, 1, "{outcome:?}");
        assert_eq!(outcome.compared, 1, "{outcome:?}");
        assert_eq!(outcome.materialized, 0, "{outcome:?}");
        assert_eq!(
            inode_of(&path),
            inode,
            "a skipped restore must not replace the inode"
        );
        // Checked before the content is read: a read of the file moves the access time again
        // (`relatime`, because the recorded access time is older than the modification time), so
        // the re-applied value is observable only until the workspace is read.
        assert_eq!(Some(timestamp_ns(&path, false)), artifact.unix_modified_ns);
        assert_eq!(
            Some(timestamp_ns(&path, true)),
            artifact.unix_accessed_ns,
            "the access time must be re-applied from the record, not compared"
        );
        assert_eq!(fs::read(&path).unwrap(), b"recorded-post-state");
        assert!(!cache.restore_intent_path().is_file());
        assert_eq!(temporary_files(directory.path()), 0);
    }

    /// One differing permission field is enough to restore.
    #[cfg(unix)]
    #[test]
    fn a_destination_whose_permission_bits_differ_is_restored() {
        use std::os::unix::fs::PermissionsExt;
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        cache
            .restore_outputs(std::slice::from_ref(&artifact), RestorePolicy::default())
            .unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        let inode = inode_of(&path);
        let outcome = cache
            .restore_outputs(std::slice::from_ref(&artifact), eliding())
            .unwrap();
        assert_eq!(outcome.elided, 0, "{outcome:?}");
        assert_eq!(outcome.compared, 0, "{outcome:?}");
        assert_eq!(outcome.materialized, 1, "{outcome:?}");
        assert_ne!(inode_of(&path), inode);
        assert_eq!(
            fs::symlink_metadata(&path).unwrap().permissions().mode() & 0o7777,
            artifact.unix_mode.unwrap()
        );
    }

    /// A same-size rewrite whose modification time was put back cannot be trusted from the stat:
    /// the content digest is the only sound comparison, and the read must be paid for it.
    #[cfg(unix)]
    #[test]
    fn a_same_size_destination_with_different_content_is_restored() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        cache
            .restore_outputs(std::slice::from_ref(&artifact), RestorePolicy::default())
            .unwrap();
        let replaced = b"recorDed-post-state";
        assert_eq!(replaced.len(), b"recorded-post-state".len());
        fs::write(&path, replaced).unwrap();
        writable(&path)
            .set_times(fs::FileTimes::new().set_modified(recorded_modified(&artifact)))
            .unwrap();
        assert_eq!(Some(timestamp_ns(&path, false)), artifact.unix_modified_ns);
        let outcome = cache
            .restore_outputs(std::slice::from_ref(&artifact), eliding())
            .unwrap();
        assert_eq!(outcome.compared, 1, "{outcome:?}");
        assert_eq!(outcome.elided, 0, "{outcome:?}");
        assert_eq!(outcome.materialized, 1, "{outcome:?}");
        assert_eq!(fs::read(&path).unwrap(), b"recorded-post-state");
    }

    /// The timestamp rule: a modification time the record does not own cannot be re-applied by an
    /// elision, so the file is restored.
    #[cfg(unix)]
    #[test]
    fn a_destination_whose_modification_time_differs_is_restored() {
        use std::time::{Duration, UNIX_EPOCH};
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        cache
            .restore_outputs(std::slice::from_ref(&artifact), RestorePolicy::default())
            .unwrap();
        writable(&path)
            .set_times(
                fs::FileTimes::new().set_modified(UNIX_EPOCH + Duration::from_secs(1_000_000)),
            )
            .unwrap();
        assert_ne!(Some(timestamp_ns(&path, false)), artifact.unix_modified_ns);
        let outcome = cache
            .restore_outputs(std::slice::from_ref(&artifact), eliding())
            .unwrap();
        assert_eq!(outcome.elided, 0, "{outcome:?}");
        assert_eq!(outcome.materialized, 1, "{outcome:?}");
        assert_eq!(Some(timestamp_ns(&path, false)), artifact.unix_modified_ns);
    }

    /// The `ctime` rule: `FileFingerprint` compares `ctime` and the inode number, and no hit of any
    /// kind reproduces either. A record that guards this path's metadata therefore never has it
    /// skipped, even when every compared field matches.
    #[cfg(unix)]
    #[test]
    fn an_output_the_record_observes_the_metadata_of_is_never_elided() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        cache
            .restore_outputs(std::slice::from_ref(&artifact), RestorePolicy::default())
            .unwrap();
        let inode = inode_of(&path);
        let policy = RestorePolicy {
            elide_identical: true,
            observed_metadata_paths: std::slice::from_ref(&path),
        };
        let outcome = cache
            .restore_outputs(std::slice::from_ref(&artifact), policy)
            .unwrap();
        assert_eq!(outcome.elided, 0, "{outcome:?}");
        assert_eq!(outcome.compared, 0, "{outcome:?}");
        assert_eq!(outcome.materialized, 1, "{outcome:?}");
        assert_ne!(inode_of(&path), inode);
        assert_eq!(fs::read(&path).unwrap(), b"recorded-post-state");
    }

    /// Without the opt-in, an identical destination is rewritten exactly as before: a new inode,
    /// the same recorded bytes and the same recorded timestamps.
    #[cfg(unix)]
    #[test]
    fn without_the_opt_in_an_identical_destination_is_rewritten_as_before() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        cache
            .restore_outputs(std::slice::from_ref(&artifact), RestorePolicy::default())
            .unwrap();
        let inode = inode_of(&path);
        let outcome = cache
            .restore_outputs(std::slice::from_ref(&artifact), RestorePolicy::default())
            .unwrap();
        assert_eq!(outcome.elided, 0, "{outcome:?}");
        assert_eq!(outcome.compared, 0, "{outcome:?}");
        assert_eq!(outcome.materialized, 1, "{outcome:?}");
        assert_ne!(inode_of(&path), inode, "the default path always rewrites");
        assert_eq!(Some(timestamp_ns(&path, false)), artifact.unix_modified_ns);
        assert_eq!(Some(timestamp_ns(&path, true)), artifact.unix_accessed_ns);
        assert_eq!(fs::read(&path).unwrap(), b"recorded-post-state");
    }

    // --- TJ-RESTORE-001: the fields without a test of their own ----------------------------- #

    /// The comparison's two answers that matter to a caller: it matched, or it refused.
    #[cfg(unix)]
    fn comparison_matches(cache: &Cache, output: &OutputArtifact) -> bool {
        matches!(
            cache.destination_matches_post_state(output, &[]),
            PostStateComparison::Identical { .. }
        )
    }

    #[cfg(unix)]
    fn comparison_refuses(cache: &Cache, output: &OutputArtifact) -> bool {
        matches!(
            cache.destination_matches_post_state(output, &[]),
            PostStateComparison::NotApplicable
        )
    }

    /// `uid` and `gid` are compared against the record: a destination that is otherwise identical
    /// but owned differently is not the recorded post-state. Checked on the comparison directly,
    /// because a destination with a foreign owner cannot be restored without `CAP_CHOWN` and this
    /// test must not depend on running as root.
    #[cfg(unix)]
    #[test]
    fn the_comparison_refuses_a_destination_with_a_different_owner_or_group() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        assert!(comparison_matches(&cache, &artifact));
        let mut other_owner = artifact.clone();
        other_owner.unix_uid = artifact.unix_uid.map(|uid| uid.wrapping_add(1));
        assert!(comparison_refuses(&cache, &other_owner), "uid");
        let mut other_group = artifact.clone();
        other_group.unix_gid = artifact.unix_gid.map(|gid| gid.wrapping_add(1));
        assert!(comparison_refuses(&cache, &other_group), "gid");
    }

    /// The restore's published inode has one link, so a destination that has another name is not
    /// the state a restore would publish.
    #[cfg(unix)]
    #[test]
    fn the_comparison_refuses_a_destination_with_a_second_link() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        assert!(comparison_matches(&cache, &artifact));
        fs::hard_link(&path, directory.path().join("second-name.bin")).unwrap();
        assert!(comparison_refuses(&cache, &artifact));
    }

    /// The recorded file type is a regular file; a destination that is now a directory is not the
    /// recorded post-state.
    #[cfg(unix)]
    #[test]
    fn the_comparison_refuses_a_destination_that_is_not_a_regular_file() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        assert!(comparison_matches(&cache, &artifact));
        fs::remove_file(&path).unwrap();
        fs::create_dir(&path).unwrap();
        assert!(comparison_refuses(&cache, &artifact));
    }

    /// N10: a destination swapped for a FIFO between `validate_output_precondition` and the
    /// comparison open must be refused, not waited on. `open(O_RDONLY)` on a FIFO blocks until a
    /// writer opens it, so the comparison open carries `O_NONBLOCK`; the `fstat` that follows
    /// refuses the FIFO as not a regular file. The call runs on its own thread and is collected with
    /// a timeout, so removing `O_NONBLOCK` fails this test instead of hanging the suite.
    #[cfg(unix)]
    #[test]
    fn a_destination_swapped_for_a_fifo_is_refused_without_waiting() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        assert!(comparison_matches(&cache, &artifact));
        fs::remove_file(&path).unwrap();
        use std::os::unix::ffi::OsStrExt;
        let name = std::ffi::CString::new(path.as_os_str().as_bytes()).unwrap();
        // SAFETY: `name` is a NUL-terminated path in a directory this test owns, and `mkfifo` reads
        // only that string and its mode.
        assert_eq!(unsafe { libc::mkfifo(name.as_ptr(), 0o600) }, 0);
        let (sender, receiver) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let _ = sender.send(comparison_refuses(&cache, &artifact));
        });
        let refused = receiver
            .recv_timeout(std::time::Duration::from_secs(10))
            .expect("the comparison open waited on the FIFO: it must carry O_NONBLOCK");
        assert!(refused, "a FIFO destination must be refused, not compared");
    }

    #[cfg(unix)]
    fn run_with_timeout<T: Send + 'static>(f: impl FnOnce() -> T + Send + 'static) -> T {
        let (sender, receiver) = std::sync::mpsc::channel();
        let handle = std::thread::spawn(move || {
            let _ = sender.send(f());
        });
        match receiver.recv_timeout(std::time::Duration::from_secs(10)) {
            Ok(result) => {
                handle.join().unwrap();
                result
            }
            Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {
                panic!("the restore waited on a FIFO: the validation open must carry O_NONBLOCK");
            }
            Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                handle.join().unwrap();
                unreachable!("the worker exited without sending a result")
            }
        }
    }

    /// A supported regular destination still passes validation and is restored or elided exactly
    /// as before, and an absent create-path destination still passes when creation is allowed.
    #[cfg(unix)]
    #[test]
    fn a_supported_regular_destination_passes_the_writable_open_validation() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        fs::write(&path, b"user").unwrap();
        cache
            .restore_outputs(std::slice::from_ref(&artifact), RestorePolicy::default())
            .unwrap();
        assert_eq!(fs::read(&path).unwrap(), b"recorded-post-state");
        let outcome = cache
            .restore_outputs(std::slice::from_ref(&artifact), eliding())
            .unwrap();
        assert_eq!(outcome.elided, 1, "{outcome:?}");
        fs::remove_file(&path).unwrap();
        cache
            .restore_outputs(std::slice::from_ref(&artifact), RestorePolicy::default())
            .unwrap();
        assert_eq!(fs::read(&path).unwrap(), b"recorded-post-state");
    }

    /// Unsupported objects already at the destination are refused by `lstat` before the writable
    /// open, for the default restore and the eliding policy, without waiting.
    #[cfg(unix)]
    #[test]
    fn unsupported_destination_objects_are_refused_before_the_writable_open() {
        use std::os::unix::fs::FileTypeExt;
        for object in ["directory", "symlink", "fifo"] {
            let reason = run_with_timeout(move || {
                let directory = tempfile::tempdir().unwrap();
                let cache = Cache::open(directory.path().join("cache")).unwrap();
                let path = directory.path().join("out.bin");
                fs::write(&path, b"recorded-post-state").unwrap();
                let artifact = output_from_path(&cache, &path, false, true).unwrap();
                fs::remove_file(&path).unwrap();
                match object {
                    "directory" => fs::create_dir(&path).unwrap(),
                    "symlink" => {
                        let target = directory.path().join("target.bin");
                        fs::write(&target, b"target").unwrap();
                        std::os::unix::fs::symlink(&target, &path).unwrap();
                    }
                    "fifo" => {
                        use std::os::unix::ffi::OsStrExt;
                        let name = std::ffi::CString::new(path.as_os_str().as_bytes()).unwrap();
                        assert_eq!(unsafe { libc::mkfifo(name.as_ptr(), 0o600) }, 0);
                    }
                    _ => unreachable!(),
                }
                let mut reason = String::new();
                for policy in [RestorePolicy::default(), eliding()] {
                    let error = cache
                        .restore_outputs(std::slice::from_ref(&artifact), policy)
                        .expect_err("an unsupported destination object must be refused");
                    assert!(error.to_string().contains("not a regular file"), "{error}");
                    reason = error.to_string();
                }
                let metadata = fs::symlink_metadata(&path).unwrap();
                match object {
                    "directory" => assert!(metadata.is_dir()),
                    "symlink" => assert!(metadata.file_type().is_symlink()),
                    "fifo" => assert!(metadata.file_type().is_fifo()),
                    _ => unreachable!(),
                }
                reason
            });
            assert!(reason.contains("not a regular file"), "{reason}");
        }
    }

    /// Issue #93: a FIFO swapped in between `lstat` and the writable open has no reader, so
    /// `open(O_WRONLY)` would wait forever. The validation open must carry `O_NONBLOCK` and refuse
    /// without waiting on both the default and the eliding path.
    #[cfg(unix)]
    #[test]
    fn a_fifo_swapped_before_the_writable_open_is_refused_without_waiting() {
        use std::os::unix::fs::FileTypeExt;
        for policy in [RestorePolicy::default(), eliding()] {
            let reason = run_with_timeout(move || {
                let directory = tempfile::tempdir().unwrap();
                let cache = Cache::open(directory.path().join("cache")).unwrap();
                let path = directory.path().join("out.bin");
                fs::write(&path, b"recorded-post-state").unwrap();
                let artifact = output_from_path(&cache, &path, false, true).unwrap();
                fault::arm_fifo_swap_after_lstat(path.clone(), false);
                let result = cache.restore_outputs(std::slice::from_ref(&artifact), policy);
                fault::disarm();
                let error =
                    result.expect_err("a FIFO swapped in before the writable open must be refused");
                assert!(
                    fs::symlink_metadata(&path).unwrap().file_type().is_fifo(),
                    "the refusal must leave the FIFO in place"
                );
                error.to_string()
            });
            assert!(
                reason.contains("the original writable open would fail"),
                "{reason}"
            );
        }
    }

    /// Issue #93: a FIFO with a reader lets `open(O_WRONLY)` succeed. The validation itself must
    /// still refuse it because the descriptor is not the single-link regular file `lstat`
    /// inspected, rather than depending only on an open error. This calls the validation directly
    /// so it does not reach the separate path-based inspection probes.
    #[cfg(unix)]
    #[test]
    fn a_fifo_that_opens_before_the_writable_open_is_refused_by_descriptor_identity() {
        use std::os::unix::fs::FileTypeExt;
        let reason = run_with_timeout(move || {
            let directory = tempfile::tempdir().unwrap();
            let cache = Cache::open(directory.path().join("cache")).unwrap();
            let path = directory.path().join("out.bin");
            fs::write(&path, b"recorded-post-state").unwrap();
            let artifact = output_from_path(&cache, &path, false, true).unwrap();
            fault::arm_fifo_swap_after_lstat(path.clone(), true);
            let result = validate_output_precondition(&artifact);
            fault::disarm();
            let error =
                result.expect_err("a FIFO swapped in before the writable open must be refused");
            assert!(
                fs::symlink_metadata(&path).unwrap().file_type().is_fifo(),
                "the refusal must leave the FIFO in place"
            );
            error.to_string()
        });
        assert!(
            reason.contains("writable open did not return the single-link regular file"),
            "{reason}"
        );
    }

    /// Issue #126: the path-based inode-flag probes must open with `O_NONBLOCK | O_NOFOLLOW`, check
    /// the opened descriptor's type and identity, and refuse a non-regular replacement without
    /// waiting. The calls run on a worker thread with a timeout so a missing flag fails the test
    /// instead of hanging the suite.
    #[cfg(unix)]
    fn create_fifo_for_test(path: &Path) {
        use std::os::unix::ffi::OsStrExt;
        let name = std::ffi::CString::new(path.as_os_str().as_bytes()).unwrap();
        // SAFETY: `name` is a NUL-terminated path in a directory this test owns, and `mkfifo` reads
        // only that string and its mode.
        assert_eq!(unsafe { libc::mkfifo(name.as_ptr(), 0o600) }, 0);
    }

    #[cfg(unix)]
    #[test]
    fn capturing_a_fifo_output_is_refused_without_waiting() {
        let reason = run_with_timeout(|| {
            let directory = tempfile::tempdir().unwrap();
            let cache = Cache::open(directory.path().join("cache")).unwrap();
            let path = directory.path().join("out.fifo");
            create_fifo_for_test(&path);
            let error = output_from_path_with_permission(&cache, &path, false, true, None)
                .expect_err("a FIFO output must be refused, not waited on");
            assert!(
                matches!(error, CacheError::OutputPrecondition { .. }),
                "{error:?}"
            );
            error.to_string()
        });
        assert!(reason.contains("not a regular file"), "{reason}");
    }

    #[cfg(unix)]
    #[test]
    fn destination_inspection_refuses_a_fifo_without_waiting() {
        let reason = run_with_timeout(|| {
            let directory = tempfile::tempdir().unwrap();
            let cache = Cache::open(directory.path().join("cache")).unwrap();
            let path = directory.path().join("out.bin");
            fs::write(&path, b"previous").unwrap();
            let artifact = output_from_path(&cache, &path, false, true).unwrap();
            let metadata = fs::symlink_metadata(&path).unwrap();
            fs::remove_file(&path).unwrap();
            create_fifo_for_test(&path);
            let error = validate_destination_inspection(&artifact, Some(&metadata))
                .expect_err("a FIFO destination must be refused, not waited on");
            assert!(
                matches!(error, CacheError::OutputPrecondition { .. }),
                "{error:?}"
            );
            error.to_string()
        });
        assert!(reason.contains("not a regular file"), "{reason}");
    }

    #[cfg(unix)]
    #[test]
    fn destination_inspection_passes_a_regular_file_and_refuses_a_replacement_inode() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"previous").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        let metadata = fs::symlink_metadata(&path).unwrap();
        validate_destination_inspection(&artifact, Some(&metadata))
            .expect("an unchanged regular file must pass the inode-flag probe");
        let replacement = directory.path().join("replacement.bin");
        fs::write(&replacement, b"foreign").unwrap();
        fs::rename(&replacement, &path).unwrap();
        let error = validate_destination_inspection(&artifact, Some(&metadata))
            .expect_err("a different inode must not be accepted as the inspected object");
        assert!(format!("{error}").contains("inspected inode"), "{error}");
    }

    #[cfg(unix)]
    #[test]
    fn destination_inspection_refuses_a_symlink_replacement() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"previous").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        let metadata = fs::symlink_metadata(&path).unwrap();
        let target = directory.path().join("target.bin");
        fs::write(&target, b"target").unwrap();
        fs::remove_file(&path).unwrap();
        std::os::unix::fs::symlink(&target, &path).unwrap();
        let error = validate_destination_inspection(&artifact, Some(&metadata))
            .expect_err("a symlink replacement must not be followed by the inode-flag probe");
        assert!(
            format!("{error}").contains("inode-flag probe failed"),
            "{error}"
        );
    }

    /// The record stores no size, so the CAS object's length is the recorded size. A destination of
    /// a different size is refused before the digest is computed.
    #[cfg(unix)]
    #[test]
    fn the_comparison_refuses_a_destination_of_a_different_size() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        assert!(comparison_matches(&cache, &artifact));
        let mut grown = fs::OpenOptions::new().append(true).open(&path).unwrap();
        grown.write_all(b"!").unwrap();
        drop(grown);
        assert!(comparison_refuses(&cache, &artifact));
    }

    /// A restore publishes the artifact written densely into a fresh inode. A destination that
    /// holds the same bytes and length but allocates no blocks for them publishes a different
    /// `st_blocks`, which a guarded `stat` compares, so it is restored rather than elided.
    #[cfg(unix)]
    #[test]
    fn the_comparison_refuses_a_sparse_destination_of_the_recorded_size() {
        use std::os::unix::fs::MetadataExt;
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        assert!(comparison_matches(&cache, &artifact));
        let length = u64::try_from(b"recorded-post-state".len()).unwrap();
        let hole = fs::OpenOptions::new().write(true).open(&path).unwrap();
        hole.set_len(0).unwrap();
        hole.set_len(length).unwrap();
        drop(hole);
        // `mtime` is a compared field, so put the recorded one back: the allocation must be the
        // only difference between this fixture and the record.
        writable(&path)
            .set_times(fs::FileTimes::new().set_modified(recorded_modified(&artifact)))
            .unwrap();
        let metadata = fs::symlink_metadata(&path).unwrap();
        assert_eq!(metadata.len(), length);
        assert_eq!(Some(timestamp_ns(&path, false)), artifact.unix_modified_ns);
        assert_eq!(metadata.blocks(), 0, "the fixture must allocate no blocks");
        assert!(comparison_refuses(&cache, &artifact));
    }

    /// A recorded deletion is applied, never elided: there is no post-state to compare.
    #[cfg(unix)]
    #[test]
    fn a_recorded_deletion_is_never_elided() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let mut deletion = output_from_path(&cache, &path, false, true).unwrap();
        deletion.kind = OutputKind::Deleted;
        deletion.content = None;
        deletion.unix_mode = None;
        deletion.unix_file_type = None;
        deletion.unix_uid = None;
        deletion.unix_gid = None;
        deletion.unix_accessed_ns = None;
        deletion.unix_modified_ns = None;
        deletion.allows_create = false;
        assert!(comparison_refuses(&cache, &deletion));
        fs::remove_file(&path).unwrap();
        let outcome = cache
            .restore_outputs(std::slice::from_ref(&deletion), eliding())
            .unwrap();
        assert_eq!(outcome.elided, 0, "{outcome:?}");
        assert_eq!(outcome.compared, 0, "{outcome:?}");
        assert_eq!(outcome.materialized, 1, "{outcome:?}");
        assert!(!path.exists());
    }

    /// The recorded post-state the comparison is given, built the way production builds it: the
    /// recorded size is the CAS object's length, not the destination's.
    #[cfg(unix)]
    fn recorded_post_state(cache: &Cache, output: &OutputArtifact) -> RecordedPostState {
        let content = output.content.expect("artifact must carry content");
        RecordedPostState {
            content,
            mode: output.unix_mode.unwrap(),
            file_type: output.unix_file_type.unwrap(),
            uid: output.unix_uid.unwrap(),
            gid: output.unix_gid.unwrap(),
            modified: output.unix_modified_ns.unwrap(),
            recorded_size: fs::metadata(cache.objects.join(content.to_string()))
                .unwrap()
                .len(),
        }
    }

    /// B1's name binding: the elision's last step must refuse a destination whose name no longer
    /// resolves to the inode the digest was read from. The replacement carries the same bytes, mode,
    /// owner and link count, so the inode check is the only thing that can refuse it.
    #[cfg(unix)]
    #[test]
    fn the_elided_name_must_still_name_the_descriptor_that_was_read() {
        use std::os::unix::fs::PermissionsExt;
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        cache
            .restore_outputs(std::slice::from_ref(&artifact), RestorePolicy::default())
            .unwrap();
        let state = recorded_post_state(&cache, &artifact);
        let descriptor = open_destination(&path).unwrap();
        let previous = (timestamp_ns(&path, true), timestamp_ns(&path, false));
        let candidate = ElisionCandidate {
            output: &artifact,
            descriptor,
            previous,
            recorded_size: state.recorded_size,
        };
        // Move the name the descriptor was opened by, and put a different inode at it with the same
        // content, mode and modification time.
        let aside = directory.path().join("aside.bin");
        fs::rename(&path, &aside).unwrap();
        fs::write(&path, b"recorded-post-state").unwrap();
        fs::set_permissions(
            &path,
            fs::Permissions::from_mode(artifact.unix_mode.unwrap()),
        )
        .unwrap();
        writable(&path)
            .set_times(fs::FileTimes::new().set_modified(recorded_modified(&artifact)))
            .unwrap();
        assert_ne!(
            file_identity(&fs::symlink_metadata(&path).unwrap()),
            file_identity(&fs::symlink_metadata(&aside).unwrap()),
            "the fixture must be a different inode, or the check has nothing to refuse"
        );
        let Err(CacheError::OutputPrecondition { reason, .. }) =
            apply_elided_post_state(&candidate)
        else {
            panic!("the replaced name must fail the elision");
        };
        let named = file_identity(&fs::symlink_metadata(&path).unwrap());
        let read = file_identity(&fs::symlink_metadata(&aside).unwrap());
        assert!(
            reason.contains(&format!("names inode {}:{}", named.0, named.1))
                && reason.contains(&format!("staged {}:{}", read.0, read.1)),
            "the inode check must be the refusal, and it must name both inodes: {reason}"
        );
        assert_eq!(fs::read(&aside).unwrap(), b"recorded-post-state");
    }

    /// The digest comes from the descriptor the comparison opened, not from a second lookup of the
    /// name. The name is moved aside after the open and a **same-size** replacement takes it, with
    /// the recorded mode and `mtime`, so every stat field still passes and only the bytes differ. A
    /// read through the name therefore reaches the digest and answers `Differs`, while the
    /// descriptor's bytes answer `Identical`. A different-length replacement (as this fixture used
    /// to be) is refused by the size bound before any digest is taken, and proves nothing about
    /// where the digest came from.
    #[cfg(unix)]
    #[test]
    fn the_digest_is_read_from_the_descriptor_not_from_the_name() {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        cache
            .restore_outputs(std::slice::from_ref(&artifact), RestorePolicy::default())
            .unwrap();
        let descriptor = open_destination(&path).unwrap();
        let aside = directory.path().join("aside.bin");
        fs::rename(&path, &aside).unwrap();
        // 19 bytes, like the recorded post-state, with one byte changed.
        fs::write(&path, b"recorded-post-statE").unwrap();
        fs::set_permissions(
            &path,
            fs::Permissions::from_mode(artifact.unix_mode.unwrap()),
        )
        .unwrap();
        writable(&path)
            .set_times(fs::FileTimes::new().set_modified(recorded_modified(&artifact)))
            .unwrap();
        let state = recorded_post_state(&cache, &artifact);
        let at_name = fs::symlink_metadata(&path).unwrap();
        assert_eq!(at_name.len(), state.recorded_size);
        assert!(
            post_state_mismatch(
                state.mode,
                state.file_type,
                state.uid,
                state.gid,
                state.recorded_size,
                &at_name,
            )
            .is_none(),
            "the replacement must pass the stat checks, or a name read would stop before the digest"
        );
        assert_eq!(
            nanos(at_name.mtime(), at_name.mtime_nsec()),
            state.modified,
            "the replacement must pass the mtime check, or a name read would stop before the digest"
        );
        assert_ne!(
            fs::read(&path).unwrap(),
            fs::read(&aside).unwrap(),
            "the fixture must give the name bytes the descriptor does not have"
        );
        assert!(matches!(
            compare_open_destination(&state, descriptor),
            PostStateComparison::Identical { .. }
        ));
    }

    /// The comparison read is bounded by the recorded size: a destination that grows while it is
    /// read is refused rather than hashed, and exactly the recorded size reads cleanly.
    #[cfg(unix)]
    #[test]
    fn the_comparison_read_refuses_a_destination_that_grows_past_its_recorded_size() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"recorded-post-state").unwrap();
        let oversized = match hash_descriptor(&fs::File::open(&path).unwrap(), 1) {
            Ok(_) => panic!("a file larger than the recorded size must be refused"),
            Err(error) => error,
        };
        assert_eq!(oversized.kind(), std::io::ErrorKind::InvalidData);
        assert!(oversized.to_string().contains("grew past"), "{oversized}");
        assert!(hash_descriptor(&fs::File::open(&path).unwrap(), 19).is_ok());
    }

    /// The class a failed fallback reports, pinned directly. A fallback that only refused a
    /// destination leaves an `OutputPrecondition`, which `tracejit-core` retraces exactly as it
    /// does on the default path; anything else becomes `RestorationRollback`, which core treats as
    /// fatal. Reporting the second as the first would let a hit be retraced over a workspace a
    /// restore may have left half written. Reverting the mapping to always build an
    /// `OutputPrecondition` fails the second half of this test.
    #[test]
    fn a_failed_fallback_keeps_the_class_it_failed_with() {
        let path = Path::new("work/out.bin");
        let elision = CacheError::OutputPrecondition {
            path: path.to_path_buf(),
            reason: "the timestamps could not be re-applied".into(),
        };
        let refusal = CacheError::OutputPrecondition {
            path: path.to_path_buf(),
            reason: "the restore cannot stage this output".into(),
        };
        let kept = elision_fallback_failure(path, &elision, &refusal, None);
        let CacheError::OutputPrecondition {
            path: named,
            reason,
        } = &kept
        else {
            panic!("a refused fallback must stay an output precondition: {kept:?}");
        };
        assert_eq!(named, path);
        assert!(
            reason.contains("the restore cannot stage this output")
                && reason.contains("the timestamps could not be re-applied")
                && reason.contains("were put back"),
            "{reason}"
        );

        let fatal = CacheError::Io {
            path: path.to_path_buf(),
            source: std::io::Error::other("the destination is read-only"),
        };
        let rollback = CacheError::Io {
            path: path.to_path_buf(),
            source: std::io::Error::other("the put-back failed"),
        };
        let converted = elision_fallback_failure(path, &elision, &fatal, Some(&rollback));
        let CacheError::RestorationRollback { reason } = &converted else {
            panic!("a non-precondition fallback must be fatal: {converted:?}");
        };
        assert!(reason.contains("the destination is read-only"), "{reason}");
        assert!(reason.contains("could not all be put back"), "{reason}");
        assert!(reason.contains("work/out.bin"), "{reason}");
    }

    /// B6: the `OutputPrecondition` arm must keep the path the *fallback* refused, not the path of
    /// the elided output whose elision failed. `tracejit-core` decides fatality from that path, and
    /// a refused recorded deletion stays fatal (`core/lib.rs:829-843`); with the elided output's
    /// path the refused deletion is retraced over the substituted path instead. The class test
    /// above cannot see this because it uses one path for both errors. The arm used the elided
    /// path before the fix, and this test fails on it.
    #[test]
    fn a_refused_fallback_names_the_path_the_fallback_refused() {
        let elided = Path::new("work/out.bin");
        let refused = Path::new("work/removed.bin");
        let elision = CacheError::OutputPrecondition {
            path: elided.to_path_buf(),
            reason: "the timestamps could not be re-applied".into(),
        };
        let deletion = CacheError::OutputPrecondition {
            path: refused.to_path_buf(),
            reason: "the path to delete is no longer the regular file the traced run removed"
                .into(),
        };
        let kept = elision_fallback_failure(elided, &elision, &deletion, None);
        let CacheError::OutputPrecondition { path, reason } = &kept else {
            panic!("a refused fallback must stay an output precondition: {kept:?}");
        };
        assert_eq!(
            path, refused,
            "the arm must keep the fallback's path, or core retraces a refused deletion"
        );
        assert_ne!(path, elided);
        assert!(
            reason.contains("the path to delete is no longer the regular file"),
            "{reason}"
        );
        assert!(
            reason.contains(&elided.display().to_string()),
            "the reason must still name the elided output that failed: {reason}"
        );
    }

    /// B2: one destination whose timestamps cannot be re-applied fails the elision, and the full
    /// restore that replaces it fails too (its staging refuses the same artifact). The outputs the
    /// elision already touched must then carry the timestamps they had before the comparison read,
    /// and the error must name both failures: the hit failed, so it must not leave half a
    /// post-state behind.
    #[cfg(unix)]
    #[test]
    fn a_failed_fallback_puts_back_the_timestamps_the_elision_applied() {
        use std::time::{Duration, UNIX_EPOCH};
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let first = directory.path().join("first.bin");
        let second = directory.path().join("second.bin");
        for path in [&first, &second] {
            fs::write(path, b"recorded-post-state").unwrap();
        }
        let first_artifact = output_from_path(&cache, &first, false, true).unwrap();
        let mut second_artifact = output_from_path(&cache, &second, false, true).unwrap();
        // A recorded access time before the Unix epoch cannot be re-applied. The access time is not
        // a compared field, so the second destination is still a comparison match whose elision
        // must then fail, and the full restore cannot stage it either.
        second_artifact.unix_accessed_ns = Some(-1);
        // The first destination's access time is deliberately not the recorded one: that is the
        // value the put-back has to restore.
        let earlier = UNIX_EPOCH + Duration::from_secs(1_000_000);
        writable(&first)
            .set_times(fs::FileTimes::new().set_accessed(earlier))
            .unwrap();
        let first_accessed = timestamp_ns(&first, true);
        let second_accessed = timestamp_ns(&second, true);
        assert_ne!(Some(first_accessed), first_artifact.unix_accessed_ns);
        let outcome = cache.restore_outputs(
            &[first_artifact.clone(), second_artifact.clone()],
            eliding(),
        );
        let Err(CacheError::OutputPrecondition { reason, .. }) = outcome else {
            panic!("the failed fallback must be an output precondition: {outcome:?}");
        };
        assert!(
            reason.contains("full restore") && reason.contains("put back"),
            "{reason}"
        );
        // Checked before any read: reading either file moves its access time again.
        assert_eq!(
            timestamp_ns(&first, true),
            first_accessed,
            "the first destination's pre-hit access time must be back"
        );
        assert_eq!(
            Some(timestamp_ns(&first, false)),
            first_artifact.unix_modified_ns
        );
        assert_eq!(
            timestamp_ns(&second, true),
            second_accessed,
            "the destination the elision never completed must carry its pre-read access time"
        );
        assert_eq!(fs::read(&first).unwrap(), b"recorded-post-state");
        assert_eq!(fs::read(&second).unwrap(), b"recorded-post-state");
    }

    /// One record through both policies, compared field by field. The elision must leave exactly
    /// the destination a full restore publishes, in every field a `stat` reports except the inode
    /// number and `ctime`, which neither path reproduces and no record names.
    #[cfg(unix)]
    #[test]
    fn one_record_through_both_policies_delivers_the_same_metadata() {
        use std::time::{Duration, UNIX_EPOCH};
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let restored_directory = directory.path().join("restored");
        let elided_directory = directory.path().join("elided");
        fs::create_dir(&restored_directory).unwrap();
        fs::create_dir(&elided_directory).unwrap();
        let restored_path = restored_directory.join("out.bin");
        let elided_path = elided_directory.join("out.bin");
        let fixed = UNIX_EPOCH + Duration::from_secs(1_700_000_000);
        for path in [&restored_path, &elided_path] {
            fs::write(path, b"recorded-post-state").unwrap();
            writable(path)
                .set_times(fs::FileTimes::new().set_accessed(fixed).set_modified(fixed))
                .unwrap();
        }
        let restored_artifact = output_from_path(&cache, &restored_path, false, true).unwrap();
        let elided_artifact = output_from_path(&cache, &elided_path, false, true).unwrap();
        assert_eq!(restored_artifact.content, elided_artifact.content);
        cache
            .restore_outputs(
                std::slice::from_ref(&restored_artifact),
                RestorePolicy::default(),
            )
            .unwrap();
        let outcome = cache
            .restore_outputs(std::slice::from_ref(&elided_artifact), eliding())
            .unwrap();
        assert_eq!(outcome.elided, 1, "{outcome:?}");
        // `stat` only, before any read: a read moves the access time on either path.
        let delivered = |path: &Path| {
            use std::os::unix::fs::MetadataExt;
            let metadata = fs::symlink_metadata(path).unwrap();
            (
                metadata.mode(),
                metadata.uid(),
                metadata.gid(),
                metadata.nlink(),
                metadata.len(),
                metadata.blocks(),
                metadata.atime(),
                metadata.atime_nsec(),
                metadata.mtime(),
                metadata.mtime_nsec(),
            )
        };
        assert_eq!(delivered(&restored_path), delivered(&elided_path));
        assert_ne!(
            inode_of(&restored_path),
            inode_of(&elided_path),
            "the known difference between the paths is the inode, and it is asserted, not hidden"
        );
        assert_eq!(
            fs::read(&elided_path).unwrap(),
            fs::read(&restored_path).unwrap()
        );
    }

    // --- The backup link: a lost destination is a refusal, not an abort ---------- #

    /// Backup links and private namespace directories a restore left in `directory`.
    fn backup_entries(directory: &Path) -> usize {
        fs::read_dir(directory)
            .unwrap()
            .filter_map(|entry| entry.ok())
            .filter(|entry| {
                entry
                    .file_name()
                    .to_string_lossy()
                    .starts_with(".tracejit-restore-backup")
            })
            .count()
    }

    /// A destination that lost its last link between planning and the backup link must be refused,
    /// not aborted: `linkat` cannot link an inode whose link count already reached zero, which a
    /// foreign rename over the destination produces. The refusal must carry the *destination* path,
    /// because the core reads that path to tell a refused replacement from a refused deletion.
    #[test]
    fn a_lost_destination_at_the_backup_link_is_refused_not_fatal() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"cached").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        fs::write(&path, b"user").unwrap();

        fault::arm_link_failure(&path, io::ErrorKind::NotFound);
        let result = cache.restore_outputs(&[artifact], RestorePolicy::default());
        fault::disarm_link_failure();

        match result {
            Err(CacheError::OutputPrecondition { path: refused, .. }) => {
                assert_eq!(refused, path, "the refusal must name the destination");
            }
            other => panic!("expected a refusal, got {other:?}"),
        }
        assert_eq!(
            fs::read(&path).unwrap(),
            b"user",
            "the destination must be untouched"
        );
        assert_eq!(temporary_files(directory.path()), 0);
        assert_eq!(
            backup_entries(directory.path()),
            0,
            "no backup link or namespace may survive a refusal"
        );
        assert!(
            !cache.restore_intent_path().is_file(),
            "no restore intent may survive a refusal"
        );
    }

    /// The failing link need not be the first one: every link the same restore already created must
    /// be removed before the refusal is reported. A survivor would leave its destination
    /// multi-linked and refused from then on.
    #[test]
    fn a_refused_second_backup_link_removes_the_first_backup() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let first = directory.path().join("a.txt");
        let second = directory.path().join("b.txt");
        fs::write(&first, b"cached-a").unwrap();
        fs::write(&second, b"cached-b").unwrap();
        let artifacts = captured_outputs(&cache, &[(&first, false), (&second, false)]);
        fs::write(&first, b"user-a").unwrap();
        fs::write(&second, b"user-b").unwrap();

        fault::arm_link_failure(&second, io::ErrorKind::NotFound);
        let result = cache.restore_outputs(&artifacts, RestorePolicy::default());
        fault::disarm_link_failure();

        assert!(matches!(result, Err(CacheError::OutputPrecondition { .. })));
        assert_eq!(fs::read(&first).unwrap(), b"user-a");
        assert_eq!(fs::read(&second).unwrap(), b"user-b");
        assert_eq!(
            backup_entries(directory.path()),
            0,
            "the first backup link must not survive the second one's refusal"
        );
        assert_eq!(temporary_files(directory.path()), 0);
        assert!(!cache.restore_intent_path().is_file());
    }

    /// Only `NotFound` is a precondition. Every other link error is an operational failure and
    /// stays fatal, so an unwritable or full filesystem is never reported as a harmless refusal.
    #[test]
    fn a_backup_link_error_other_than_not_found_stays_fatal() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"cached").unwrap();
        let artifact = output_from_path(&cache, &path, false, true).unwrap();
        fs::write(&path, b"user").unwrap();

        fault::arm_link_failure(&path, io::ErrorKind::PermissionDenied);
        let result = cache.restore_outputs(&[artifact], RestorePolicy::default());
        fault::disarm_link_failure();

        match result {
            Err(CacheError::Io { path, source }) => {
                assert!(
                    path.to_string_lossy().contains(".tracejit-restore-backup"),
                    "the fatal error must name the backup link: {}",
                    path.display()
                );
                assert_eq!(source.kind(), io::ErrorKind::PermissionDenied);
            }
            other => panic!("expected a fatal I/O error, got {other:?}"),
        }
        assert_eq!(fs::read(&path).unwrap(), b"user");
        assert_eq!(backup_entries(directory.path()), 0);
        assert!(!cache.restore_intent_path().is_file());
    }

    /// The checked cleanup is what lets a refusal be reported at all. When it cannot remove what
    /// the plan created, it must report that failure, so the caller keeps the outcome fatal instead
    /// of reporting a refusal while the transaction is still on disk.
    #[test]
    fn a_backup_namespace_that_cannot_be_removed_reports_the_failure() {
        let directory = tempfile::tempdir().unwrap();
        let namespace = directory.path().join(".tracejit-restore-backup.1.0.d");
        fs::create_dir(&namespace).unwrap();
        fs::write(namespace.join(BACKUP_OWNERSHIP_FILE), b"token\n").unwrap();
        // `remove_file` cannot remove a directory, so the planned link name is unremovable. This is
        // the shape a cleanup failure has: something the plan created cannot be undone.
        let unremovable = namespace.join("0");
        fs::create_dir(&unremovable).unwrap();
        let plan = BackupPlan {
            namespaces: vec![BackupNamespace {
                path: namespace.clone(),
                token: "token".into(),
            }],
            backups: vec![Some(RestoreBackup {
                path: unremovable,
                device: 0,
                inode: 0,
                mode: 0o600,
                uid: 0,
                gid: 0,
            })],
            sequence: 1,
        };

        let error = remove_backup_namespace_checked(&plan).unwrap_err();
        assert_ne!(
            error.kind(),
            io::ErrorKind::NotFound,
            "a real removal failure must not be mistaken for an absent link: {error}"
        );
        assert!(
            namespace.exists(),
            "a namespace that could not be cleared stays"
        );
    }

    /// Ownership tokens of the private namespaces a restore left in `directory`.
    fn namespace_ownership_tokens(directory: &Path) -> usize {
        fs::read_dir(directory)
            .unwrap()
            .filter_map(|entry| entry.ok())
            .filter(|entry| {
                entry.path().is_dir()
                    && entry
                        .file_name()
                        .to_string_lossy()
                        .starts_with(".tracejit-restore-backup")
                    && entry.path().join(BACKUP_OWNERSHIP_FILE).is_file()
            })
            .count()
    }

    /// A cleanup failure the caller sees, not only the helper.
    ///
    /// The new refusal path must respect the existing write-ahead boundary: when a planned link
    /// cannot be removed, the transaction is *not* unwound, so the namespace ownership token and the
    /// restore intent must both survive, and the outcome must stay fatal. Recovery needs the intent
    /// and the token to identify a surviving link; without them a destination stays multi-linked and
    /// is refused forever after.
    #[test]
    fn an_incomplete_cleanup_keeps_the_intent_and_the_namespace() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let first = directory.path().join("a.txt");
        let second = directory.path().join("b.txt");
        fs::write(&first, b"cached-a").unwrap();
        fs::write(&second, b"cached-b").unwrap();
        let artifacts = captured_outputs(&cache, &[(&first, false), (&second, false)]);
        fs::write(&first, b"user-a").unwrap();
        fs::write(&second, b"user-b").unwrap();

        // The second link fails, so the first backup exists. Cleanup then cannot remove it.
        fault::arm_link_failure(&second, io::ErrorKind::NotFound);
        fault::arm_cleanup_failure("0", io::ErrorKind::PermissionDenied);
        let result = cache.restore_outputs(&artifacts, RestorePolicy::default());
        fault::disarm_link_failure();
        fault::disarm_cleanup_failure();

        match result {
            Err(CacheError::RestorationRollback { reason }) => {
                assert!(reason.contains("could not be removed"), "{reason}");
                assert!(
                    reason.contains("the restore intent was kept"),
                    "the report must say the recovery information was kept: {reason}"
                );
            }
            other => panic!("an incomplete cleanup must stay fatal, got {other:?}"),
        }
        assert_eq!(fs::read(&first).unwrap(), b"user-a");
        assert_eq!(fs::read(&second).unwrap(), b"user-b");
        assert_eq!(
            fs::metadata(&first).unwrap().nlink(),
            2,
            "the link that could not be removed is still there"
        );
        assert!(
            cache.restore_intent_path().is_file(),
            "the intent must survive an incomplete cleanup"
        );
        assert_eq!(
            namespace_ownership_tokens(directory.path()),
            1,
            "the namespace must keep the token that names its remaining link"
        );
    }

    /// Every planned backup is attempted, not only the ones before the first failure.
    ///
    /// One link that cannot be removed must not strand a sibling link: a survivor leaves its own
    /// destination multi-linked even though nothing is wrong with it. The sibling's destination must
    /// return to one link, while the failed one keeps its link, its token and the intent.
    #[test]
    fn a_cleanup_failure_does_not_stop_the_remaining_backups() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let first = directory.path().join("a.txt");
        let second = directory.path().join("b.txt");
        let third = directory.path().join("c.txt");
        fs::write(&first, b"cached-a").unwrap();
        fs::write(&second, b"cached-b").unwrap();
        fs::write(&third, b"cached-c").unwrap();
        let artifacts = captured_outputs(
            &cache,
            &[(&first, false), (&second, false), (&third, false)],
        );
        fs::write(&first, b"user-a").unwrap();
        fs::write(&second, b"user-b").unwrap();
        fs::write(&third, b"user-c").unwrap();

        // The third link is the one that fails, so the first two have backups. Cleanup then fails on
        // the first backup only.
        fault::arm_link_failure(&third, io::ErrorKind::NotFound);
        fault::arm_cleanup_failure("0", io::ErrorKind::PermissionDenied);
        let result = cache.restore_outputs(&artifacts, RestorePolicy::default());
        fault::disarm_link_failure();
        fault::disarm_cleanup_failure();

        assert!(
            matches!(result, Err(CacheError::RestorationRollback { .. })),
            "an incomplete cleanup must stay fatal, got {result:?}"
        );
        assert_eq!(fs::read(&first).unwrap(), b"user-a");
        assert_eq!(fs::read(&second).unwrap(), b"user-b");
        assert_eq!(fs::read(&third).unwrap(), b"user-c");
        assert_eq!(
            fs::metadata(&first).unwrap().nlink(),
            2,
            "the failed removal must leave its link for recovery"
        );
        assert_eq!(
            fs::metadata(&second).unwrap().nlink(),
            1,
            "the second backup must be removed even though the first removal failed"
        );
        assert_eq!(
            fs::metadata(&third).unwrap().nlink(),
            1,
            "a link that was never created leaves the destination single-linked"
        );
        assert!(cache.restore_intent_path().is_file());
        assert_eq!(namespace_ownership_tokens(directory.path()), 1);
    }

    // --- Phase AC: the prune-versus-restore window --------------------------- #

    fn cas_object_path(cache: &Cache, artifact: &OutputArtifact) -> PathBuf {
        let hash = artifact.content.expect("artifact must carry content");
        cache.objects.join(hash.to_string())
    }

    fn with_cas_fault(path: &Path, action: &str) {
        std::env::set_var("TRACEJIT_TEST_CAS_PATH", path);
        std::env::set_var("TRACEJIT_TEST_CAS_ACTION", action);
    }

    fn clear_cas_fault() {
        std::env::remove_var("TRACEJIT_TEST_CAS_PATH");
        std::env::remove_var("TRACEJIT_TEST_CAS_ACTION");
    }

    #[test]
    fn deleting_a_cas_object_after_open_still_restores_verified_bytes() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"cached-bytes").unwrap();
        let artifact = crate::output_from_path(&cache, &path, false, true).unwrap();
        fs::write(&path, b"user").unwrap();
        with_cas_fault(&cas_object_path(&cache, &artifact), "delete");
        let result = cache.restore_outputs(&[artifact], RestorePolicy::default());
        clear_cas_fault();
        result.unwrap();
        // An unlinked inode is still readable through the open descriptor, and the digest is
        // checked over exactly those bytes, so this outcome is verified, not assumed.
        assert_eq!(fs::read(&path).unwrap(), b"cached-bytes");
        assert_eq!(temporary_files(directory.path()), 0);
    }

    #[test]
    fn truncating_a_cas_object_after_open_fails_closed() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"cached-bytes").unwrap();
        let artifact = crate::output_from_path(&cache, &path, false, true).unwrap();
        fs::write(&path, b"user").unwrap();
        with_cas_fault(&cas_object_path(&cache, &artifact), "truncate");
        let result = cache.restore_outputs(&[artifact], RestorePolicy::default());
        clear_cas_fault();
        assert!(matches!(result, Err(CacheError::CorruptObject { .. })));
        assert_eq!(fs::read(&path).unwrap(), b"user");
        assert_eq!(temporary_files(directory.path()), 0);
    }

    #[test]
    fn replacing_a_cas_object_after_open_fails_closed() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"cached-bytes").unwrap();
        let artifact = crate::output_from_path(&cache, &path, false, true).unwrap();
        fs::write(&path, b"user").unwrap();
        with_cas_fault(&cas_object_path(&cache, &artifact), "replace");
        let result = cache.restore_outputs(&[artifact], RestorePolicy::default());
        clear_cas_fault();
        assert!(matches!(result, Err(CacheError::CorruptObject { .. })));
        assert_eq!(fs::read(&path).unwrap(), b"user");
        assert_eq!(temporary_files(directory.path()), 0);
    }

    #[test]
    fn a_pruned_cas_object_before_open_fails_closed() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"cached-bytes").unwrap();
        let artifact = crate::output_from_path(&cache, &path, false, true).unwrap();
        fs::write(&path, b"user").unwrap();
        fs::remove_file(cas_object_path(&cache, &artifact)).unwrap();
        assert!(matches!(
            cache.restore_outputs(&[artifact], RestorePolicy::default()),
            Err(CacheError::CorruptObject { .. })
        ));
        assert_eq!(fs::read(&path).unwrap(), b"user");
        assert_eq!(temporary_files(directory.path()), 0);
    }

    #[test]
    fn concurrent_restores_of_one_record_all_produce_the_cached_bytes() {
        let directory = tempfile::tempdir().unwrap();
        let cache_root = directory.path().join("cache");
        let cache = Cache::open(&cache_root).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"cached-bytes").unwrap();
        let artifact = crate::output_from_path(&cache, &path, false, true).unwrap();
        fs::write(&path, b"user").unwrap();
        let mut handles = Vec::new();
        for _ in 0..4 {
            let root = cache_root.clone();
            let artifact = artifact.clone();
            handles.push(std::thread::spawn(move || {
                let cache = Cache::open(root).unwrap();
                cache
                    .restore_outputs(&[artifact], RestorePolicy::default())
                    .map_err(|error| format!("{error:?}"))
            }));
        }
        for handle in handles {
            handle.join().unwrap().unwrap();
        }
        assert_eq!(fs::read(&path).unwrap(), b"cached-bytes");
        assert_eq!(temporary_files(directory.path()), 0);
    }

    #[test]
    fn metadata_replay_round_trips_mode_owner_and_times() {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"cached").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o640)).unwrap();
        let accessed = std::time::UNIX_EPOCH + std::time::Duration::from_secs(1);
        let modified = std::time::UNIX_EPOCH + std::time::Duration::from_secs(2);
        let file = fs::OpenOptions::new().write(true).open(&path).unwrap();
        file.set_times(
            fs::FileTimes::new()
                .set_accessed(accessed)
                .set_modified(modified),
        )
        .unwrap();
        drop(file);
        let expected = fs::metadata(&path).unwrap();
        let artifact = crate::output_from_path(&cache, &path, false, true).unwrap();
        // The read performed by `output_from_path` must not leak into the recorded atime.
        assert_eq!(artifact.unix_accessed_ns, Some(1_000_000_000));
        fs::write(&path, b"user").unwrap();
        cache
            .restore_outputs(&[artifact], RestorePolicy::default())
            .unwrap();
        let actual = fs::metadata(&path).unwrap();
        assert_eq!(fs::read(&path).unwrap(), b"cached");
        assert_eq!(actual.permissions().mode() & 0o7777, 0o640);
        assert_eq!(actual.uid(), expected.uid());
        assert_eq!(actual.gid(), expected.gid());
        assert_eq!(actual.atime(), 1, "accessed time must be replayed");
        assert_eq!(actual.mtime(), 2, "modified time must be replayed");
    }

    #[test]
    fn a_metadata_failure_leaves_the_destination_untouched() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"cached").unwrap();
        let mut artifact = output_from_path(&cache, &path, false, true).unwrap();
        artifact.unix_accessed_ns = Some(-1);
        artifact.unix_modified_ns = Some(-1);
        fs::write(&path, b"user").unwrap();
        assert!(matches!(
            cache.restore_outputs(&[artifact], RestorePolicy::default()),
            Err(CacheError::OutputPrecondition { .. })
        ));
        assert_eq!(fs::read(&path).unwrap(), b"user");
        assert_eq!(temporary_files(directory.path()), 0);
    }

    #[test]
    fn a_hard_linked_destination_is_refused_without_touching_either_link() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        let alias = directory.path().join("alias.txt");
        fs::write(&path, b"cached").unwrap();
        let artifact = crate::output_from_path(&cache, &path, false, true).unwrap();
        fs::remove_file(&path).unwrap();
        fs::write(&path, b"user").unwrap();
        fs::hard_link(&path, &alias).unwrap();
        assert!(matches!(
            cache.restore_outputs(&[artifact], RestorePolicy::default()),
            Err(CacheError::OutputPrecondition { .. })
        ));
        assert_eq!(fs::read(&path).unwrap(), b"user");
        assert_eq!(fs::read(&alias).unwrap(), b"user");
    }

    #[test]
    fn a_malformed_record_fails_closed_instead_of_reusing() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let key = Hash::from(blake3::hash(b"lookup key"));
        cache
            .connection
            .execute(
                "INSERT INTO executions (lookup_key, execution_id, record_json, updated_unix_ms)
                 VALUES (?1, ?2, ?3, ?4)",
                params![key.to_string(), "truncated", b"{\"id\":".to_vec(), "1"],
            )
            .unwrap();
        assert!(matches!(cache.find(key), Err(CacheError::Serialization(_))));
    }

    #[test]
    fn a_marker_written_by_a_peer_is_not_unrelated_content() {
        // Regression for the first-initialization race in `prepare_root`: the marker is our own
        // file, so a root that already carries one must never be refused as unsafe. A dangling
        // symlink at the marker path reproduces the exact branch the race takes —
        // `marker.is_file()` reads false while the enumeration still lists the marker — without
        // depending on timing.
        let directory = tempfile::tempdir().unwrap();
        fs::create_dir_all(directory.path().join("objects")).unwrap();
        std::os::unix::fs::symlink(
            directory.path().join("absent-target"),
            directory.path().join(".tracejit-cache-v1"),
        )
        .unwrap();
        assert!(
            Cache::open(directory.path()).is_ok(),
            "a pre-existing marker must not make the root look foreign"
        );
    }

    #[test]
    fn concurrent_first_initialization_never_refuses_its_own_marker() {
        // Regression for the first-initialization race in `prepare_root`: when several starts race
        // on one fresh root, a peer's marker written between the marker check and the root
        // enumeration used to be reported as `unsafe cache root: unexpected existing entry
        // <root>/.tracejit-cache-v1`, which aborted the command. That false refusal is the only
        // failure this test asserts against.
        //
        // `database is locked` is tolerated deliberately. SQLite does not invoke the busy handler
        // when the conflicting lock belongs to another connection in the *same* process, and this
        // test opens eight connections from one process. TraceJIT opens one cache connection per
        // process, and the cross-process guarantee is covered by
        // crates/tracejit-cli/tests/linux_integration.rs::concurrent_identical_runs_neither_fail_nor_reuse_unsafely.
        // See the S1 entry in docs/audits/PHASE1_RELIABILITY_AUDIT.md.
        let directory = tempfile::tempdir().unwrap();
        for round in 0..50 {
            let root = directory.path().join(format!("cache-{round}"));
            let barrier = std::sync::Arc::new(std::sync::Barrier::new(8));
            let mut handles = Vec::new();
            for _ in 0..8 {
                let root = root.clone();
                let barrier = barrier.clone();
                handles.push(std::thread::spawn(move || {
                    barrier.wait();
                    Cache::open(&root).map(|_| ())
                }));
            }
            for handle in handles {
                if let Err(error) = handle.join().unwrap() {
                    assert!(
                        !matches!(error, CacheError::UnsafeRoot { .. }),
                        "round {round}: a start refused its own cache root: {error}"
                    );
                }
            }
        }
    }

    #[test]
    fn cache_root_refuses_existing_unrelated_content() {
        let directory = tempfile::tempdir().unwrap();
        fs::write(directory.path().join("keep.txt"), b"user data").unwrap();
        assert!(matches!(
            Cache::open(directory.path()),
            Err(CacheError::UnsafeRoot { .. })
        ));
        assert_eq!(
            fs::read(directory.path().join("keep.txt")).unwrap(),
            b"user data"
        );
    }

    #[test]
    fn v1_cache_is_migrated_without_losing_its_record() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().join("cache");
        fs::create_dir_all(root.join("objects")).unwrap();
        fs::create_dir_all(root.join("executions")).unwrap();
        {
            let connection = rusqlite::Connection::open(root.join("db.sqlite3")).unwrap();
            connection
                .execute_batch(
                    "CREATE TABLE executions (
                         lookup_key TEXT PRIMARY KEY NOT NULL,
                         execution_id TEXT NOT NULL,
                         record_json BLOB NOT NULL,
                         updated_unix_ms TEXT NOT NULL
                     );
                     CREATE TABLE admission (
                         lookup_key TEXT PRIMARY KEY NOT NULL,
                         direct_ns INTEGER NOT NULL,
                         hit_ns INTEGER NOT NULL,
                         cold_ns INTEGER NOT NULL,
                         hits INTEGER NOT NULL,
                         skips INTEGER NOT NULL,
                         deopts INTEGER NOT NULL DEFAULT 0,
                         updated_unix_ms TEXT NOT NULL
                     );
                     INSERT INTO executions VALUES ('key', 'legacy', X'7B7D', '1');
                     PRAGMA user_version=1;",
                )
                .unwrap();
        }
        let cache = Cache::open(&root).unwrap();
        let version: i64 = cache
            .connection
            .query_row("PRAGMA user_version", [], |row| row.get(0))
            .unwrap();
        // The migration stamps the schema version this binary writes, whatever it is. Version 3
        // added the adaptive admission exploration budget.
        assert_eq!(version, CACHE_SCHEMA_VERSION);
        let count: i64 = cache
            .connection
            .query_row("SELECT COUNT(*) FROM executions", [], |row| row.get(0))
            .unwrap();
        assert_eq!(count, 1, "migration must preserve the existing record");
        cache
            .connection
            .execute(
                "INSERT INTO executions VALUES ('key', 'second', X'7B7D', '2')",
                [],
            )
            .unwrap();
        let count: i64 = cache
            .connection
            .query_row(
                "SELECT COUNT(*) FROM executions WHERE lookup_key = 'key'",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(
            count, 2,
            "the migrated schema must allow alternate candidates"
        );
    }

    #[test]
    fn clear_removes_only_owned_cache_entries() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().join("cache");
        let cache = Cache::open(&root).unwrap();
        fs::write(root.join("unrelated.txt"), b"keep").unwrap();
        cache.clear().unwrap();
        assert_eq!(fs::read(root.join("unrelated.txt")).unwrap(), b"keep");
    }

    /// Documents that multi-output restore is not crash-atomic: a simulated mid-restore
    /// workspace (first destination already swapped, second still user content) is a mixed
    /// state with no recovery journal. Ordinary fault injection still rolls back; this test
    /// only asserts detectability of the mixed bytes, not automatic repair.
    #[test]
    fn mixed_mid_restore_workspace_is_detectable_without_a_journal() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let first = directory.path().join("a.txt");
        let second = directory.path().join("b.txt");
        fs::write(&first, b"cached-a").unwrap();
        fs::write(&second, b"cached-b").unwrap();
        let artifacts = captured_outputs(&cache, &[(&first, false), (&second, false)]);
        // Simulate hard-kill after the first rename applied and before the second.
        fs::write(&first, b"cached-a").unwrap();
        fs::write(&second, b"user-b-still").unwrap();
        assert_eq!(fs::read(&first).unwrap(), b"cached-a");
        assert_eq!(fs::read(&second).unwrap(), b"user-b-still");
        // A subsequent restore under normal control converges; there is still no journal that
        // would have recovered the mixed state after a real kill.
        cache
            .restore_outputs(&artifacts, RestorePolicy::default())
            .unwrap();
        assert_eq!(fs::read(&first).unwrap(), b"cached-a");
        assert_eq!(fs::read(&second).unwrap(), b"cached-b");
    }

    #[test]
    fn malformed_candidate_bytes_decode_to_none() {
        let junk = CandidateBytes(b"{not-json".to_vec());
        assert!(junk.decode().is_none());
        let empty = CandidateBytes(Vec::new());
        assert!(empty.decode().is_none());
        let partial = CandidateBytes(br#"{"id":"x"}"#.to_vec());
        assert!(partial.decode().is_none());
    }

    proptest::proptest! {
        #![proptest_config(ProptestConfig::with_cases(64))]

        #[test]
        fn legacy_or_incomplete_file_artifacts_fail_closed(
            version in prop::sample::select(vec![0u32, 1, 2, 99]),
            drop_mtime in any::<bool>(),
            drop_uid in any::<bool>()
        ) {
            let directory = tempfile::tempdir().unwrap();
            let cache = Cache::open(directory.path().join("cache")).unwrap();
            let path = directory.path().join("out.txt");
            fs::write(&path, b"user").unwrap();
            let hash = cache.put_bytes(b"cached").unwrap();
            let mut artifact = OutputArtifact {
                path: path.clone(),
                kind: OutputKind::File,
                content: Some(hash),
                unix_mode: Some(0o600),
                unix_file_type: Some(0o100000),
                permission: None,
                unix_uid: Some(unsafe { libc::geteuid() }),
                unix_gid: Some(unsafe { libc::getegid() }),
                unix_accessed_ns: Some(1),
                unix_modified_ns: Some(1),
                artifact_version: version,
                allows_create: true,
            };
            if drop_mtime {
                artifact.unix_modified_ns = None;
            }
            if drop_uid {
                artifact.unix_uid = None;
            }
            // Every generated case is intentionally incomplete or wrong-version.
            let result = cache.restore_outputs(&[artifact], RestorePolicy::default());
            prop_assert!(
                result.is_err(),
                "legacy/incomplete artifact must fail closed: version={version} drop_mtime={drop_mtime} drop_uid={drop_uid}"
            );
            prop_assert_eq!(fs::read(&path).unwrap(), b"user");
        }

        #[test]
        fn arbitrary_bytes_never_decode_as_stored_execution(bytes in prop::collection::vec(any::<u8>(), 0..256)) {
            // Only well-formed StoredExecution JSON may decode; random bytes must fail closed.
            let candidate = CandidateBytes(bytes);
            prop_assert!(candidate.decode().is_none());
        }
    }

    /// The inherited-descriptor preflight runs before `Cache::open`. Reuse stays sound only if
    /// every *cache* descriptor is close-on-exec; otherwise the child inherits SQLite state that
    /// was never part of the runtime identity. Pre-existing non-CLOEXEC descriptors from a test
    /// harness or CI runner are out of scope here — `PreparedExecution` refuses those separately.
    #[cfg(target_os = "linux")]
    #[test]
    fn cache_open_descriptors_are_close_on_exec() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().join("cache");
        let _cache = Cache::open(&root).unwrap();
        let root = fs::canonicalize(&root).unwrap();
        let path = std::ffi::CString::new("/proc/self/fd").unwrap();
        // SAFETY: pathname is NUL-terminated; opendir/readdir/closedir follow the libc contract.
        unsafe {
            let scan = libc::opendir(path.as_ptr());
            assert!(!scan.is_null(), "opendir /proc/self/fd failed");
            let directory_fd = libc::dirfd(scan);
            let mut non_cloexec = Vec::new();
            loop {
                *libc::__errno_location() = 0;
                let entry = libc::readdir(scan);
                if entry.is_null() {
                    break;
                }
                let name = std::ffi::CStr::from_ptr((*entry).d_name.as_ptr());
                let Ok(text) = name.to_str() else {
                    continue;
                };
                let Ok(fd) = text.parse::<i32>() else {
                    continue;
                };
                if fd < 3 || fd == directory_fd {
                    continue;
                }
                let link = match fs::read_link(format!("/proc/self/fd/{fd}")) {
                    Ok(link) => link,
                    Err(_) => continue,
                };
                if !link.starts_with(&root) {
                    // Ignore harness/runner descriptors; only cache-owned opens are asserted.
                    continue;
                }
                let flags = libc::fcntl(fd, libc::F_GETFD);
                assert!(
                    flags >= 0,
                    "F_GETFD failed for fd {fd} -> {}",
                    link.display()
                );
                if flags & libc::FD_CLOEXEC == 0 {
                    non_cloexec.push((fd, link));
                }
            }
            libc::closedir(scan);
            assert!(
                non_cloexec.is_empty(),
                "Cache::open left non-CLOEXEC cache descriptors {non_cloexec:?}"
            );
        }
    }
}
/// Version-3 staged postcondition: `chown`/`chmod` success does not prove every requested bit
/// survived, so the staging inode is inspected before it can be published. `chmod` quietly clears
/// set-group-ID when the caller is not in the file's group, and `chown` clears set-user-ID.
#[cfg(unix)]
fn verify_staged_metadata(
    temporary: &NamedTempFile,
    output: &OutputArtifact,
) -> Result<(), CacheError> {
    use std::os::unix::fs::MetadataExt;
    let metadata = temporary
        .as_file()
        .metadata()
        .map_err(|source| io_error(temporary.path(), source))?;
    let expected_mode = output
        .unix_mode
        .ok_or_else(|| CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "file artifact has no recorded permission mode".into(),
        })?;
    let actual_mode = metadata.mode() & 0o7777;
    if actual_mode != expected_mode {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: format!(
                "staged mode {actual_mode:#o} does not match the recorded mode {expected_mode:#o}"
            ),
        });
    }
    let actual_type = metadata.mode() & 0o170000;
    let expected_type = output.unix_file_type.unwrap_or(0o100000);
    if actual_type != expected_type || actual_type != 0o100000 {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: format!(
                "staged file type {actual_type:#o} is not the recorded regular-file type {expected_type:#o}"
            ),
        });
    }
    if Some(metadata.uid()) != output.unix_uid || Some(metadata.gid()) != output.unix_gid {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: format!(
                "staged ownership {}:{} does not match the recorded {}:{}",
                metadata.uid(),
                metadata.gid(),
                output.unix_uid.unwrap_or_default(),
                output.unix_gid.unwrap_or_default()
            ),
        });
    }
    if metadata.nlink() != 1 {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "staged file has more than one link".into(),
        });
    }
    if capability_attribute_present(temporary.path()).map_err(|detail| {
        CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: detail,
        }
    })? {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "staged file carries security.capability".into(),
        });
    }
    if getxattr_present(temporary.path(), "system.posix_acl_access").map_err(|detail| {
        CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: detail,
        }
    })? {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "staged file carries a POSIX access ACL".into(),
        });
    }
    Ok(())
}

/// The transaction-aware prepublication check: immediately before this destination is replaced, it
/// must still be the state the transaction planned for.
///
/// The backup plan and the rollback link were made earlier in the same restore, so anything the
/// destination acquired in between (a replacement, a second link, an access ACL, a capability
/// attribute, an immutable or append-only flag) would be destroyed without this revalidation, and
/// a rollback would then restore the pre-state of a different object. A mismatch refuses and the
/// caller rolls the whole restore back. The remaining check-to-rename window is the documented
/// external-writer race boundary; this closes the part of it the transaction can observe.
fn verify_destination_before_publication(
    output: &OutputArtifact,
    backup: Option<&RestoreBackup>,
) -> Result<(), CacheError> {
    let current = fs::symlink_metadata(&output.path);
    match (current, backup) {
        (Err(error), None) if error.kind() == io::ErrorKind::NotFound => {
            // A recorded writable open that required an existing file cannot publish over an
            // absence, even though the plan has nothing to back up.
            if output.kind == OutputKind::File && !output.allows_create {
                return Err(CacheError::OutputPrecondition {
                    path: output.path.clone(),
                    reason: "the original writable open required an existing file, which is gone"
                        .into(),
                });
            }
            Ok(())
        }
        (Err(error), None) => Err(io_error(&output.path, error)),
        (Err(error), Some(backup)) => Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: format!(
                "the destination backed up as inode {}:{} cannot be re-inspected before publication: {error}",
                backup.device, backup.inode
            ),
        }),
        (Ok(_), None) => Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "the destination appeared after this restore planned it as a creation".into(),
        }),
        (Ok(metadata), Some(backup)) => {
            if file_identity(&metadata) != (backup.device, backup.inode) {
                return Err(CacheError::OutputPrecondition {
                    path: output.path.clone(),
                    reason: format!(
                        "the destination no longer names the inode this restore backed up ({}:{})",
                        backup.device, backup.inode
                    ),
                });
            }
            // The permission state the plan validated must still hold. A hard link shares the
            // inode, so an in-place `chmod`/`chown` between the validation and this checkpoint
            // changes the destination and the private backup together: without this comparison the
            // restore would replace, and a failure roll back, a state it never validated. Inode
            // identity and the link count cannot see it, because both are unchanged.
            #[cfg(unix)]
            {
                use std::os::unix::fs::MetadataExt;
                if metadata.mode() & 0o7777 != backup.mode
                    || metadata.uid() != backup.uid
                    || metadata.gid() != backup.gid
                {
                    return Err(CacheError::OutputPrecondition {
                        path: output.path.clone(),
                        reason: format!(
                            "the destination's permission state changed after it was validated and \
                             backed up (validated {:04o} {}:{}, now {:04o} {}:{})",
                            backup.mode,
                            backup.uid,
                            backup.gid,
                            metadata.mode() & 0o7777,
                            metadata.uid(),
                            metadata.gid()
                        ),
                    });
                }
            }
            // The plan holds one hard link to this inode, so the live destination must carry
            // exactly two: a third link means another name was attached after the backup was made.
            #[cfg(unix)]
            if link_count(&metadata) != 2 {
                return Err(CacheError::OutputPrecondition {
                    path: output.path.clone(),
                    reason: format!(
                        "the destination gained hard links after it was backed up ({} links)",
                        link_count(&metadata)
                    ),
                });
            }
            validate_destination_inspection(output, Some(&metadata))
        }
    }
}

/// The published destination must carry exactly the artifact's metadata. `rename` publishes the
/// staged inode atomically, but a writer racing the restore can still change that inode's mode or
/// replace the name after the rename; the hit is reported only after this check, and a mismatch
/// rolls the whole restore back.
fn verify_published_metadata(
    output: &OutputArtifact,
    staged: Option<(u64, u64)>,
    backup: Option<&RestoreBackup>,
) -> Result<(), CacheError> {
    if output.kind == OutputKind::Deleted {
        return match fs::symlink_metadata(&output.path) {
            Err(error) if error.kind() == io::ErrorKind::NotFound => {
                verify_backup_link(backup)?;
                Ok(())
            }
            Err(_) => Err(CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: "the deleted output cannot be re-inspected after restore".into(),
            }),
            Ok(_) => Err(CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: "the deleted output is present after restore".into(),
            }),
        };
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let metadata = fs::symlink_metadata(&output.path).map_err(|source| {
            CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: format!("the restored output cannot be inspected: {source}"),
            }
        })?;
        if !metadata.file_type().is_file() {
            return Err(CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: "the restored output is not a regular file".into(),
            });
        }
        if Some(metadata.mode() & 0o7777) != output.unix_mode
            || Some(metadata.mode() & 0o170000) != Some(0o100000)
            || Some(metadata.uid()) != output.unix_uid
            || Some(metadata.gid()) != output.unix_gid
            || metadata.nlink() != 1
        {
            return Err(CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: format!(
                    "the restored output metadata ({:#o} {}:{} links {}) does not match the artifact",
                    metadata.mode() & 0o7777,
                    metadata.uid(),
                    metadata.gid(),
                    metadata.nlink()
                ),
            });
        }
        // Transaction-aware publication checks. The staged inode is the object this restore wrote,
        // and the only other link this transaction created is the private rollback backup of the
        // destination's *previous* inode. So the published name must resolve to the staged inode
        // (not to a foreign replacement that happens to carry the same metadata), must have
        // exactly one link, and must not be the backed-up inode; the backup link itself must still
        // name the recorded pre-state, or rollback would restore the wrong bytes.
        let published = (metadata.dev(), metadata.ino());
        if let Some(staged) = staged {
            if published != staged {
                return Err(CacheError::OutputPrecondition {
                    path: output.path.clone(),
                    reason: format!(
                        "the published path names inode {}:{} but the restore staged {}:{}",
                        published.0, published.1, staged.0, staged.1
                    ),
                });
            }
        }
        if let Some(backup) = backup {
            if published == (backup.device, backup.inode) {
                return Err(CacheError::OutputPrecondition {
                    path: output.path.clone(),
                    reason: "the published output is the backed-up inode, so the restore has no private copy of its previous state".into(),
                });
            }
            verify_backup_link(Some(backup))?;
        }
        for (present, detail) in [
            (
                getxattr_present(&output.path, "system.posix_acl_access"),
                "the restored output carries a POSIX access ACL",
            ),
            (
                capability_attribute_present(&output.path),
                "the restored output carries security.capability",
            ),
            (
                inode_restriction_present(&output.path, Some(&metadata)),
                "the restored output carries an immutable or append-only inode flag",
            ),
        ] {
            let present = present.map_err(|detail| CacheError::OutputPrecondition {
                path: output.path.clone(),
                reason: detail,
            })?;
            if present {
                return Err(CacheError::OutputPrecondition {
                    path: output.path.clone(),
                    reason: detail.into(),
                });
            }
        }
    }
    Ok(())
}

#[cfg(not(unix))]
fn verify_staged_metadata(
    _temporary: &NamedTempFile,
    _output: &OutputArtifact,
) -> Result<(), CacheError> {
    Ok(())
}

const FS_IOC_GETFLAGS: libc::c_ulong = 0x8008_6601;

fn getxattr_present(path: &Path, name: &str) -> Result<bool, String> {
    use std::ffi::CString;
    use std::os::unix::ffi::OsStrExt;
    let path = CString::new(path.as_os_str().as_bytes())
        .map_err(|_| "path contains a NUL byte".to_owned())?;
    let name = CString::new(name).map_err(|_| "attribute name contains a NUL byte".to_owned())?;
    let result = unsafe { libc::getxattr(path.as_ptr(), name.as_ptr(), std::ptr::null_mut(), 0) };
    if result >= 0 {
        return Ok(true);
    }
    match std::io::Error::last_os_error().raw_os_error() {
        Some(libc::ENODATA) | Some(libc::ENOTSUP) => Ok(false),
        Some(errno) => Err(format!("xattr probe failed with errno {errno}")),
        None => Err("xattr probe failed without an errno".to_owned()),
    }
}

fn capability_attribute_present(path: &Path) -> Result<bool, String> {
    getxattr_present(path, "security.capability")
}

/// Probes the immutable/append-only inode flags through the path without waiting on a
/// non-regular replacement. `O_NONBLOCK` makes an `open` of a FIFO return at once and
/// `O_NOFOLLOW` refuses a symlink replacement. The opened descriptor is checked before the ioctl:
/// it must be a regular file, and when the caller inspected the path it must be that same inode.
fn inode_restriction_present(
    path: &Path,
    inspected: Option<&fs::Metadata>,
) -> Result<bool, String> {
    use std::os::unix::fs::OpenOptionsExt;
    use std::os::unix::io::AsRawFd;
    let file = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
        .map_err(|error| format!("inode-flag probe failed: {error}"))?;
    let opened = file
        .metadata()
        .map_err(|error| format!("inode-flag probe failed: {error}"))?;
    if !opened.file_type().is_file() {
        return Err("inode-flag probe refused: path is not a regular file".to_owned());
    }
    if let Some(inspected) = inspected {
        if file_identity(&opened) != file_identity(inspected) {
            return Err(
                "inode-flag probe refused: opened inode is not the inspected inode".to_owned(),
            );
        }
    }
    let mut flags: libc::c_int = 0;
    let result = unsafe { libc::ioctl(file.as_raw_fd(), FS_IOC_GETFLAGS, &mut flags) };
    if result == 0 {
        return Ok(flags & 0x0000_0030 != 0);
    }
    match std::io::Error::last_os_error().raw_os_error() {
        Some(libc::ENOTTY) | Some(libc::ENOTSUP) => Ok(false),
        Some(errno) => Err(format!("inode-flag probe failed with errno {errno}")),
        None => Err("inode-flag probe failed without an errno".to_owned()),
    }
}

/// Immediately before the restore begins, re-inspect every destination for metadata that changes
/// who may write it independently of its mode: an access ACL, a capability attribute, or an
/// immutable/append-only inode flag. Any of them refuses the whole restore before a destination is
/// touched. A probe error is unresolved and also refuses.
///
/// Presence, and the permission state the restore retains, come from the metadata the validation
/// inspected. The xattr probes still run through the pathname, so they are not bound to the inode
/// of that observation: a name replaced between the validation and the probe could be inspected
/// instead. The inode-flag probe opens with `O_NONBLOCK | O_NOFOLLOW`, refuses a non-regular
/// replacement, and binds the opened descriptor to that inspected inode. The prepublication check
/// re-runs this inspection against the destination it is about to replace, which narrows the
/// remaining window.
fn validate_destination_inspection(
    output: &OutputArtifact,
    metadata: Option<&fs::Metadata>,
) -> Result<(), CacheError> {
    if output.kind == OutputKind::Deleted {
        return Ok(());
    }
    // Presence comes from the validated metadata, not from another lookup of the path.
    if metadata.is_none() {
        return Ok(());
    }
    if getxattr_present(&output.path, "system.posix_acl_access").map_err(|reason| {
        CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason,
        }
    })? {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "destination carries an access ACL".into(),
        });
    }
    if capability_attribute_present(&output.path).map_err(|reason| {
        CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason,
        }
    })? {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "destination carries security.capability".into(),
        });
    }
    if inode_restriction_present(&output.path, metadata).map_err(|reason| {
        CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason,
        }
    })? {
        return Err(CacheError::OutputPrecondition {
            path: output.path.clone(),
            reason: "destination has an immutable or append-only inode flag".into(),
        });
    }
    Ok(())
}
#[cfg(test)]
mod permission_artifact_tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    /// Applies a minimal POSIX access ACL (`user::rw- group::r-- mask::r-- other::---`).
    /// Returns `false` when the filesystem or environment does not support ACLs.
    fn set_access_acl(path: &Path) -> bool {
        use std::ffi::CString;
        use std::os::unix::ffi::OsStrExt;
        let mut value = Vec::new();
        value.extend_from_slice(&2_u32.to_ne_bytes());
        for (tag, perm) in [(1_u16, 6_u16), (4, 4), (0x10, 4), (0x20, 0)] {
            value.extend_from_slice(&tag.to_ne_bytes());
            value.extend_from_slice(&perm.to_ne_bytes());
            value.extend_from_slice(&u32::MAX.to_ne_bytes());
        }
        let path = CString::new(path.as_os_str().as_bytes()).unwrap();
        let name = CString::new("system.posix_acl_access").unwrap();
        unsafe {
            libc::setxattr(
                path.as_ptr(),
                name.as_ptr(),
                value.as_ptr().cast(),
                value.len(),
                0,
            ) == 0
        }
    }

    #[test]
    fn an_output_carrying_an_access_acl_is_not_captured() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        std::fs::write(&path, b"payload").unwrap();
        if !set_access_acl(&path) {
            eprintln!("SKIP: this filesystem does not accept a POSIX access ACL");
            return;
        }
        let error = output_from_path_with_permission(&cache, &path, false, true, None)
            .expect_err("an output carrying an ACL must not be captured");
        assert!(
            matches!(error, CacheError::OutputPrecondition { .. }),
            "{error:?}"
        );
    }

    #[test]
    fn a_restored_output_is_reinspected_before_the_hit_is_reported() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        let artifact = artifact_for(&cache, &path, 0o640, 0o100000);
        std::fs::write(&path, b"cached").unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o640)).unwrap();
        assert!(verify_published_metadata(&artifact, None, None).is_ok());
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
        assert!(
            verify_published_metadata(&artifact, None, None).is_err(),
            "a destination whose mode drifted after publication must not be reported as a hit"
        );
        ok_restored_deletion(&cache, &path);
    }

    fn ok_restored_deletion(cache: &Cache, path: &Path) {
        let artifact = OutputArtifact {
            path: path.to_path_buf(),
            kind: OutputKind::Deleted,
            content: None,
            unix_mode: None,
            unix_file_type: None,
            permission: None,
            unix_uid: None,
            unix_gid: None,
            unix_accessed_ns: None,
            unix_modified_ns: None,
            artifact_version: OUTPUT_ARTIFACT_VERSION,
            allows_create: false,
        };
        let _ = cache;
        assert!(verify_published_metadata(&artifact, None, None).is_err());
        std::fs::remove_file(path).unwrap();
        assert!(verify_published_metadata(&artifact, None, None).is_ok());
    }

    #[test]
    fn publication_identity_is_checked_against_the_transaction() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"published").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o640)).unwrap();
        let artifact = artifact_for(&cache, &path, 0o640, 0o100000);
        let published = file_identity(&fs::metadata(&path).unwrap());
        assert!(verify_published_metadata(&artifact, Some(published), None).is_ok());
        // A published name that is not the staged inode is refused even when its metadata agrees:
        // a writer replacing the destination after the rename would otherwise be reported as a hit.
        assert!(verify_published_metadata(
            &artifact,
            Some((published.0, published.1.wrapping_add(1))),
            None
        )
        .is_err());
        // A backup that records the published inode means the destination and the private link are
        // one object, so the transaction has no copy of the previous state.
        let same_inode = RestoreBackup {
            path: directory.path().join("backup"),
            device: published.0,
            inode: published.1,
            mode: 0o640,
            uid: 0,
            gid: 0,
        };
        assert!(verify_published_metadata(&artifact, Some(published), Some(&same_inode)).is_err());
        // A backup link that no longer names the recorded inode is refused too.
        let missing = RestoreBackup {
            path: directory.path().join("missing-backup"),
            device: published.0,
            inode: published.1.wrapping_add(1),
            mode: 0o640,
            uid: 0,
            gid: 0,
        };
        assert!(verify_published_metadata(&artifact, Some(published), Some(&missing)).is_err());
    }

    /// The prepublication checkpoint is about the state being replaced, not the state exposed
    /// afterwards: a destination replaced after the transaction took its rollback link must be
    /// refused, and a destination that merely still matches the plan must pass.
    #[test]
    fn a_destination_replaced_after_the_backup_is_refused_before_publication() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"previous").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o640)).unwrap();
        let artifact = artifact_for(&cache, &path, 0o640, 0o100000);
        let identity = file_identity(&fs::metadata(&path).unwrap());
        let backup = RestoreBackup {
            path: directory.path().join("backup"),
            device: identity.0,
            inode: identity.1,
            mode: 0o640,
            uid: unsafe { libc::geteuid() },
            gid: unsafe { libc::getegid() },
        };
        // A creation artifact with no destination is publishable only while it stays absent.
        let absent = directory.path().join("new.bin");
        let creation = artifact_for(&cache, &absent, 0o640, 0o100000);
        assert!(verify_destination_before_publication(&creation, None).is_ok());
        fs::write(&absent, b"appeared").unwrap();
        assert!(verify_destination_before_publication(&creation, None).is_err());
        // A recorded writable open that required an existing file cannot publish over an absence.
        let mut required =
            artifact_for(&cache, &directory.path().join("gone.bin"), 0o640, 0o100000);
        required.allows_create = false;
        assert!(verify_destination_before_publication(&required, None).is_err());
        // The transaction's own hard link is the destination's second link.
        fs::hard_link(&path, &backup.path).unwrap();
        assert!(verify_destination_before_publication(&artifact, Some(&backup)).is_ok());
        // Another name attached to the inode after the backup was made.
        let third = directory.path().join("third");
        fs::hard_link(&path, &third).unwrap();
        assert!(verify_destination_before_publication(&artifact, Some(&backup)).is_err());
        fs::remove_file(&third).unwrap();
        // A writer replaced the destination after the rollback link was taken, so publishing would
        // destroy an inode this transaction never backed up.
        fs::remove_file(&path).unwrap();
        fs::write(&path, b"foreign").unwrap();
        assert!(verify_destination_before_publication(&artifact, Some(&backup)).is_err());
        // And a destination removed behind the transaction cannot be published over either.
        fs::remove_file(&path).unwrap();
        assert!(verify_destination_before_publication(&artifact, Some(&backup)).is_err());
    }

    /// The prepublication checkpoint re-validates the permission state the plan recorded as well as
    /// the inode: an in-place `chmod` of the destination after the backup changes both names (they
    /// are one inode), and the inode identity and link count alone cannot see it.
    #[test]
    fn an_in_place_permission_change_after_the_backup_is_refused_before_publication() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.bin");
        fs::write(&path, b"previous").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o640)).unwrap();
        let artifact = artifact_for(&cache, &path, 0o640, 0o100000);
        let identity = file_identity(&fs::metadata(&path).unwrap());
        let backup = RestoreBackup {
            path: directory.path().join("backup"),
            device: identity.0,
            inode: identity.1,
            mode: 0o640,
            uid: unsafe { libc::geteuid() },
            gid: unsafe { libc::getegid() },
        };
        fs::hard_link(&path, &backup.path).unwrap();
        assert!(verify_destination_before_publication(&artifact, Some(&backup)).is_ok());
        // Same inode, same name, same link count: only the permission state changed.
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        let refusal = verify_destination_before_publication(&artifact, Some(&backup))
            .expect_err("an in-place permission change must be refused");
        assert!(
            format!("{refusal}").contains("permission state changed"),
            "{refusal}"
        );
        fs::set_permissions(&path, fs::Permissions::from_mode(0o640)).unwrap();
        assert!(verify_destination_before_publication(&artifact, Some(&backup)).is_ok());
        let mut foreign_owner = backup.clone();
        foreign_owner.uid = backup.uid.wrapping_add(1);
        assert!(verify_destination_before_publication(&artifact, Some(&foreign_owner)).is_err());
        let mut foreign_group = backup.clone();
        foreign_group.gid = backup.gid.wrapping_add(1);
        assert!(verify_destination_before_publication(&artifact, Some(&foreign_group)).is_err());
        fs::remove_file(&backup.path).unwrap();
    }

    /// The backup plan must not adopt a permission state the validation never authorized: a mode
    /// change between the validation capture and planning is a refusal, not a new baseline.
    #[test]
    fn a_permission_change_between_validation_and_planning_is_refused() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"previous").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        let outputs = [artifact_for(&cache, &path, 0o644, 0o100000)];
        let validated = outputs
            .iter()
            .map(ValidatedDestination::capture)
            .collect::<Result<Vec<_>, _>>()
            .unwrap();
        // The unchanged destination plans against the validated mode.
        let plan = BackupPlan::plan(&outputs, &validated).unwrap();
        assert_eq!(plan.backups[0].as_ref().unwrap().mode, 0o644);
        // The window between validation and planning.
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        let refusal = match BackupPlan::plan(&outputs, &validated) {
            Ok(_) => panic!("a mode change between validation and planning must be refused"),
            Err(refusal) => refusal,
        };
        assert!(
            format!("{refusal}")
                .contains("changed after it was validated and before it was backed up"),
            "{refusal}"
        );
        assert_eq!(
            fs::metadata(&path).unwrap().permissions().mode() & 0o7777,
            0o600,
            "the refusal must not touch the destination"
        );
        assert_eq!(fs::read(&path).unwrap(), b"previous");
    }

    /// PR87-B1: the retained state is the one validation inspected. A writer that changes the
    /// destination after its metadata was read and validated, but before the restore retains it,
    /// must be refused; an independent re-sample would adopt the new mode as authorized.
    #[test]
    fn a_change_between_validation_and_the_retained_state_is_refused() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"previous").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        let outputs = [artifact_for(&cache, &path, 0o644, 0o100000)];
        fault::arm_after_validation_sample(path.clone(), 0o600);
        let refusal = cache
            .restore_outputs(&outputs, RestorePolicy::default())
            .expect_err("a change after validation but before the retained state must be refused");
        assert!(
            format!("{refusal}")
                .contains("changed after it was validated and before it was backed up"),
            "{refusal}"
        );
        assert_eq!(
            fs::metadata(&path).unwrap().permissions().mode() & 0o7777,
            0o600,
            "the refusal must not touch the destination"
        );
        assert_eq!(fs::read(&path).unwrap(), b"previous");
    }

    /// The restore refuses the same window itself, not only the plan constructor: the arm changes
    /// the mode after the outputs were validated and leaves the destination otherwise untouched.
    #[test]
    fn a_permission_change_before_planning_is_refused_by_the_restore() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"previous").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        let outputs = [artifact_for(&cache, &path, 0o644, 0o100000)];
        fault::arm_before_planning(path.clone(), 0o600);
        let refusal = cache
            .restore_outputs(&outputs, RestorePolicy::default())
            .expect_err("a mode change between validation and planning must be refused");
        assert!(
            format!("{refusal}")
                .contains("changed after it was validated and before it was backed up"),
            "{refusal}"
        );
        assert_eq!(
            fs::metadata(&path).unwrap().permissions().mode() & 0o7777,
            0o600,
            "the refusal must not touch the destination"
        );
        assert_eq!(fs::read(&path).unwrap(), b"previous");
    }

    /// Resequencing re-plans the whole namespace, so it takes the same capture: a mode change
    /// between the first plan and the resequence is refused instead of being sampled again.
    #[test]
    fn a_permission_change_between_planning_and_resequencing_is_refused() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"previous").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o640)).unwrap();
        let outputs = [artifact_for(&cache, &path, 0o640, 0o100000)];
        let validated = outputs
            .iter()
            .map(ValidatedDestination::capture)
            .collect::<Result<Vec<_>, _>>()
            .unwrap();
        let mut plan = BackupPlan::plan(&outputs, &validated).unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        let next = plan.sequence.wrapping_add(1);
        let refusal = plan
            .resequence(&outputs, &validated, next)
            .expect_err("a mode change between planning and resequencing must be refused");
        assert!(
            format!("{refusal}")
                .contains("changed after it was validated and before it was backed up"),
            "{refusal}"
        );
    }

    /// PR87-R9-B1: the authorization carries the observed link count, so a destination whose link
    /// count changed after the guard pass is refused like any other permission change.
    #[test]
    fn an_authorized_link_count_that_differs_is_refused() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"previous").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        let outputs = [artifact_for(&cache, &path, 0o644, 0o100000)];
        let metadata = fs::symlink_metadata(&path).unwrap();
        let identity = file_identity(&metadata);
        let authorized = [AuthorizedDestination::observed(
            path.clone(),
            identity.0,
            identity.1,
            0o644,
            unsafe { libc::geteuid() },
            unsafe { libc::getegid() },
            2,
        )];
        let refusal = cache
            .restore_outputs_authorized(&outputs, &authorized, RestorePolicy::default())
            .expect_err("an authorized link count that no longer holds must be refused");
        assert!(
            format!("{refusal}").contains("after the permission guards authorized reuse"),
            "{refusal}"
        );
        assert_eq!(fs::read(&path).unwrap(), b"previous");
    }

    fn artifact_for(cache: &Cache, path: &Path, mode: u32, file_type: u32) -> OutputArtifact {
        let content = cache.put_bytes(b"cached").unwrap();
        OutputArtifact {
            path: path.to_path_buf(),
            kind: OutputKind::File,
            content: Some(content),
            unix_mode: Some(mode),
            unix_file_type: Some(file_type),
            permission: None,
            unix_uid: Some(unsafe { libc::geteuid() }),
            unix_gid: Some(unsafe { libc::getegid() }),
            unix_accessed_ns: Some(1),
            unix_modified_ns: Some(1),
            artifact_version: OUTPUT_ARTIFACT_VERSION,
            allows_create: true,
        }
    }

    #[test]
    fn version_three_records_a_normalized_mode_and_regular_type() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"cached").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        let artifact = crate::output_from_path(&cache, &path, false, true).unwrap();
        assert_eq!(artifact.artifact_version, 3);
        assert_eq!(artifact.unix_mode, Some(0o644));
        assert_eq!(artifact.unix_file_type, Some(0o100000));
        cache
            .restore_outputs(&[artifact], RestorePolicy::default())
            .unwrap();
        assert_eq!(
            fs::metadata(&path).unwrap().permissions().mode() & 0o7777,
            0o644
        );
    }

    #[test]
    fn a_full_st_mode_is_not_accepted_as_a_permission_mask() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"user").unwrap();
        let artifact = artifact_for(&cache, &path, 0o100644, 0o100000);
        assert!(matches!(
            cache.restore_outputs(&[artifact], RestorePolicy::default()),
            Err(CacheError::OutputPrecondition { .. })
        ));
        assert_eq!(fs::read(&path).unwrap(), b"user");
    }

    #[test]
    fn a_non_regular_recorded_type_is_refused() {
        let directory = tempfile::tempdir().unwrap();
        let cache = Cache::open(directory.path().join("cache")).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"user").unwrap();
        let artifact = artifact_for(&cache, &path, 0o644, 0o040000);
        assert!(matches!(
            cache.restore_outputs(&[artifact], RestorePolicy::default()),
            Err(CacheError::OutputPrecondition { .. })
        ));
        assert_eq!(fs::read(&path).unwrap(), b"user");
    }
}

/// TJ-ADV-001, Property A as tested here: restore-attempt cleanup.
///
/// The property these tests establish: after a **successful** restore, and after the recoverable
/// injected soft failure that exercises the rollback path of `restore_outputs`, no permission
/// state, private backup namespace or restore intent of that attempt survives, and the next
/// `Cache::restore_outputs` of the same record succeeds.
///
/// Scope, stated so the evidence is not read as more than it is. These tests call
/// `Cache::restore_outputs` directly. They do not run candidate lookup, admission, guard validation
/// or the production reporting path that returns `Reused`, so a successful second restore is not
/// evidence of a successful second execution-level cache hit. A rollback that itself fails is
/// covered separately: `rollback_restoration` returns `RestorationRollback` and keeps the private
/// backup, because that link is then the only copy of the caller's previous bytes, and the restore
/// intent that names it survives too. So no universal no-residue claim is made for that case.
/// Stored admission observations and the execution cache are out of scope here; the permission
/// guards and the admission gate are covered by the `tracejit-core` tests in the same change.
///
/// What is inspected, and what is not. The tests check bytes, mode, device, inode, ownership, link
/// count and named transaction residue. They do not establish preservation of timestamps,
/// arbitrary extended attributes, or every possible filesystem side effect.
///
/// Each test names the mutation that makes it fail in its own doc comment. The mutation is applied
/// by hand and reverted; it is never committed.
#[cfg(test)]
mod tj_adv_001_permission_state_tests {
    use super::*;
    use std::os::unix::fs::{MetadataExt, PermissionsExt};

    /// The worker test the soft-failure test selects in its child process.
    const WORKER_TEST: &str = "tj_adv_001_permission_state_tests::restore_worker";

    /// Owns the worker process and its pause handshake.
    ///
    /// Every exit path runs `Drop`: a panic in the witness assertions still writes the release
    /// marker, kills the worker and reaps it, so the fixture directory is never removed under a
    /// live worker and no process outlives a failed assertion. `wait_with_deadline` gives the worker
    /// its own bound; a worker that exceeds it is killed and reaped, and the result is reported as
    /// a failure after that cleanup, never instead of it.
    struct WorkerGuard {
        child: Option<std::process::Child>,
        resume: PathBuf,
        released: bool,
    }

    impl WorkerGuard {
        /// Release the pause handshake. The result is returned, not discarded.
        fn release(&mut self) -> std::io::Result<()> {
            self.released = true;
            fs::write(&self.resume, b"resume\n")
        }

        /// Wait for the worker up to `timeout`, killing and reaping it on expiry.
        fn wait_with_deadline(&mut self, timeout: Duration) -> Option<std::process::ExitStatus> {
            let deadline = Instant::now() + timeout;
            loop {
                let observed = { self.child.as_mut()?.try_wait() };
                match observed {
                    Ok(Some(status)) => {
                        self.child = None;
                        return Some(status);
                    }
                    Ok(None) if Instant::now() < deadline => {
                        std::thread::sleep(Duration::from_millis(5));
                    }
                    _ => {
                        self.terminate();
                        return None;
                    }
                }
            }
        }

        fn terminate(&mut self) {
            if let Some(mut child) = self.child.take() {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    }

    impl Drop for WorkerGuard {
        fn drop(&mut self) {
            if !self.released {
                let _ = fs::write(&self.resume, b"resume\n");
            }
            self.terminate();
        }
    }

    /// A file artifact publishing `bytes` with `mode` at `path`.
    fn artifact(cache: &Cache, path: &Path, bytes: &[u8], mode: u32) -> OutputArtifact {
        OutputArtifact {
            path: path.to_path_buf(),
            kind: OutputKind::File,
            content: Some(cache.put_bytes(bytes).unwrap()),
            unix_mode: Some(mode),
            unix_file_type: Some(0o100000),
            permission: None,
            unix_uid: Some(unsafe { libc::geteuid() }),
            unix_gid: Some(unsafe { libc::getegid() }),
            unix_accessed_ns: Some(1),
            unix_modified_ns: Some(1),
            artifact_version: OUTPUT_ARTIFACT_VERSION,
            allows_create: true,
        }
    }

    fn entries_named(directory: &Path, prefix: &str) -> Vec<PathBuf> {
        let mut found = Vec::new();
        for entry in fs::read_dir(directory).expect("readable directory") {
            let entry = entry.expect("directory entry");
            if entry.file_name().to_string_lossy().starts_with(prefix) {
                found.push(entry.path());
            }
        }
        found
    }

    /// Names a restore left in the destination directory: the private backup directories that hold
    /// the rollback links. A stale one is a permission-bearing `0700` directory inside the user's
    /// workspace that the next execution can see.
    fn backup_namespaces(directory: &Path) -> Vec<PathBuf> {
        entries_named(directory, RESTORE_BACKUP_PREFIX)
    }

    /// Restore intents a restore left in the cache root. A stale one makes the *next* execution
    /// refuse its hit as an interrupted restore.
    fn restore_intents(root: &Path) -> Vec<PathBuf> {
        entries_named(root, "restore-intent.")
    }

    fn mode_of(path: &Path) -> u32 {
        fs::metadata(path)
            .expect("inspected path")
            .permissions()
            .mode()
            & 0o7777
    }

    /// Device, inode, UID, GID and link count. A rollback restores the same inode, so these must be
    /// the pre-attempt values; a completed restore publishes a newly staged inode by design.
    fn identity_of(path: &Path) -> (u64, u64, u32, u32, u64) {
        use std::os::unix::fs::MetadataExt;
        let metadata = fs::metadata(path).expect("inspected path");
        (
            metadata.dev(),
            metadata.ino(),
            metadata.uid(),
            metadata.gid(),
            metadata.nlink(),
        )
    }

    /// A restore that fails on the second of two outputs has already replaced the first one. The
    /// rollback must put the first destination back exactly, including its permission state, and no
    /// transaction state may stay behind, because the next execution starts from the workspace this
    /// attempt returned.
    ///
    /// The restore that fails on the second output runs in a child process, not on a thread of the
    /// test binary. The three fault hooks are placed in the child's environment before it starts,
    /// so the test process never mutates its own environment and no other test thread can observe
    /// the injected configuration. The child is itself the `restore_worker` test below, selected
    /// with `--exact` and `--ignored`.
    ///
    /// Caught mutations: (1) check the armed fault against the second destination during
    /// prevalidation instead of in the apply loop. The pause marker is then never written and the
    /// first output is never published, so the test fails at its witness, even though every
    /// post-return assertion would still pass. (2) Skip `rollback_restoration(&applied, error)` in
    /// the injected-failure arm of `restore_outputs`: the first destination then keeps the cached
    /// bytes and the cached mode (`cached-one`, `0600`), and the post-rollback assertions fail.
    #[test]
    fn a_soft_failed_two_output_restore_leaves_no_restored_permission_state() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().join("cache");
        let cache = Cache::open(&root).unwrap();
        let first = directory.path().join("one.txt");
        let second = directory.path().join("two.txt");
        fs::write(&first, b"original-one").unwrap();
        fs::write(&second, b"original-two").unwrap();
        fs::set_permissions(&first, fs::Permissions::from_mode(0o644)).unwrap();
        fs::set_permissions(&second, fs::Permissions::from_mode(0o644)).unwrap();
        let artifacts = [
            artifact(&cache, &first, b"cached-one", 0o600),
            artifact(&cache, &second, b"cached-two", 0o640),
        ];

        let before = (identity_of(&first), identity_of(&second));
        // The apply loop publishes each output in turn, so the first destination is replaced before
        // the second one is considered. That intermediate state is the witness this test needs: it
        // cannot be reconstructed afterwards, because a successful rollback puts the original inode
        // back. The worker stops at the per-output pause handshake, which the cache writes as
        // `<marker>.paused` and releases on `<marker>.resume`.
        let marker = directory.path().join("restore-pause");
        let ready = PathBuf::from(format!("{}.paused", marker.display()));
        let resume = PathBuf::from(format!("{}.resume", marker.display()));
        let spec = directory.path().join("worker-spec.json");
        let outcome = directory.path().join("worker-result.json");
        fs::write(&spec, serde_json::to_vec(&artifacts).unwrap()).unwrap();

        // The environment-dependent worker runs in its own process. The hooks are established in
        // the child's environment before it starts, so this test never mutates the environment of
        // the test process and no other test thread can observe the injected configuration.
        let child = std::process::Command::new(std::env::current_exe().expect("the test binary"))
            .arg("--exact")
            .arg(WORKER_TEST)
            .arg("--ignored")
            .arg("--nocapture")
            .env("TRACEJIT_TEST_RESTORE_FAIL_PATH", &second)
            .env("TRACEJIT_TEST_RESTORE_PAUSE_PATH", &second)
            .env("TRACEJIT_TEST_RESTORE_PAUSE_MARKER", &marker)
            .env("TJ_ADV_001_ROOT", &root)
            .env("TJ_ADV_001_SPEC", &spec)
            .env("TJ_ADV_001_RESULT", &outcome)
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .spawn()
            .expect("the restore worker must start");
        let mut worker = WorkerGuard {
            child: Some(child),
            resume,
            released: false,
        };

        // Wait for the worker's own pause marker. The bound is generous because the worker itself
        // waits up to 60 s for the release, so a slow controller does not fail a correct restore.
        // A worker that exits without pausing ends the wait early, so an early refusal is reported
        // as an unverified witness instead of a timeout.
        let deadline = Instant::now() + Duration::from_secs(45);
        loop {
            if ready.exists() || Instant::now() >= deadline {
                break;
            }
            let exited = matches!(
                worker.child.as_mut().map(std::process::Child::try_wait),
                Some(Ok(Some(_)))
            );
            if exited {
                break;
            }
            std::thread::sleep(Duration::from_millis(2));
        }
        // The witness is only valid while the worker is still paused in the apply loop. A worker
        // that has already finished cannot be observed, and that is reported, not guessed.
        let paused = ready.exists()
            && matches!(
                worker.child.as_mut().map(std::process::Child::try_wait),
                Some(Ok(None))
            );
        if paused {
            // Independent witness: the first destination is already the published staged output.
            assert_eq!(
                fs::read(&first).unwrap(),
                b"cached-one",
                "the first output must be published before the second output is reached"
            );
            assert_eq!(
                mode_of(&first),
                0o600,
                "the published first output must carry its recorded mode"
            );
            assert_ne!(
                identity_of(&first),
                before.0,
                "the published first output must be the staged inode, not the pre-attempt one"
            );
        }

        // Release, then bound the worker with its own deadline. Neither result is discarded: a
        // failed release is reported, and a worker that outlives the deadline is killed and reaped
        // before the failure is reported.
        let released = worker.release();
        let status = worker.wait_with_deadline(Duration::from_secs(30));
        assert!(
            released.is_ok(),
            "the pause handshake could not be released: {released:?}"
        );
        let status = status.expect("the worker exceeded its deadline and was killed");
        assert!(status.success(), "the worker exited with {status}");
        assert!(
            paused,
            "the worker never paused at the second output while this test could observe it, so the apply-loop witness is unverified"
        );

        // The refusal itself is checked through the worker's own report, so this test cannot pass on
        // an unrelated precondition failure that happened to name the second destination. It must
        // carry the exact injected reason.
        let reported: serde_json::Value = serde_json::from_slice(
            &fs::read(&outcome).expect("the worker must report its refusal"),
        )
        .expect("the worker report must be JSON");
        assert_eq!(reported["outcome"], serde_json::json!("refused"));
        assert_eq!(
            reported["path"],
            serde_json::json!(second.display().to_string()),
            "the refusal must name the second destination, not refuse before the apply loop"
        );
        assert_eq!(
            reported["reason"],
            serde_json::json!("injected restoration failure"),
            "the refusal must be exactly the injected restoration failure"
        );

        // 1. The permission state of the workspace is the one the attempt started from. The first
        //    output was applied and rolled back; the second was never applied. The rollback restores
        //    the original inode, so its device, inode, UID, GID and link count are unchanged too.
        assert_eq!(mode_of(&first), 0o644);
        assert_eq!(fs::read(&first).unwrap(), b"original-one");
        assert_eq!(mode_of(&second), 0o644);
        assert_eq!(fs::read(&second).unwrap(), b"original-two");
        assert_eq!(
            identity_of(&first),
            before.0,
            "the rolled-back first destination must keep its device, inode, uid, gid and link count"
        );
        assert_eq!(
            identity_of(&second),
            before.1,
            "the never-applied second destination must keep its device, inode, uid, gid and link count"
        );

        // 2. No observation or transaction marker of the attempt survives: no private backup
        //    namespace in the workspace and no restore intent in the cache root.
        assert!(
            backup_namespaces(directory.path()).is_empty(),
            "a private backup namespace survived: {:?}",
            backup_namespaces(directory.path())
        );
        assert!(
            restore_intents(&root).is_empty(),
            "a restore intent survived: {:?}",
            restore_intents(&root)
        );

        // 3. The failed attempt does not poison the next restore: a freshly opened cache reports no
        //    interrupted restore, and the same record restores with the recorded permission state
        //    rather than the state the failed attempt left. This is a successful restore, not an
        //    execution-level cache hit.
        let cache = Cache::open(&root).unwrap();
        assert!(
            !cache.has_interrupted_restore(),
            "a failed attempt must not be reported as an interrupted restore"
        );
        cache
            .restore_outputs(&artifacts, RestorePolicy::default())
            .unwrap();
        assert_eq!(mode_of(&first), 0o600);
        assert_eq!(fs::read(&first).unwrap(), b"cached-one");
        assert_eq!(mode_of(&second), 0o640);
        assert_eq!(fs::read(&second).unwrap(), b"cached-two");
        assert_eq!(identity_of(&first).4, 1, "a restored output has one link");
        assert_eq!(identity_of(&second).4, 1, "a restored output has one link");
    }

    /// A restore whose rollback fails must keep the only copy of the previous destination and the
    /// restore intent that names it. The first output is applied, the second is refused by the
    /// injected failure, and the first destination has been replaced by a directory in between, so
    /// the rollback rename of its backup fails. That backup link is then the only name of the
    /// caller's previous bytes, and the intent is the record recovery needs to find it.
    ///
    /// Caught mutations: (1) clear the intent without checking that the rollback and its cleanup
    /// completed; (2) remove every planned backup on the failed-restore path even when its rollback
    /// failed. Both lose the previous bytes and leave no marker that anything is recoverable.
    #[test]
    fn a_failed_rollback_keeps_the_only_backup_and_the_restore_intent() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().join("cache");
        let cache = Cache::open(&root).unwrap();
        let first = directory.path().join("one.txt");
        let second = directory.path().join("two.txt");
        fs::write(&first, b"original-one").unwrap();
        fs::write(&second, b"original-two").unwrap();
        fs::set_permissions(&first, fs::Permissions::from_mode(0o644)).unwrap();
        fs::set_permissions(&second, fs::Permissions::from_mode(0o644)).unwrap();
        let artifacts = [
            artifact(&cache, &first, b"cached-one", 0o600),
            artifact(&cache, &second, b"cached-two", 0o640),
        ];
        let marker = directory.path().join("rollback-pause");
        let ready = PathBuf::from(format!("{}.paused", marker.display()));
        let resume = PathBuf::from(format!("{}.resume", marker.display()));
        let spec = directory.path().join("worker-spec.json");
        let outcome = directory.path().join("worker-result.json");
        fs::write(&spec, serde_json::to_vec(&artifacts).unwrap()).unwrap();

        // The worker pauses before the second output is refused. The first output has been applied
        // by then, so replacing its path with a non-empty directory makes the rollback rename of
        // the first backup fail while every unlink of a backup link still succeeds.
        let child = std::process::Command::new(std::env::current_exe().expect("the test binary"))
            .arg("--exact")
            .arg(WORKER_TEST)
            .arg("--ignored")
            .arg("--nocapture")
            .env("TRACEJIT_TEST_RESTORE_FAIL_PATH", &second)
            .env("TRACEJIT_TEST_RESTORE_PAUSE_PATH", &second)
            .env("TRACEJIT_TEST_RESTORE_PAUSE_MARKER", &marker)
            .env("TJ_ADV_001_ROOT", &root)
            .env("TJ_ADV_001_SPEC", &spec)
            .env("TJ_ADV_001_RESULT", &outcome)
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .spawn()
            .expect("the restore worker must start");
        let mut worker = WorkerGuard {
            child: Some(child),
            resume,
            released: false,
        };

        let deadline = Instant::now() + Duration::from_secs(45);
        while !ready.exists() && Instant::now() < deadline {
            let exited = matches!(
                worker.child.as_mut().map(std::process::Child::try_wait),
                Some(Ok(Some(_)))
            );
            if exited {
                break;
            }
            std::thread::sleep(Duration::from_millis(2));
        }
        let paused = ready.exists()
            && matches!(
                worker.child.as_mut().map(std::process::Child::try_wait),
                Some(Ok(None))
            );
        if paused {
            fs::remove_file(&first).unwrap();
            fs::create_dir(&first).unwrap();
            fs::write(first.join("blocker"), b"not a file destination").unwrap();
        }
        let released = worker.release();
        let status = worker.wait_with_deadline(Duration::from_secs(30));
        assert!(
            released.is_ok(),
            "the pause handshake could not be released: {released:?}"
        );
        let status = status.expect("the worker exceeded its deadline and was killed");
        assert!(status.success(), "the worker exited with {status}");
        assert!(
            paused,
            "the worker never paused before the injected failure"
        );

        let reported: serde_json::Value = serde_json::from_slice(
            &fs::read(&outcome).expect("the worker must report its refusal"),
        )
        .expect("the worker report must be JSON");
        assert_eq!(reported["outcome"], serde_json::json!("other"));
        let detail = reported["detail"].as_str().unwrap_or_default();
        assert!(
            detail.contains("rollback also failed"),
            "the refusal must be a failed rollback, got: {detail}"
        );

        // The backup link of the applied first output is the only remaining name of its previous
        // inode. It must survive, and the restore intent that names it must survive too.
        let namespaces = backup_namespaces(directory.path());
        assert_eq!(
            namespaces.len(),
            1,
            "the namespace that owns the surviving backup must stay: {namespaces:?}"
        );
        let backup = namespaces[0].join("0");
        assert!(
            backup.is_file(),
            "the only backup link of the previous first output was deleted"
        );
        assert_eq!(fs::read(&backup).unwrap(), b"original-one");
        assert!(
            namespaces[0].join(BACKUP_OWNERSHIP_FILE).is_file(),
            "the namespace must keep the ownership token that proves the link is its own"
        );
        assert!(
            !namespaces[0].join("1").exists(),
            "the backup of the never-applied second output must be released"
        );
        assert!(
            !restore_intents(&root).is_empty(),
            "the restore intent must survive a failed rollback so recovery can name the backup"
        );
        let reopened = Cache::open(&root).unwrap();
        assert!(
            reopened.has_interrupted_restore(),
            "the surviving intent must make the next run refuse a hit"
        );
    }

    /// A rollback failure on a destination that had no backup (the restore created it) still keeps
    /// the restore intent. No backup link survives in that case, but the workspace was not returned
    /// to its pre-restore state, so the next run must still refuse a hit instead of accepting it.
    #[test]
    fn a_rollback_failure_without_a_backup_keeps_the_restore_intent() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().join("cache");
        let cache = Cache::open(&root).unwrap();
        let first = directory.path().join("created.txt");
        let second = directory.path().join("two.txt");
        assert!(!first.exists());
        fs::write(&second, b"original-two").unwrap();
        fs::set_permissions(&second, fs::Permissions::from_mode(0o644)).unwrap();
        let artifacts = [
            artifact(&cache, &first, b"cached-one", 0o600),
            artifact(&cache, &second, b"cached-two", 0o640),
        ];
        let marker = directory.path().join("created-pause");
        let ready = PathBuf::from(format!("{}.paused", marker.display()));
        let resume = PathBuf::from(format!("{}.resume", marker.display()));
        let spec = directory.path().join("worker-spec.json");
        let outcome = directory.path().join("worker-result.json");
        fs::write(&spec, serde_json::to_vec(&artifacts).unwrap()).unwrap();

        let child = std::process::Command::new(std::env::current_exe().expect("the test binary"))
            .arg("--exact")
            .arg(WORKER_TEST)
            .arg("--ignored")
            .arg("--nocapture")
            .env("TRACEJIT_TEST_RESTORE_FAIL_PATH", &second)
            .env("TRACEJIT_TEST_RESTORE_PAUSE_PATH", &second)
            .env("TRACEJIT_TEST_RESTORE_PAUSE_MARKER", &marker)
            .env("TJ_ADV_001_ROOT", &root)
            .env("TJ_ADV_001_SPEC", &spec)
            .env("TJ_ADV_001_RESULT", &outcome)
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .spawn()
            .expect("the restore worker must start");
        let mut worker = WorkerGuard {
            child: Some(child),
            resume,
            released: false,
        };
        let deadline = Instant::now() + Duration::from_secs(45);
        while !ready.exists() && Instant::now() < deadline {
            let exited = matches!(
                worker.child.as_mut().map(std::process::Child::try_wait),
                Some(Ok(Some(_)))
            );
            if exited {
                break;
            }
            std::thread::sleep(Duration::from_millis(2));
        }
        let paused = ready.exists()
            && matches!(
                worker.child.as_mut().map(std::process::Child::try_wait),
                Some(Ok(None))
            );
        if paused {
            // A created destination has no backup. Replacing it with a directory makes the
            // rollback's `remove_file` fail, so the rollback is incomplete without a kept link.
            fs::remove_file(&first).unwrap();
            fs::create_dir(&first).unwrap();
            fs::write(first.join("blocker"), b"not a file destination").unwrap();
        }
        let released = worker.release();
        let status = worker.wait_with_deadline(Duration::from_secs(30));
        assert!(
            released.is_ok(),
            "the pause handshake could not be released: {released:?}"
        );
        let status = status.expect("the worker exceeded its deadline and was killed");
        assert!(status.success(), "the worker exited with {status}");
        assert!(
            paused,
            "the worker never paused before the injected failure"
        );

        let reported: serde_json::Value = serde_json::from_slice(
            &fs::read(&outcome).expect("the worker must report its refusal"),
        )
        .expect("the worker report must be JSON");
        assert_eq!(reported["outcome"], serde_json::json!("other"));
        let detail = reported["detail"].as_str().unwrap_or_default();
        assert!(
            detail.contains("rollback also failed"),
            "the refusal must be a failed rollback, got: {detail}"
        );
        assert_eq!(fs::read(&second).unwrap(), b"original-two");
        assert_eq!(
            fs::metadata(&second).unwrap().nlink(),
            1,
            "the unapplied second output must keep one link"
        );
        assert!(
            backup_namespaces(directory.path()).is_empty(),
            "no backup link survives when the created output had none"
        );
        assert!(
            !restore_intents(&root).is_empty(),
            "an incomplete rollback must keep the restore intent even without a kept backup"
        );
        let reopened = Cache::open(&root).unwrap();
        assert!(reopened.has_interrupted_restore());
    }

    /// A failed restore whose rollback succeeds but whose backup cleanup fails keeps the restore
    /// intent and reports a fatal `RestorationRollback`. The workspace is back at its pre-restore
    /// state, but the transaction could not be proven unwound, so the next run must still refuse.
    #[test]
    fn a_failed_restore_whose_cleanup_fails_keeps_the_restore_intent() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().join("cache");
        let cache = Cache::open(&root).unwrap();
        let first = directory.path().join("one.txt");
        let second = directory.path().join("two.txt");
        fs::write(&first, b"original-one").unwrap();
        fs::write(&second, b"original-two").unwrap();
        fs::set_permissions(&first, fs::Permissions::from_mode(0o644)).unwrap();
        fs::set_permissions(&second, fs::Permissions::from_mode(0o644)).unwrap();
        let artifacts = [
            artifact(&cache, &first, b"cached-one", 0o600),
            artifact(&cache, &second, b"cached-two", 0o640),
        ];

        fault::arm(second.clone());
        fault::arm_cleanup_failure("0", io::ErrorKind::PermissionDenied);
        let result = cache.restore_outputs(&artifacts, RestorePolicy::default());
        fault::disarm();
        fault::disarm_cleanup_failure();

        match result {
            Err(CacheError::RestorationRollback { reason }) => {
                assert!(reason.contains("injected restoration failure"), "{reason}");
                assert!(
                    reason.contains("the restore intent was kept"),
                    "the report must say the recovery information was kept: {reason}"
                );
            }
            other => panic!("an incomplete cleanup must stay fatal, got {other:?}"),
        }
        assert_eq!(fs::read(&first).unwrap(), b"original-one");
        assert_eq!(mode_of(&first), 0o644);
        assert_eq!(fs::metadata(&first).unwrap().nlink(), 1);
        assert_eq!(fs::read(&second).unwrap(), b"original-two");
        assert_eq!(fs::metadata(&second).unwrap().nlink(), 1);
        assert!(
            cache.restore_intent_path().is_file(),
            "a cleanup failure must keep the restore intent"
        );
    }

    /// Worker for `a_soft_failed_two_output_restore_leaves_no_restored_permission_state`.
    ///
    /// It runs in its own process so the fault hooks are placed in the child's environment before
    /// it starts. `#[ignore]` keeps it out of an ordinary run; the parent selects it with `--exact`
    /// and `--ignored`. It reports the outcome as JSON instead of failing on the expected refusal,
    /// so a controlled refusal is not read as a harness failure.
    #[test]
    #[ignore = "spawned by a_soft_failed_two_output_restore_leaves_no_restored_permission_state"]
    fn restore_worker() {
        let Ok(root) = std::env::var("TJ_ADV_001_ROOT") else {
            return;
        };
        let spec = fs::read(std::env::var("TJ_ADV_001_SPEC").expect("the spec path"))
            .expect("the spec bytes");
        let artifacts: Vec<OutputArtifact> = serde_json::from_slice(&spec).expect("the artifacts");
        let cache = Cache::open(&root).expect("the worker cache");
        let report = match cache.restore_outputs(&artifacts, RestorePolicy::default()) {
            Err(CacheError::OutputPrecondition { path, reason }) => serde_json::json!({
                "outcome": "refused",
                "path": path.display().to_string(),
                "reason": reason,
            }),
            Err(other) => serde_json::json!({
                "outcome": "other",
                "detail": format!("{other}"),
            }),
            Ok(_) => serde_json::json!({ "outcome": "restored" }),
        };
        fs::write(
            std::env::var("TJ_ADV_001_RESULT").expect("the result path"),
            serde_json::to_vec(&report).expect("the report bytes"),
        )
        .expect("the worker must record its result");
    }

    /// A completed restore must not leave its private backup namespace or its restore intent behind
    /// either. The namespace is created `0700`, so a leftover one is a permission state the next
    /// run can observe, and the intent forces the next restore to be refused.
    ///
    /// Caught mutation: skip `remove_backup_directories(&plan)` in `restore_outputs`. The completed
    /// restore then leaves `.tracejit-restore-backup.<sequence>.d` in the destination directory, and
    /// the assertion below names it.
    #[test]
    fn a_completed_restore_leaves_no_permission_state_of_its_own() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().join("cache");
        let cache = Cache::open(&root).unwrap();
        let path = directory.path().join("out.txt");
        fs::write(&path, b"original").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        let artifacts = [artifact(&cache, &path, b"cached", 0o600)];

        // Every cleanup assertion is made after each successful restore, not only after the last
        // one, so a residue from the first restore cannot be excused by the second.
        cache
            .restore_outputs(&artifacts, RestorePolicy::default())
            .unwrap();
        assert_eq!(mode_of(&path), 0o600);
        assert_eq!(fs::read(&path).unwrap(), b"cached");
        assert_eq!(identity_of(&path).4, 1, "a restored output has one link");
        assert!(
            backup_namespaces(directory.path()).is_empty(),
            "a private backup namespace survived the first restore: {:?}",
            backup_namespaces(directory.path())
        );
        assert!(
            restore_intents(&root).is_empty(),
            "a restore intent survived the first restore: {:?}",
            restore_intents(&root)
        );

        // The next restore of the same record succeeds rather than being refused by state this one
        // left. This is a restore, not an execution-level cache hit.
        let cache = Cache::open(&root).unwrap();
        assert!(!cache.has_interrupted_restore());
        cache
            .restore_outputs(&artifacts, RestorePolicy::default())
            .unwrap();
        assert_eq!(mode_of(&path), 0o600);
        assert_eq!(fs::read(&path).unwrap(), b"cached");
        assert_eq!(identity_of(&path).4, 1, "a restored output has one link");
        assert!(
            backup_namespaces(directory.path()).is_empty(),
            "a private backup namespace survived the second restore: {:?}",
            backup_namespaces(directory.path())
        );
        assert!(
            restore_intents(&root).is_empty(),
            "a restore intent survived the second restore: {:?}",
            restore_intents(&root)
        );
    }
}
