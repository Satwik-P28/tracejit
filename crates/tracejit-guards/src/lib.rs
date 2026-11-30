use serde::{Deserialize, Serialize};
use std::ffi::{CStr, OsString};
use std::fs::{self, File};
use std::io::{self, Read};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use tracejit_effects::{
    DirectoryEnumerationRequest, ExecutionIdentity, FileDescriptorIdentity, FileFingerprint,
    FilesystemStats, FilesystemStatsSource, Hash, InputDependency, NamespaceIdentity,
    RuntimeIdentity,
};

mod profile;

pub use profile::{take as take_guard_profile, GuardProfile, PassStats};

/// Whether a fresh run could open this path for writing at all.
///
/// Content, timestamps and inode are deliberately excluded: only the property that decides
/// between `EACCES`/`EISDIR` and a successful overwrite is part of the output pre-state contract.
fn writable_regular_file(metadata: &fs::Metadata) -> bool {
    metadata.file_type().is_file()
        && metadata.mode() & 0o222 != 0
        && (metadata.uid() == unsafe { libc::geteuid() } || metadata.mode() & 0o002 != 0)
}

#[derive(Debug, thiserror::Error)]
pub enum GuardError {
    #[error("could not read {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: io::Error,
    },
    #[error("canonical serialization failed: {0}")]
    Serialization(#[from] serde_json::Error),
    #[error("could not inspect runtime identity: {0}")]
    Runtime(String),
    #[error("could not establish the inherited descriptor table: {0}")]
    DescriptorEnumeration(String),
}

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq, Serialize, Deserialize)]
pub enum GuardMode {
    Fast,
    #[default]
    Strict,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum Guard {
    ExecutableHash {
        path: PathBuf,
        expected: Hash,
    },
    FileHash {
        path: PathBuf,
        expected: Hash,
    },
    FileMetadata {
        path: PathBuf,
        expected: FileFingerprint,
    },
    /// A directory that was opened, not inspected.
    ///
    /// Validation reproduces the observation instead of comparing a fingerprint: the path must
    /// still name the same directory (device, inode, mode and ownership), and this process must
    /// still be able to open it. Timestamps are deliberately not compared, because an `open` of a
    /// directory cannot report them; a program that reads them issues a `stat`, which produces a
    /// [`Guard::FileMetadata`] that does compare them.
    DirectoryOpened {
        path: PathBuf,
        expected: FileFingerprint,
        /// Access mode of the recorded open, so an `O_PATH` open is not replayed as a read.
        #[serde(default)]
        flags: i32,
        /// Credential set that performed the recorded open.
        #[serde(default)]
        credential: Option<Hash>,
    },
    /// The pre-state class of a path the command itself writes.
    ///
    /// Timestamps, size, inode and content are not compared: the audited compiler overwrites the
    /// path, so its old bytes are not an input to the artifact. What is compared is the property
    /// that decides whether the write can be attempted at all. An absent path and a writable
    /// regular file are one class; a directory, symlink, read-only file or special file is `Other`
    /// and never reuses.
    OutputPrestate {
        path: PathBuf,
        expected: tracejit_effects::OutputPrestateClass,
    },
    /// A directory enumeration replayed byte for byte.
    DirectoryEnumerated {
        path: PathBuf,
        requests: Vec<DirectoryEnumerationRequest>,
        expected: FileFingerprint,
        credential: Option<Hash>,
        mount_namespace: Option<NamespaceIdentity>,
    },
    /// A `statfs`/`fstatfs` observation replayed as the same kernel query.
    FilesystemStats {
        path: PathBuf,
        source: FilesystemStatsSource,
        expected: Option<FilesystemStats>,
        errno: Option<i32>,
        fingerprint: Option<FileFingerprint>,
        credential: Option<Hash>,
        mount_namespace: Option<NamespaceIdentity>,
    },
    /// An inherited regular-file descriptor read and the offset it must consume.
    InheritedStream {
        path: PathBuf,
        expected_hash: Option<Hash>,
        fingerprint: Option<FileFingerprint>,
        start_offset: u64,
        end_offset: u64,
    },
    /// Runtime-internal entropy fixed by a controlled-execution contract.
    ///
    /// The value itself cannot be re-observed: the kernel was deliberately bypassed. What can be
    /// checked is that the record belongs to the implemented contract, that its shape is the only
    /// one admitted, and that the runtime library that issued the call is still byte-identical.
    ControlledEntropy {
        library: PathBuf,
        expected: Hash,
        build_id: String,
        site_offset: u64,
        destination_offset: u64,
        module_offset: u64,
        length: u32,
        flags: i32,
        value: u64,
        contract: String,
    },
    /// An incidental runtime observation fixed by the compiler-runtime contract.
    ControlledRuntime {
        observation: tracejit_effects::ControlledRuntimeObservation,
        executable: PathBuf,
        expected: Hash,
        build_id: String,
        length: u32,
        value: u64,
        contract: String,
    },
    SymlinkTarget {
        path: PathBuf,
        expected: Option<PathBuf>,
    },
    SymlinkMetadata {
        path: PathBuf,
        expected: FileFingerprint,
    },
    /// A recorded permission check, replayed rather than approximated.
    ///
    /// The answer depends on credentials, path traversal, ACLs and mount options, none of which a
    /// content or metadata fingerprint reproduces, so validation asks the kernel again and
    /// requires the same success/`errno` answer.
    AccessCheck {
        path: PathBuf,
        mode: i32,
        flags: i32,
        expected: Option<i32>,
        /// Identity the recorded answer belongs to; a replay under different credentials is
        /// refused rather than trusted.
        #[serde(default)]
        credential: Option<Hash>,
    },
    /// A denied `open` re-validated from discretionary state, never by retrying the call.
    ///
    /// The call the program made is refused by the kernel for a reason the trace could not
    /// observe directly. What the guard can establish is that the recorded denial is still
    /// *explained*: the parent directory is the same object with the same metadata, it still
    /// carries no access ACL, the target is still absent (or still the same unwritable object),
    /// this process still has no effective capability to override the check, and the mode bits
    /// still deny the request. Every other reason a create can fail only makes the denial more
    /// certain, so a satisfied precondition is sufficient rather than merely correlated. The
    /// guard never re-issues the `open`, so validation cannot create the file it asks about.
    FailedOpen {
        path: PathBuf,
        parent: PathBuf,
        flags: i32,
        errno: i32,
        basis: tracejit_effects::DenialBasis,
        parent_fingerprint: FileFingerprint,
        target_fingerprint: Option<FileFingerprint>,
        #[serde(default)]
        credential: Option<Hash>,
    },
    /// A `fcntl` query about a standard descriptor.
    ///
    /// Descriptor 0 belongs to whoever started TraceJIT, so the observed value is an input and is
    /// re-observed on descriptor 0. Descriptors 1 and 2 are the capture pipe TraceJIT constructs,
    /// so their answer is a constant of that construction and is checked against it.
    DescriptorFlags {
        fd: i32,
        command: i32,
        value: i64,
        origin: tracejit_effects::DescriptorOrigin,
        #[serde(default)]
        credential: Option<Hash>,
    },
    EnvironmentValue {
        key: OsString,
        expected: Option<OsString>,
    },
    WorkingDirectory {
        expected: PathBuf,
    },
    RuntimeIdentity {
        expected: RuntimeIdentity,
    },
    NoUnexpectedEffects,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct GuardFailure {
    pub guard: Box<Guard>,
    pub reason: String,
    pub expected: String,
    pub actual: String,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct GuardReport {
    pub checked: usize,
    pub passed: usize,
    pub failure: Option<GuardFailure>,
}

pub fn hash_reader(reader: impl Read) -> Result<Hash, io::Error> {
    hash_reader_with_hint(reader, 0)
}

/// Read buffer for content verification.
///
/// A fixed 64 KiB buffer is a compromise chosen for small files, but most of the bytes a hit
/// hashes are shared libraries of 1–2 MiB: hashing `libc` alone costs 32 `read` calls at that size.
/// The buffer follows the file size, capped so a pathological file cannot make one allocation large,
/// and the digest is identical either way — only the number of syscalls and copies changes.
pub const CONTENT_READ_CHUNK_MAX: u64 = 1024 * 1024;

fn content_chunk_size(hint: u64) -> usize {
    usize::try_from(hint.clamp(64 * 1024, CONTENT_READ_CHUNK_MAX)).unwrap_or(64 * 1024)
}

fn hash_reader_with_hint(mut reader: impl Read, hint: u64) -> Result<Hash, io::Error> {
    let _scope = profile::Scoped::start(profile::Slot::Content);
    profile::count_content();
    let mut hasher = blake3::Hasher::new();
    let chunk = content_chunk_size(hint);
    // Small reads keep the stack buffer, which is cheaper than an allocation for the common
    // small-file case; large ones use one heap buffer sized to the file.
    let mut stack = [0_u8; 64 * 1024];
    let mut heap: Vec<u8> = Vec::new();
    if chunk > stack.len() {
        heap.resize(chunk, 0);
    }
    let buffer: &mut [u8] = if heap.is_empty() {
        &mut stack
    } else {
        &mut heap
    };
    loop {
        let read = reader.read(buffer)?;
        profile::count_read();
        if read == 0 {
            break;
        }
        profile::count_bytes(read as u64);
        hasher.update(&buffer[..read]);
    }
    Ok(Hash::from(hasher.finalize()))
}

pub fn hash_file(path: &Path) -> Result<Hash, GuardError> {
    profile::count_open();
    let file = {
        let _scope = profile::Scoped::start(profile::Slot::Open);
        File::open(path).map_err(|source| GuardError::Io {
            path: path.to_path_buf(),
            source,
        })?
    };
    // `fstat` on the already-open descriptor: one cheap syscall that lets the read buffer match
    // the file instead of guessing 64 KiB. The digest does not depend on it.
    let hint = file.metadata().map(|metadata| metadata.len()).unwrap_or(0);
    hash_reader_with_hint(file, hint).map_err(|source| GuardError::Io {
        path: path.to_path_buf(),
        source,
    })
}

pub fn canonical_hash<T: Serialize>(value: &T) -> Result<Hash, GuardError> {
    let bytes = serde_json::to_vec(value)?;
    Ok(Hash::from(blake3::hash(&bytes)))
}

#[cfg(unix)]
pub fn fingerprint(path: &Path) -> Result<FileFingerprint, GuardError> {
    profile::count_stat();
    let metadata = {
        let _scope = profile::Scoped::start(profile::Slot::Stat);
        fs::metadata(path).map_err(|source| GuardError::Io {
            path: path.to_path_buf(),
            source,
        })?
    };
    fingerprint_from_metadata(metadata)
}

#[cfg(unix)]
pub fn symlink_fingerprint(path: &Path) -> Result<FileFingerprint, GuardError> {
    profile::count_stat();
    let metadata = {
        let _scope = profile::Scoped::start(profile::Slot::Stat);
        fs::symlink_metadata(path).map_err(|source| GuardError::Io {
            path: path.to_path_buf(),
            source,
        })?
    };
    fingerprint_from_metadata(metadata)
}

#[cfg(unix)]
fn fingerprint_from_metadata(metadata: fs::Metadata) -> Result<FileFingerprint, GuardError> {
    use std::os::unix::fs::MetadataExt;

    let modified_ns =
        i128::from(metadata.mtime()) * 1_000_000_000_i128 + i128::from(metadata.mtime_nsec());
    let accessed_ns =
        i128::from(metadata.atime()) * 1_000_000_000_i128 + i128::from(metadata.atime_nsec());
    let changed_ns =
        i128::from(metadata.ctime()) * 1_000_000_000_i128 + i128::from(metadata.ctime_nsec());
    Ok(FileFingerprint {
        device: metadata.dev(),
        inode: metadata.ino(),
        size: metadata.size(),
        blocks: metadata.blocks(),
        block_size: metadata.blksize(),
        accessed_ns,
        modified_ns,
        changed_ns,
        mode: metadata.mode(),
        link_count: metadata.nlink(),
        uid: metadata.uid(),
        gid: metadata.gid(),
        device_id: metadata.rdev(),
    })
}

#[cfg(not(unix))]
pub fn fingerprint(path: &Path) -> Result<FileFingerprint, GuardError> {
    let metadata = fs::metadata(path).map_err(|source| GuardError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let modified_ns = metadata
        .modified()
        .ok()
        .and_then(|value| value.duration_since(std::time::UNIX_EPOCH).ok())
        .map_or(0, |value| value.as_nanos() as i128);
    Ok(FileFingerprint {
        device: 0,
        inode: 0,
        size: metadata.len(),
        blocks: 0,
        block_size: 0,
        accessed_ns: 0,
        modified_ns,
        changed_ns: 0,
        mode: u32::from(metadata.permissions().readonly()),
        link_count: 0,
        uid: 0,
        gid: 0,
        device_id: 0,
    })
}

#[cfg(not(unix))]
pub fn symlink_fingerprint(path: &Path) -> Result<FileFingerprint, GuardError> {
    fingerprint(path)
}

/// Detects any surviving descriptor above stderr in this process.
///
/// TraceJIT captures this before `Cache::open`, so `/proc/self/fd` is the inherited descriptor
/// table that the traced child will receive (cache descriptors opened later cannot be inherited by
/// a CLOEXEC-aware cache). The `opendir` handle itself is excluded by `dirfd`; otherwise merely
/// asking the question would report an extra descriptor.
///
/// A descriptor marked `FD_CLOEXEC` is skipped because the kernel removes it before the target
/// runs. Every other descriptor above stderr is returned. Enumeration is fail-closed: `readdir`
/// returns null both at end-of-directory and on error, so the error is checked explicitly; an
/// unreadable entry, a failed `fcntl`, or a failed `closedir` returns an error rather than a
/// successful empty scan. The caller refuses reuse on any error.
pub fn inherited_descriptor_beyond_stdin() -> Result<Option<i32>, GuardError> {
    let path = b"/proc/self/fd\0";
    // SAFETY: `path` is a NUL-terminated pathname. `opendir` returns null on failure, which is
    // handled below; the returned stream is closed on every exit path.
    let directory = unsafe { libc::opendir(path.as_ptr().cast()) };
    if directory.is_null() {
        return Err(enumeration_error("opendir", io::Error::last_os_error()));
    }
    let mut directory = LinuxDescriptorDirectory { directory };
    scan_inherited_descriptors(&mut directory, descriptor_is_cloexec)
        .map_err(|error| enumeration_error("scan", error))
}

/// A minimal view of the descriptor directory so the failure paths can be fault-injected in
/// unit tests. The production implementation is [`LinuxDescriptorDirectory`].
trait DescriptorDirectory {
    fn directory_fd(&self) -> Result<i32, io::Error>;
    fn next_fd(&mut self) -> Result<Option<i32>, io::Error>;
    fn close(&mut self) -> Result<(), io::Error>;
}

struct LinuxDescriptorDirectory {
    directory: *mut libc::DIR,
}

impl DescriptorDirectory for LinuxDescriptorDirectory {
    fn directory_fd(&self) -> Result<i32, io::Error> {
        // SAFETY: `self.directory` is a live DIR pointer for the lifetime of this value.
        let fd = unsafe { libc::dirfd(self.directory) };
        if fd < 0 {
            Err(io::Error::last_os_error())
        } else {
            Ok(fd)
        }
    }

    fn next_fd(&mut self) -> Result<Option<i32>, io::Error> {
        loop {
            // `readdir` uses null for both EOF and error. Clear errno first, then distinguish the
            // two instead of treating an interrupted or failed enumeration as an empty table.
            #[cfg(target_os = "linux")]
            // SAFETY: errno is thread-local and this process is the only writer in this thread.
            unsafe {
                *libc::__errno_location() = 0;
            }
            // SAFETY: `self.directory` remains live until `close` is called.
            let entry = unsafe { libc::readdir(self.directory) };
            if entry.is_null() {
                let error = io::Error::last_os_error();
                return if error.raw_os_error() == Some(0) {
                    Ok(None)
                } else {
                    Err(error)
                };
            }
            // SAFETY: a non-null dirent has a NUL-terminated d_name.
            let name = unsafe { CStr::from_ptr((*entry).d_name.as_ptr()) };
            if let Some(fd) = name.to_str().ok().and_then(|name| name.parse::<i32>().ok()) {
                return Ok(Some(fd));
            }
            // A non-numeric entry is not a descriptor number; keep scanning. It cannot make the
            // enumeration incomplete by itself.
        }
    }

    fn close(&mut self) -> Result<(), io::Error> {
        if self.directory.is_null() {
            return Ok(());
        }
        // SAFETY: the pointer came from opendir and is closed exactly once here.
        let result = unsafe { libc::closedir(self.directory) };
        self.directory = std::ptr::null_mut();
        if result == 0 {
            Ok(())
        } else {
            Err(io::Error::last_os_error())
        }
    }
}

fn scan_inherited_descriptors<D, F>(
    directory: &mut D,
    mut is_cloexec: F,
) -> Result<Option<i32>, io::Error>
where
    D: DescriptorDirectory,
    F: FnMut(i32) -> Result<bool, io::Error>,
{
    let scan = (|| {
        let directory_fd = directory.directory_fd()?;
        loop {
            let Some(fd) = directory.next_fd()? else {
                return Ok(None);
            };
            if fd < 3 || fd == directory_fd {
                continue;
            }
            if !is_cloexec(fd)? {
                return Ok(Some(fd));
            }
        }
    })();
    let close = directory.close();
    match (scan, close) {
        (Err(error), _) => Err(error),
        (Ok(_), Err(error)) => Err(error),
        (Ok(found), Ok(())) => Ok(found),
    }
}

fn descriptor_is_cloexec(fd: i32) -> Result<bool, io::Error> {
    // SAFETY: fcntl reads flags from a live descriptor in this process. A closed or replaced fd
    // returns an error, which fails the scan closed.
    let flags = unsafe { libc::fcntl(fd, libc::F_GETFD) };
    if flags < 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(flags & libc::FD_CLOEXEC != 0)
    }
}

fn enumeration_error(operation: &str, error: io::Error) -> GuardError {
    GuardError::DescriptorEnumeration(format!("/proc/self/fd {operation}: {error}"))
}

pub fn current_runtime_identity() -> Result<RuntimeIdentity, GuardError> {
    #[cfg(unix)]
    {
        let mut info = std::mem::MaybeUninit::<libc::utsname>::zeroed();
        // SAFETY: uname initializes the provided utsname on success. We check its return value.
        if unsafe { libc::uname(info.as_mut_ptr()) } != 0 {
            return Err(GuardError::Runtime(io::Error::last_os_error().to_string()));
        }
        // SAFETY: the successful uname call above initialized every field.
        let info = unsafe { info.assume_init() };
        let field = |value: &[libc::c_char]| {
            // SAFETY: utsname fields are fixed-size, NUL-terminated arrays on supported Unix systems.
            unsafe { CStr::from_ptr(value.as_ptr()) }
                .to_string_lossy()
                .into_owned()
        };
        #[cfg(target_os = "linux")]
        let domain_name = field(&info.domainname);
        #[cfg(not(target_os = "linux"))]
        let domain_name = String::new();
        let limit = |resource: libc::__rlimit_resource_t| -> Result<libc::rlimit, GuardError> {
            let mut value = std::mem::MaybeUninit::<libc::rlimit>::uninit();
            // SAFETY: getrlimit initializes `value` on success.
            if unsafe { libc::getrlimit(resource, value.as_mut_ptr()) } != 0 {
                return Err(GuardError::Runtime(io::Error::last_os_error().to_string()));
            }
            // SAFETY: the successful getrlimit call above initialized both fields.
            Ok(unsafe { value.assume_init() })
        };
        // The inherited limits are part of the runtime behavior and must match before a cached
        // result can be reused. The compiler contract lets an audited toolchain query and raise
        // its own stack limit, so the *inherited* values are the ones that define the identity.
        let stack_limit = limit(libc::RLIMIT_STACK)?;
        let nofile_limit = limit(libc::RLIMIT_NOFILE)?;
        let as_limit = limit(libc::RLIMIT_AS)?;
        let rss_limit = limit(libc::RLIMIT_RSS)?;
        #[cfg(target_os = "linux")]
        let stdin_link = Path::new("/proc/self/fd/0");
        #[cfg(not(target_os = "linux"))]
        let stdin_link = Path::new("/dev/fd/0");
        let stdin_target = fs::read_link(stdin_link)
            .map_err(|error| GuardError::Runtime(format!("could not inspect stdin: {error}")))?;
        // Access time is not an input to the command. Reading a fresh regular file can update it,
        // which would change the lookup key between two identical invocations and turn a sound
        // hit into a miss (`tr` was the reported case). Metadata a program can actually observe
        // through `fstat(0)` is recorded separately as its own dependency and guarded there.
        let stdin_fingerprint = fingerprint(stdin_link).ok().map(|mut fingerprint| {
            fingerprint.accessed_ns = 0;
            fingerprint
        });
        Ok(RuntimeIdentity {
            os: field(&info.sysname),
            architecture: field(&info.machine),
            kernel_release: field(&info.release),
            kernel_version: field(&info.version),
            hostname: field(&info.nodename),
            domain_name,
            // SAFETY: these calls have no preconditions and do not dereference memory.
            uid: unsafe { libc::getuid() },
            // SAFETY: these calls have no preconditions and do not dereference memory.
            euid: unsafe { libc::geteuid() },
            // SAFETY: these calls have no preconditions and do not dereference memory.
            gid: unsafe { libc::getgid() },
            // SAFETY: these calls have no preconditions and do not dereference memory.
            egid: unsafe { libc::getegid() },
            stack_limit_soft: stack_limit.rlim_cur,
            stack_limit_hard: stack_limit.rlim_max,
            nofile_limit_soft: nofile_limit.rlim_cur,
            nofile_limit_hard: nofile_limit.rlim_max,
            as_limit_soft: as_limit.rlim_cur,
            as_limit_hard: as_limit.rlim_max,
            rss_limit_soft: rss_limit.rlim_cur,
            rss_limit_hard: rss_limit.rlim_max,
            stdin: FileDescriptorIdentity {
                target: stdin_target,
                fingerprint: stdin_fingerprint,
            },
        })
    }
    #[cfg(not(unix))]
    {
        Err(GuardError::Runtime(
            "runtime identity is unsupported on this platform".into(),
        ))
    }
}

impl Guard {
    /// Report slot for this guard kind, matching [`profile::KIND_NAMES`].
    const fn kind_slot(&self) -> usize {
        match self {
            Self::ExecutableHash { .. } => 0,
            Self::FileHash { .. } => 1,
            Self::FileMetadata { .. } => 2,
            Self::DirectoryOpened { .. } => 3,
            Self::OutputPrestate { .. } => 4,
            Self::DirectoryEnumerated { .. } => 5,
            Self::FilesystemStats { .. } => 6,
            Self::InheritedStream { .. } => 7,
            Self::ControlledEntropy { .. } => 8,
            Self::ControlledRuntime { .. } => 9,
            Self::SymlinkTarget { .. } => 10,
            Self::SymlinkMetadata { .. } => 11,
            Self::AccessCheck { .. } => 12,
            Self::FailedOpen { .. } => 17,
            Self::DescriptorFlags { .. } => 18,
            Self::EnvironmentValue { .. } => 13,
            Self::WorkingDirectory { .. } => 14,
            Self::RuntimeIdentity { .. } => 15,
            Self::NoUnexpectedEffects => 16,
        }
    }

    /// The path this guard observes, when it names one.
    fn observed_path(&self) -> Option<&Path> {
        match self {
            Self::ExecutableHash { path, .. }
            | Self::FileHash { path, .. }
            | Self::FileMetadata { path, .. }
            | Self::DirectoryOpened { path, .. }
            | Self::OutputPrestate { path, .. }
            | Self::DirectoryEnumerated { path, .. }
            | Self::FilesystemStats { path, .. }
            | Self::InheritedStream { path, .. }
            | Self::SymlinkTarget { path, .. }
            | Self::SymlinkMetadata { path, .. }
            | Self::AccessCheck { path, .. } => Some(path),
            Self::FailedOpen { path, .. } => Some(path),
            Self::ControlledEntropy { library, .. } => Some(library),
            Self::ControlledRuntime { executable, .. } => Some(executable),
            Self::DescriptorFlags { .. }
            | Self::EnvironmentValue { .. }
            | Self::WorkingDirectory { .. }
            | Self::RuntimeIdentity { .. }
            | Self::NoUnexpectedEffects => None,
        }
    }

    pub fn validate(&self, mode: GuardMode) -> Result<(), GuardFailure> {
        let slot = self.kind_slot();
        profile::count_kind(slot);
        if let Some(path) = self.observed_path() {
            profile::observe_path(slot, path);
        }
        match self {
            Self::ExecutableHash { path, expected } => {
                validate_executable(path).map_err(|actual| GuardFailure {
                    guard: Box::new(self.clone()),
                    reason: "executable permission changed".into(),
                    expected: "executable access".into(),
                    actual,
                })?;
                let actual = hash_file(path).map_err(|error| GuardFailure {
                    guard: Box::new(self.clone()),
                    reason: "executable could not be hashed".into(),
                    expected: expected.to_string(),
                    actual: error.to_string(),
                })?;
                if &actual == expected {
                    Ok(())
                } else {
                    Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "executable content changed".into(),
                        expected: expected.to_string(),
                        actual: actual.to_string(),
                    })
                }
            }
            Self::FileHash { path, expected } => {
                let actual = hash_file(path).map_err(|error| GuardFailure {
                    guard: Box::new(self.clone()),
                    reason: "file could not be hashed".into(),
                    expected: expected.to_string(),
                    actual: error.to_string(),
                })?;
                if &actual == expected {
                    Ok(())
                } else {
                    Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "file content changed".into(),
                        expected: expected.to_string(),
                        actual: actual.to_string(),
                    })
                }
            }
            Self::FileMetadata { path, expected } => {
                let actual = match fingerprint(path) {
                    Ok(actual) => actual,
                    Err(GuardError::Io { source, .. })
                        if expected.is_absent() && source.kind() == io::ErrorKind::NotFound =>
                    {
                        return Ok(());
                    }
                    Err(error) => {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "file metadata unavailable".into(),
                            expected: format!("{expected:?}"),
                            actual: error.to_string(),
                        });
                    }
                };
                if &actual == expected {
                    Ok(())
                } else if mode == GuardMode::Strict && path.is_file() {
                    Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "metadata changed; no content hash was recorded".into(),
                        expected: format!("{expected:?}"),
                        actual: format!("{actual:?}"),
                    })
                } else {
                    Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "file metadata changed".into(),
                        expected: format!("{expected:?}"),
                        actual: format!("{actual:?}"),
                    })
                }
            }
            Self::OutputPrestate { path, expected } => {
                if *expected == tracejit_effects::OutputPrestateClass::Other {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "output pre-state was not a writable regular file".into(),
                        expected: "absent or writable regular file".into(),
                        actual: format!("{expected:?}"),
                    });
                }
                match fs::symlink_metadata(path) {
                    Ok(metadata) if writable_regular_file(&metadata) => Ok(()),
                    Ok(metadata) => Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "output path is no longer a writable regular file".into(),
                        expected: "absent or writable regular file".into(),
                        actual: format!("mode {:#o}", metadata.mode()),
                    }),
                    Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
                    Err(error) => Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "output path could not be inspected".into(),
                        expected: "absent or writable regular file".into(),
                        actual: error.to_string(),
                    }),
                }
            }
            Self::ControlledRuntime {
                observation,
                executable,
                expected,
                build_id,
                length,
                value,
                contract,
            } => {
                if contract != tracejit_effects::COMPILER_RUNTIME_CONTRACT {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "unknown controlled-execution contract".into(),
                        expected: tracejit_effects::COMPILER_RUNTIME_CONTRACT.into(),
                        actual: contract.clone(),
                    });
                }
                let Some(profile) =
                    tracejit_effects::compiler_runtime_profile(executable, build_id)
                else {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "controlled observation names an unaudited compiler profile".into(),
                        expected: format!(
                            "one of {} audited compiler binaries",
                            tracejit_effects::COMPILER_RUNTIME_PROFILES.len()
                        ),
                        actual: format!("{} ({})", executable.display(), build_id),
                    });
                };
                if !profile.allows(*observation) {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "compiler profile does not admit this observation".into(),
                        expected: profile.executable.into(),
                        actual: observation.name().into(),
                    });
                }
                if *length != observation.length() {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "controlled observation length is not the admitted one".into(),
                        expected: observation.length().to_string(),
                        actual: length.to_string(),
                    });
                }
                if *value != observation.value() {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "controlled observation value is not the contract value".into(),
                        expected: observation.value().to_string(),
                        actual: value.to_string(),
                    });
                }
                let actual = hash_file(executable).map_err(|error| GuardFailure {
                    guard: Box::new(self.clone()),
                    reason: "compiler binary could not be hashed".into(),
                    expected: expected.to_string(),
                    actual: error.to_string(),
                })?;
                if &actual != expected {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "compiler binary changed".into(),
                        expected: expected.to_string(),
                        actual: actual.to_string(),
                    });
                }
                Ok(())
            }
            Self::ControlledEntropy {
                library,
                expected,
                build_id,
                site_offset,
                destination_offset,
                module_offset,
                length,
                flags,
                value,
                contract,
            } => {
                if contract != tracejit_effects::ALLOCATOR_ENTROPY_CONTRACT {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "unknown controlled-execution contract".into(),
                        expected: tracejit_effects::ALLOCATOR_ENTROPY_CONTRACT.into(),
                        actual: contract.clone(),
                    });
                }
                // Only the runtime's eight-byte non-blocking probe is admitted. A record with a
                // different shape could have fed bytes into an application buffer.
                if *length != 8 || *flags != 1 {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "controlled entropy request shape is not the admitted one".into(),
                        expected: "8 bytes, GRND_NONBLOCK".into(),
                        actual: format!("{length} bytes, flags {flags}"),
                    });
                }
                let Some(profile) = tracejit_effects::allocator_entropy_profile(build_id) else {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "controlled entropy names an unaudited runtime build".into(),
                        expected: format!(
                            "one of {} audited builds",
                            tracejit_effects::ALLOCATOR_ENTROPY_PROFILES.len()
                        ),
                        actual: build_id.clone(),
                    });
                };
                if *site_offset != profile.site_offset
                    || *destination_offset != profile.destination_offset
                    || *module_offset != profile.site_offset
                {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "controlled entropy call site is not the audited one".into(),
                        expected: format!(
                            "site {:#x}, destination {:#x}",
                            profile.site_offset, profile.destination_offset
                        ),
                        actual: format!(
                            "site {site_offset:#x}, destination {destination_offset:#x}"
                        ),
                    });
                }
                let Ok(library_bytes) = std::fs::read(library) else {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "runtime library could not be read".into(),
                        expected: profile.build_id.into(),
                        actual: library.display().to_string(),
                    });
                };
                // Re-derive the admitted call site from the library's own instructions. A build
                // whose code no longer encodes the audited destination refuses here even if its
                // build ID still matches the profile.
                let Some(site) = tracejit_effects::audited_allocator_site(&library_bytes, profile)
                else {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "runtime library no longer contains the audited call site".into(),
                        expected: profile.build_id.into(),
                        actual: build_id.clone(),
                    });
                };
                if *destination_offset != site.buffer_offset {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "controlled entropy destination is not the audited buffer".into(),
                        expected: format!("{:#x}", site.buffer_offset),
                        actual: format!("{destination_offset:#x}"),
                    });
                }
                if *value != tracejit_effects::ALLOCATOR_ENTROPY_VALUE {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "controlled entropy value is not the contract value".into(),
                        expected: format!("{:#x}", tracejit_effects::ALLOCATOR_ENTROPY_VALUE),
                        actual: format!("{value:#x}"),
                    });
                }
                let actual = hash_file(library).map_err(|error| GuardFailure {
                    guard: Box::new(self.clone()),
                    reason: "runtime library could not be hashed".into(),
                    expected: expected.to_string(),
                    actual: error.to_string(),
                })?;
                if &actual != expected {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "runtime library changed".into(),
                        expected: expected.to_string(),
                        actual: actual.to_string(),
                    });
                }
                Ok(())
            }
            Self::DirectoryOpened {
                path,
                expected,
                flags,
                credential,
            } => {
                let current = credential_identity(0);
                if credential.is_none() || current.as_ref() != credential.as_ref() {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "directory-open credentials changed".into(),
                        expected: describe_credential(credential.as_ref()),
                        actual: describe_credential(current.as_ref()),
                    });
                }
                let actual = match fingerprint(path) {
                    Ok(actual) => actual,
                    Err(error) => {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "directory is unavailable".into(),
                            expected: format!("{expected:?}"),
                            actual: error.to_string(),
                        });
                    }
                };
                if actual.mode & libc::S_IFMT != libc::S_IFDIR {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "path is no longer a directory".into(),
                        expected: "directory".into(),
                        actual: format!("mode {:#o}", actual.mode),
                    });
                }
                // Identity and the bits that decide whether the open can succeed. Size, blocks,
                // link count and timestamps are excluded on purpose: creating or deleting an entry
                // changes all of them without changing anything an open can observe.
                if actual.device != expected.device
                    || actual.inode != expected.inode
                    || actual.mode != expected.mode
                    || actual.uid != expected.uid
                    || actual.gid != expected.gid
                {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "directory identity or permissions changed".into(),
                        expected: format!("{expected:?}"),
                        actual: format!("{actual:?}"),
                    });
                }
                // Replay the observable itself: the recorded execution opened this directory, and
                // a fresh run would have to do the same. This is what covers permission and ACL
                // changes that mode bits do not fully express.
                profile::count_directory_probe();
                let probe = {
                    let _scope = profile::Scoped::start(profile::Slot::Access);
                    probe_directory_open(path, *flags)
                };
                if let Err(error) = probe {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "directory can no longer be opened".into(),
                        expected: "open succeeds".into(),
                        actual: error,
                    });
                }
                Ok(())
            }
            Self::DirectoryEnumerated {
                path,
                requests,
                expected,
                credential,
                mount_namespace,
            } => {
                validate_credential_and_namespace(
                    self,
                    credential.as_ref(),
                    mount_namespace.as_ref(),
                )?;
                let actual = match fingerprint(path) {
                    Ok(actual) => actual,
                    Err(error) => {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "enumerated directory is unavailable".into(),
                            expected: format!("{expected:?}"),
                            actual: error.to_string(),
                        });
                    }
                };
                if actual.device != expected.device || actual.inode != expected.inode {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "enumerated directory identity changed".into(),
                        expected: format!("{expected:?}"),
                        actual: format!("{actual:?}"),
                    });
                }
                if actual.mode & libc::S_IFMT != libc::S_IFDIR {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "path is no longer a directory".into(),
                        expected: "directory".into(),
                        actual: format!("mode {:#o}", actual.mode),
                    });
                }
                let observed = replay_directory_enumeration(path, requests).map_err(|reason| {
                    GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "directory enumeration could not be replayed".into(),
                        expected: "the recorded entry stream".into(),
                        actual: reason,
                    }
                })?;
                if let Some(difference) = observed {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "directory entry stream changed".into(),
                        expected: format!(
                            "call {}: {} bytes starting {:02x?}",
                            difference.index,
                            difference.recorded.len(),
                            &difference.recorded[..difference.recorded.len().min(32)]
                        ),
                        actual: format!(
                            "{} bytes starting {:02x?}",
                            difference.current.len(),
                            &difference.current[..difference.current.len().min(32)]
                        ),
                    });
                }
                Ok(())
            }
            Self::FilesystemStats {
                path,
                source,
                expected,
                errno,
                fingerprint: expected_fingerprint,
                credential,
                mount_namespace,
            } => {
                validate_credential_and_namespace(
                    self,
                    credential.as_ref(),
                    mount_namespace.as_ref(),
                )?;
                if let Some(expected_fingerprint) = expected_fingerprint {
                    let actual = match fingerprint(path) {
                        Ok(actual) => actual,
                        Err(error) => {
                            return Err(GuardFailure {
                                guard: Box::new(self.clone()),
                                reason: "filesystem-stat path is unavailable".into(),
                                expected: format!("{expected_fingerprint:?}"),
                                actual: error.to_string(),
                            });
                        }
                    };
                    if actual.device != expected_fingerprint.device
                        || actual.inode != expected_fingerprint.inode
                    {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "filesystem-stat path resolved to a different object".into(),
                            expected: format!("{expected_fingerprint:?}"),
                            actual: format!("{actual:?}"),
                        });
                    }
                }
                let (actual, actual_errno) =
                    statfs_query(path, *source).map_err(|reason| GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "filesystem statistics could not be re-queried".into(),
                        expected: describe_statfs(*expected, *errno),
                        actual: reason,
                    })?;
                if &actual != expected || &actual_errno != errno {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "filesystem statistics changed".into(),
                        expected: describe_statfs(*expected, *errno),
                        actual: describe_statfs(actual, actual_errno),
                    });
                }
                Ok(())
            }
            Self::InheritedStream {
                path,
                expected_hash,
                fingerprint: expected_fingerprint,
                start_offset,
                end_offset: _,
            } => {
                let target = fs::read_link("/proc/self/fd/0").map_err(|error| GuardFailure {
                    guard: Box::new(self.clone()),
                    reason: "inherited stdin is unavailable".into(),
                    expected: path.display().to_string(),
                    actual: error.to_string(),
                })?;
                if &target != path {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "inherited stdin names a different file".into(),
                        expected: path.display().to_string(),
                        actual: target.display().to_string(),
                    });
                }
                let actual_fingerprint =
                    fingerprint(Path::new("/proc/self/fd/0")).map_err(|error| GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "inherited stdin metadata is unavailable".into(),
                        expected: format!("{expected_fingerprint:?}"),
                        actual: error.to_string(),
                    })?;
                if actual_fingerprint.mode & libc::S_IFMT != libc::S_IFREG {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "inherited stdin is no longer a regular file".into(),
                        expected: "regular file".into(),
                        actual: format!("mode {:#o}", actual_fingerprint.mode),
                    });
                }
                match expected_fingerprint {
                    Some(expected_fingerprint)
                        if actual_fingerprint.device == expected_fingerprint.device
                            && actual_fingerprint.inode == expected_fingerprint.inode => {}
                    Some(expected_fingerprint) => {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "inherited stdin is a different file".into(),
                            expected: format!("{expected_fingerprint:?}"),
                            actual: format!("{actual_fingerprint:?}"),
                        });
                    }
                    None => {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "inherited stdin identity was not recorded".into(),
                            expected: "a recorded identity".into(),
                            actual: "none".into(),
                        });
                    }
                }
                match expected_hash {
                    Some(expected_hash) => {
                        let actual = hash_file(path).map_err(|error| GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "inherited stdin could not be hashed".into(),
                            expected: expected_hash.to_string(),
                            actual: error.to_string(),
                        })?;
                        if &actual != expected_hash {
                            return Err(GuardFailure {
                                guard: Box::new(self.clone()),
                                reason: "inherited stdin content changed".into(),
                                expected: expected_hash.to_string(),
                                actual: actual.to_string(),
                            });
                        }
                    }
                    None => {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "inherited stdin content was not recorded".into(),
                            expected: "a recorded hash".into(),
                            actual: "none".into(),
                        });
                    }
                }
                // The shared open file description must still be at the position the recorded
                // execution started from; otherwise a fresh run would read different bytes.
                // SAFETY: lseek only inspects the descriptor's offset here.
                let offset = unsafe { libc::lseek(0, 0, libc::SEEK_CUR) };
                if offset < 0 || offset as u64 != *start_offset {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "inherited stdin offset changed".into(),
                        expected: start_offset.to_string(),
                        actual: offset.to_string(),
                    });
                }
                Ok(())
            }
            Self::SymlinkTarget { path, expected } => {
                profile::count_readlink();
                let observed = {
                    let _scope = profile::Scoped::start(profile::Slot::Readlink);
                    fs::read_link(path)
                };
                let actual = match observed {
                    Ok(target) => Some(target),
                    Err(error) if error.kind() == io::ErrorKind::InvalidInput => None,
                    Err(error) => {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "symlink state unavailable".into(),
                            expected: format!("{expected:?}"),
                            actual: error.to_string(),
                        });
                    }
                };
                if &actual == expected {
                    Ok(())
                } else {
                    Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "symlink target changed".into(),
                        expected: format!("{expected:?}"),
                        actual: format!("{actual:?}"),
                    })
                }
            }
            Self::SymlinkMetadata { path, expected } => {
                let actual = match symlink_fingerprint(path) {
                    Ok(actual) => actual,
                    Err(GuardError::Io { source, .. })
                        if expected.is_absent() && source.kind() == io::ErrorKind::NotFound =>
                    {
                        return Ok(());
                    }
                    Err(error) => {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "symlink metadata unavailable".into(),
                            expected: format!("{expected:?}"),
                            actual: error.to_string(),
                        });
                    }
                };
                if &actual == expected {
                    Ok(())
                } else {
                    Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "symlink metadata changed".into(),
                        expected: format!("{expected:?}"),
                        actual: format!("{actual:?}"),
                    })
                }
            }
            Self::EnvironmentValue { key, expected } => {
                profile::count_env();
                let actual = std::env::var_os(key);
                if &actual == expected {
                    Ok(())
                } else {
                    Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "environment value changed".into(),
                        expected: format!("{expected:?}"),
                        actual: format!("{actual:?}"),
                    })
                }
            }
            Self::WorkingDirectory { expected } => {
                let actual = std::env::current_dir().map_err(|error| GuardFailure {
                    guard: Box::new(self.clone()),
                    reason: "working directory unavailable".into(),
                    expected: expected.display().to_string(),
                    actual: error.to_string(),
                })?;
                if &actual == expected {
                    Ok(())
                } else {
                    Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "working directory changed".into(),
                        expected: expected.display().to_string(),
                        actual: actual.display().to_string(),
                    })
                }
            }
            Self::RuntimeIdentity { expected } => {
                let actual = current_runtime_identity().map_err(|error| GuardFailure {
                    guard: Box::new(self.clone()),
                    reason: "runtime identity unavailable".into(),
                    expected: format!("{expected:?}"),
                    actual: error.to_string(),
                })?;
                if &actual == expected {
                    Ok(())
                } else {
                    Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "runtime identity changed".into(),
                        expected: format!("{expected:?}"),
                        actual: format!("{actual:?}"),
                    })
                }
            }
            Self::AccessCheck {
                path,
                mode,
                flags,
                expected,
                credential,
            } => {
                let current = credential_identity(0);
                if credential.is_none() || credential.as_ref() != current.as_ref() {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "access check credentials changed".into(),
                        expected: describe_credential(credential.as_ref()),
                        actual: describe_credential(current.as_ref()),
                    });
                }
                profile::count_access();
                let actual = {
                    let _scope = profile::Scoped::start(profile::Slot::Access);
                    evaluate_access(path, *mode, *flags)
                }
                .map_err(|reason| GuardFailure {
                    guard: Box::new(self.clone()),
                    reason: "access check could not be re-evaluated".into(),
                    expected: describe_access(*expected),
                    actual: reason,
                })?;
                if &actual == expected {
                    Ok(())
                } else {
                    Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "access check result changed".into(),
                        expected: describe_access(*expected),
                        actual: describe_access(actual),
                    })
                }
            }
            Self::FailedOpen {
                path,
                parent,
                flags,
                errno,
                basis,
                parent_fingerprint,
                target_fingerprint,
                credential,
            } => {
                let current = credential_identity(0);
                if credential.is_none() || current.as_ref() != credential.as_ref() {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "denied-open credentials changed".into(),
                        expected: describe_credential(credential.as_ref()),
                        actual: describe_credential(current.as_ref()),
                    });
                }
                match effective_capabilities() {
                    Some(0) => {}
                    other => {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason:
                                "a capability that could override the recorded denial is present"
                                    .into(),
                            expected: "CapEff=0".into(),
                            actual: other.map_or_else(
                                || "CapEff unreadable".into(),
                                |value| format!("CapEff={value:#x}"),
                            ),
                        })
                    }
                }
                let (euid, egid, groups) = unix_credentials();
                let live_parent =
                    observed_symlink_fingerprint(parent).map_err(|error| GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "the denied parent directory could not be observed".into(),
                        expected: format!("{parent_fingerprint:?}"),
                        actual: error,
                    })?;
                if live_parent.denial_identity() != parent_fingerprint.denial_identity() {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "the denied parent directory is a different object or has \
                                 different permissions"
                            .into(),
                        expected: format!("{:?}", parent_fingerprint.denial_identity()),
                        actual: format!("{:?}", live_parent.denial_identity()),
                    });
                }
                if access_acl_present(parent) != Some(false) {
                    return Err(GuardFailure {
                        guard: Box::new(self.clone()),
                        reason: "the parent directory now has (or cannot be shown not to have) an \
                                 access ACL, so its mode bits no longer decide the denial"
                            .into(),
                        expected: "no access ACL".into(),
                        actual: "present or unreadable".into(),
                    });
                }
                match basis {
                    tracejit_effects::DenialBasis::ParentDirectory => {
                        match observed_symlink_fingerprint(path) {
                            Ok(_) => {
                                return Err(GuardFailure {
                                    guard: Box::new(self.clone()),
                                    reason: "the target of the denied create now exists".into(),
                                    expected: "absent".into(),
                                    actual: "present".into(),
                                })
                            }
                            Err(error) if error.starts_with("NotFound") => {}
                            Err(error) => {
                                return Err(GuardFailure {
                                    guard: Box::new(self.clone()),
                                    reason: "the target of the denied create could not be observed"
                                        .into(),
                                    expected: "absent".into(),
                                    actual: error,
                                })
                            }
                        }
                        let denied = tracejit_effects::dac_denies_create(
                            live_parent.mode,
                            live_parent.uid,
                            live_parent.gid,
                            euid,
                            egid,
                            &groups,
                        );
                        if denied {
                            Ok(())
                        } else {
                            Err(GuardFailure {
                                guard: Box::new(self.clone()),
                                reason: "the parent directory now permits the denied create".into(),
                                expected: "mode bits deny write or search".into(),
                                actual: format!("mode {:#o}", live_parent.mode & 0o7777),
                            })
                        }
                    }
                    tracejit_effects::DenialBasis::TargetObject => {
                        let Some(expected) = target_fingerprint else {
                            return Err(GuardFailure {
                                guard: Box::new(self.clone()),
                                reason: "a target-object denial has no recorded target".into(),
                                expected: "a target fingerprint".into(),
                                actual: "none".into(),
                            });
                        };
                        let live =
                            observed_symlink_fingerprint(path).map_err(|error| GuardFailure {
                                guard: Box::new(self.clone()),
                                reason: "the denied target could not be observed".into(),
                                expected: format!("{expected:?}"),
                                actual: error,
                            })?;
                        if live.denial_identity() != expected.denial_identity() {
                            return Err(GuardFailure {
                                guard: Box::new(self.clone()),
                                reason: "the denied target is a different object or has different \
                                         permissions"
                                    .into(),
                                expected: format!("{:?}", expected.denial_identity()),
                                actual: format!("{:?}", live.denial_identity()),
                            });
                        }
                        if access_acl_present(path) != Some(false) {
                            return Err(GuardFailure {
                                guard: Box::new(self.clone()),
                                reason:
                                    "the denied target now has (or cannot be shown not to have) \
                                         an access ACL"
                                        .into(),
                                expected: "no access ACL".into(),
                                actual: "present or unreadable".into(),
                            });
                        }
                        let writes = flags
                            & (libc::O_WRONLY | libc::O_RDWR | libc::O_CREAT | libc::O_TRUNC)
                            != 0;
                        let denied = if writes {
                            tracejit_effects::dac_denies_write(
                                live.mode, live.uid, live.gid, euid, egid, &groups,
                            )
                        } else {
                            tracejit_effects::dac_denies_read(
                                live.mode, live.uid, live.gid, euid, egid, &groups,
                            )
                        };
                        if denied {
                            Ok(())
                        } else {
                            Err(GuardFailure {
                                guard: Box::new(self.clone()),
                                reason: "the target now permits the denied access".into(),
                                expected: format!("mode bits deny the request (errno {errno})"),
                                actual: format!("mode {:#o}", live.mode & 0o7777),
                            })
                        }
                    }
                }
            }
            Self::DescriptorFlags {
                fd,
                command,
                value,
                origin,
                credential,
            } => match origin {
                tracejit_effects::DescriptorOrigin::TracerCapturePipe => {
                    if *fd == 0 {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "a capture descriptor record names descriptor 0".into(),
                            expected: "descriptor 1 or 2".into(),
                            actual: format!("descriptor {fd}"),
                        });
                    }
                    match tracer_capture_value(*fd, *command) {
                        Some(expected) if expected == *value => Ok(()),
                        Some(expected) => Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "the capture descriptor does not have its constructed flags"
                                .into(),
                            expected: format!("{expected}"),
                            actual: format!("{value}"),
                        }),
                        None => Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "this query on a capture descriptor is not modelled".into(),
                            expected: "a modelled query".into(),
                            actual: format!("command {command}"),
                        }),
                    }
                }
                tracejit_effects::DescriptorOrigin::InheritedStdin => {
                    if *fd != 0 {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "an inherited-stdin record names a descriptor other than 0"
                                .into(),
                            expected: "descriptor 0".into(),
                            actual: format!("descriptor {fd}"),
                        });
                    }
                    let current = credential_identity(0);
                    if credential.is_none() || current.as_ref() != credential.as_ref() {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "stdin descriptor credentials changed".into(),
                            expected: describe_credential(credential.as_ref()),
                            actual: describe_credential(current.as_ref()),
                        });
                    }
                    // SAFETY: `fcntl` with a query command reads descriptor state and retains no
                    // pointer; the query commands carry no third argument.
                    let answer = unsafe { libc::fcntl(0, *command) } as i64;
                    if answer == -1 {
                        return Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "the stdin descriptor query failed on replay".into(),
                            expected: format!("{value}"),
                            actual: io::Error::last_os_error().to_string(),
                        });
                    }
                    if answer == *value {
                        Ok(())
                    } else {
                        Err(GuardFailure {
                            guard: Box::new(self.clone()),
                            reason: "the inherited stdin descriptor flags changed".into(),
                            expected: format!("{value}"),
                            actual: format!("{answer}"),
                        })
                    }
                }
            },
            Self::NoUnexpectedEffects => Ok(()),
        }
    }
}

/// The value a `fcntl` query returns for a descriptor TraceJIT itself created.
///
/// The command's standard output and error descriptors are both ends of the capture pipe
/// `Command::stdout(Stdio::piped())` creates: a fresh pipe holds no `FD_CLOEXEC` bit in the child
/// (`dup2` clears it on the child's copy) and its write end is `O_WRONLY`. Anything else is not a
/// property of that construction and is refused instead of guessed.
fn tracer_capture_value(fd: i32, command: i32) -> Option<i64> {
    if !(1..=2).contains(&fd) {
        return None;
    }
    match command {
        libc::F_GETFD => Some(0),
        libc::F_GETFL => Some(i64::from(libc::O_WRONLY)),
        _ => None,
    }
}

#[cfg(unix)]
pub fn unix_credentials() -> (u32, u32, Vec<u32>) {
    // SAFETY: `geteuid`/`getegid`/`getgroups` read process state and retain no buffer.
    let (euid, egid) = unsafe { (libc::geteuid(), libc::getegid()) };
    let count = unsafe { libc::getgroups(0, std::ptr::null_mut()) };
    if count <= 0 {
        return (euid, egid, Vec::new());
    }
    let mut groups = vec![0 as libc::gid_t; count as usize];
    let written = unsafe { libc::getgroups(count, groups.as_mut_ptr()) };
    if written < 0 {
        return (euid, egid, Vec::new());
    }
    groups.truncate(written as usize);
    (euid, egid, groups.into_iter().collect())
}

#[cfg(not(unix))]
pub fn unix_credentials() -> (u32, u32, Vec<u32>) {
    (0, 0, Vec::new())
}

/// The effective capability set of this process, or `None` when it cannot be read.
#[cfg(target_os = "linux")]
pub fn effective_capabilities() -> Option<u64> {
    let status = std::fs::read_to_string("/proc/self/status").ok()?;
    let line = status.lines().find(|line| line.starts_with("CapEff:"))?;
    u64::from_str_radix(line.trim_start_matches("CapEff:").trim(), 16).ok()
}

#[cfg(not(target_os = "linux"))]
pub fn effective_capabilities() -> Option<u64> {
    None
}

/// Whether `path` carries a POSIX access ACL.
///
/// `Some(false)` is the only answer that lets the mode bits decide a permission question. A
/// present ACL widens or narrows them, and an unreadable one means the question cannot be
/// answered, so both refuse.
#[cfg(target_os = "linux")]
pub fn access_acl_present(path: &Path) -> Option<bool> {
    use std::os::unix::ffi::OsStrExt;
    const ATTRIBUTE: &str = "system.posix_acl_access";
    let path = std::ffi::CString::new(path.as_os_str().as_bytes()).ok()?;
    let name = std::ffi::CString::new(ATTRIBUTE).ok()?;
    // SAFETY: both arguments are valid NUL-terminated strings; a zero-sized query with a null
    // buffer asks the kernel for the attribute's length only and writes nothing.
    let answer = unsafe { libc::lgetxattr(path.as_ptr(), name.as_ptr(), std::ptr::null_mut(), 0) };
    if answer >= 0 {
        return Some(true);
    }
    match io::Error::last_os_error().raw_os_error() {
        // ENODATA: no such attribute. ENOTSUP: the filesystem has no extended attributes at all,
        // so it cannot carry an ACL. Both mean the mode bits are the whole answer.
        Some(libc::ENODATA) | Some(libc::ENOTSUP) => Some(false),
        _ => None,
    }
}

#[cfg(not(target_os = "linux"))]
pub fn access_acl_present(_path: &Path) -> Option<bool> {
    None
}

#[cfg(unix)]
fn observed_symlink_fingerprint(path: &Path) -> Result<FileFingerprint, String> {
    symlink_fingerprint(path).map_err(|error| match error {
        GuardError::Io { source, .. } => format!("{:?}: {source}", source.kind()),
        other => other.to_string(),
    })
}

#[cfg(not(unix))]
fn observed_symlink_fingerprint(path: &Path) -> Result<FileFingerprint, String> {
    path.metadata()
        .map(|metadata| FileFingerprint {
            device: 0,
            inode: 0,
            size: metadata.len(),
            blocks: 0,
            block_size: 0,
            accessed_ns: 0,
            modified_ns: 0,
            changed_ns: 0,
            mode: 0,
            link_count: 0,
            uid: 0,
            gid: 0,
            device_id: 0,
        })
        .map_err(|error| format!("{:?}: {error}", error.kind()))
}

fn validate_credential_and_namespace(
    guard: &Guard,
    credential: Option<&Hash>,
    namespace: Option<&NamespaceIdentity>,
) -> Result<(), GuardFailure> {
    let current = credential_identity(0);
    if credential.is_none() || current.as_ref() != credential {
        return Err(GuardFailure {
            guard: Box::new(guard.clone()),
            reason: "replay credentials changed".into(),
            expected: describe_credential(credential),
            actual: describe_credential(current.as_ref()),
        });
    }
    let current_namespace = namespace_identity(0);
    if namespace.is_none() || current_namespace.as_ref() != namespace {
        return Err(GuardFailure {
            guard: Box::new(guard.clone()),
            reason: "mount namespace changed".into(),
            expected: format!("{namespace:?}"),
            actual: format!("{current_namespace:?}"),
        });
    }
    Ok(())
}

fn describe_statfs(stats: Option<FilesystemStats>, errno: Option<i32>) -> String {
    match (stats, errno) {
        (Some(stats), _) => format!(
            "type={} bsize={} blocks={} bfree={} bavail={} files={} ffree={} namelen={} frsize={} flags={:#x}",
            stats.f_type,
            stats.f_bsize,
            stats.f_blocks,
            stats.f_bfree,
            stats.f_bavail,
            stats.f_files,
            stats.f_ffree,
            stats.f_namelen,
            stats.f_frsize,
            stats.f_flags
        ),
        (None, Some(errno)) => format!("failed with errno {errno}"),
        (None, None) => "unrecorded".into(),
    }
}

/// Identity of the mount namespace a process is in, from `/proc/<pid>/ns/mnt`.
///
/// The same path can name different mounts in different namespaces, so a replay of a pathname
/// query is only meaningful inside the namespace the recording ran in. `pid == 0` is the
/// calling process.
pub fn namespace_identity(pid: u32) -> Option<NamespaceIdentity> {
    use std::os::unix::fs::MetadataExt;
    let directory = if pid == 0 {
        "self".to_owned()
    } else {
        pid.to_string()
    };
    let metadata = fs::metadata(format!("/proc/{directory}/ns/mnt")).ok()?;
    Some(NamespaceIdentity {
        device: metadata.dev(),
        inode: metadata.ino(),
    })
}

/// Repeats the recorded `statfs`/`fstatfs` query and returns what the kernel reports now.
///
/// Every field is compared by the caller. Capacity fields such as `f_bfree` and `f_ffree` move
/// with unrelated filesystem use, and that is exactly why they are kept: a program can read
/// them, so a value that moved is an observation that changed.
fn statfs_query(
    path: &Path,
    source: FilesystemStatsSource,
) -> Result<(Option<FilesystemStats>, Option<i32>), String> {
    use std::os::unix::ffi::OsStrExt;

    let path_bytes = std::ffi::CString::new(path.as_os_str().as_bytes())
        .map_err(|_| "path contains a NUL byte".to_owned())?;
    let mut buffer = [0_i64; 15];
    // SAFETY: `buffer` is 120 bytes, the size of `struct statfs` on x86_64, and the kernel only
    // writes to it. The path string is NUL-terminated and outlives the call.
    let answer = unsafe {
        match source {
            FilesystemStatsSource::Path => {
                libc::syscall(libc::SYS_statfs, path_bytes.as_ptr(), buffer.as_mut_ptr())
            }
            FilesystemStatsSource::Descriptor => {
                let fd = libc::open(path_bytes.as_ptr(), libc::O_PATH | libc::O_CLOEXEC);
                if fd < 0 {
                    return Ok((
                        None,
                        Some(
                            io::Error::last_os_error()
                                .raw_os_error()
                                .unwrap_or(libc::EACCES),
                        ),
                    ));
                }
                let answer = libc::syscall(libc::SYS_fstatfs, fd, buffer.as_mut_ptr());
                let error = io::Error::last_os_error().raw_os_error();
                libc::close(fd);
                if answer != 0 {
                    return Ok((None, Some(error.unwrap_or(libc::EIO))));
                }
                return Ok((Some(statfs_from_words(&buffer)), None));
            }
        }
    };
    if answer != 0 {
        return Ok((
            None,
            Some(
                io::Error::last_os_error()
                    .raw_os_error()
                    .unwrap_or(libc::EIO),
            ),
        ));
    }
    Ok((Some(statfs_from_words(&buffer)), None))
}

/// `struct statfs` on x86_64: seven 8-byte fields, a two-`int` fsid, three more 8-byte fields,
/// then five 8-byte words that cover `f_flags` and `f_spare[4]`.
fn statfs_from_words(words: &[i64; 15]) -> FilesystemStats {
    FilesystemStats {
        f_type: words[0],
        f_bsize: words[1],
        f_blocks: words[2] as u64,
        f_bfree: words[3] as u64,
        f_bavail: words[4] as u64,
        f_files: words[5] as u64,
        f_ffree: words[6] as u64,
        f_fsid: [words[7] as u32 as i32, (words[7] >> 32) as u32 as i32],
        f_namelen: words[8],
        f_frsize: words[9],
        f_flags: words[10],
        f_spare: [words[11], words[12], words[13], words[14]],
    }
}

/// Repeats the recorded open with the same access mode.
///
/// A recorded `O_PATH` open needs search permission only, so replaying it as `O_RDONLY` would
/// deoptimize a record that a fresh run would still satisfy. Adding `O_DIRECTORY` is safe
/// because the caller has already required the path to still be a directory.
fn probe_directory_open(path: &Path, flags: i32) -> Result<(), String> {
    use std::os::unix::ffi::OsStrExt;

    let path_bytes = std::ffi::CString::new(path.as_os_str().as_bytes())
        .map_err(|_| "path contains a NUL byte".to_owned())?;
    let access = if flags & libc::O_PATH != 0 {
        libc::O_PATH
    } else {
        libc::O_RDONLY
    };
    // SAFETY: path_bytes is a valid NUL-terminated string.
    let fd = unsafe {
        libc::open(
            path_bytes.as_ptr(),
            access | libc::O_DIRECTORY | libc::O_CLOEXEC,
        )
    };
    if fd < 0 {
        return Err(io::Error::last_os_error().to_string());
    }
    // SAFETY: fd was opened above and is not used afterwards.
    unsafe { libc::close(fd) };
    Ok(())
}

/// The first recorded entry buffer that a replay did not reproduce.
struct EnumerationDifference {
    index: usize,
    recorded: Vec<u8>,
    current: Vec<u8>,
}

/// Replays every recorded `getdents64` call and requires byte-identical results.
///
/// The directory is opened fresh and read from position zero, which is the only starting point
/// the tracer admits. A difference in entry order, `d_off`, `d_type`, `d_ino`, name bytes or the
/// call boundaries is an observed difference, so it deoptimizes instead of being normalised
/// away.
fn replay_directory_enumeration(
    path: &Path,
    requests: &[DirectoryEnumerationRequest],
) -> Result<Option<EnumerationDifference>, String> {
    use std::os::unix::ffi::OsStrExt;

    let path_bytes = std::ffi::CString::new(path.as_os_str().as_bytes())
        .map_err(|_| "path contains a NUL byte".to_owned())?;
    // SAFETY: path_bytes is a valid NUL-terminated string.
    let fd = unsafe {
        libc::open(
            path_bytes.as_ptr(),
            libc::O_RDONLY | libc::O_DIRECTORY | libc::O_CLOEXEC,
        )
    };
    if fd < 0 {
        return Err(io::Error::last_os_error().to_string());
    }
    for (index, request) in requests.iter().enumerate() {
        let mut buffer = vec![0_u8; request.requested.max(1) as usize];
        // SAFETY: the buffer is valid for `requested` bytes and fd is an open directory.
        let read = unsafe {
            libc::syscall(
                libc::SYS_getdents64,
                fd,
                buffer.as_mut_ptr(),
                request.requested,
            )
        };
        if read < 0 {
            let error = io::Error::last_os_error().to_string();
            // SAFETY: fd was opened above and is not used afterwards.
            unsafe { libc::close(fd) };
            return Err(error);
        }
        buffer.truncate(read as usize);
        if buffer != request.returned {
            // SAFETY: fd was opened above and is not used afterwards.
            unsafe { libc::close(fd) };
            return Ok(Some(EnumerationDifference {
                index,
                recorded: request.returned.clone(),
                current: buffer,
            }));
        }
    }
    // SAFETY: fd was opened above and is not used afterwards.
    unsafe { libc::close(fd) };
    Ok(None)
}

/// Checks that a recorded inherited-stream seek is reproducible without keeping the offset
/// changed. This runs before cached files are restored: if the seek cannot be reproduced, the
/// caller must not mutate the workspace and then discover that it has to retrace.
///
/// The probe moves the shared description to the recorded end and puts it back to the recorded
/// start. The guard has already established that the current offset is that start and that the
/// content matches, so a failed probe is a genuine inability to reproduce the observation.
pub fn verify_inherited_stream_offsets(guards: &[Guard]) -> Result<(), String> {
    for guard in guards {
        if let Guard::InheritedStream {
            end_offset,
            start_offset,
            ..
        } = guard
        {
            if *end_offset > i64::MAX as u64 || *start_offset > i64::MAX as u64 {
                return Err("recorded inherited-stream offset exceeds i64".into());
            }
            // SAFETY: lseek only changes the descriptor's offset.
            let current = unsafe { libc::lseek(0, 0, libc::SEEK_CUR) };
            if current < 0 || current as u64 != *start_offset {
                return Err(format!(
                    "inherited stdin is not at the recorded start offset {start_offset}: {}",
                    io::Error::last_os_error()
                ));
            }
            // SAFETY: lseek only changes the descriptor's offset.
            let end = unsafe { libc::lseek(0, *end_offset as i64, libc::SEEK_SET) };
            if end < 0 || end as u64 != *end_offset {
                let error = io::Error::last_os_error();
                // SAFETY: best-effort restoration of the observation this probe changed.
                unsafe { libc::lseek(0, *start_offset as i64, libc::SEEK_SET) };
                return Err(format!(
                    "could not probe inherited stdin offset {end_offset}: {error}"
                ));
            }
            // SAFETY: restore the shared description to the state the guard validated.
            let restored = unsafe { libc::lseek(0, *start_offset as i64, libc::SEEK_SET) };
            if restored < 0 || restored as u64 != *start_offset {
                return Err(format!(
                    "could not restore inherited stdin to {start_offset}: {}",
                    io::Error::last_os_error()
                ));
            }
        }
    }
    Ok(())
}

/// Applies the side effects a reuse must reproduce on an inherited stream.
///
/// Only called after every guard has passed and cached output has been verified. A cached
/// execution that consumed bytes advanced the shared open file description; a reuse that did not
/// would leave the caller's descriptor in a different position than a direct run.
pub fn apply_inherited_stream_offsets(guards: &[Guard]) -> Result<(), String> {
    for guard in guards {
        if let Guard::InheritedStream {
            end_offset,
            start_offset,
            ..
        } = guard
        {
            // SAFETY: lseek only changes the descriptor's offset.
            let result = unsafe { libc::lseek(0, *end_offset as i64, libc::SEEK_SET) };
            if result < 0 || result as u64 != *end_offset {
                return Err(format!(
                    "could not advance inherited stdin from {start_offset} to {end_offset}: {}",
                    io::Error::last_os_error()
                ));
            }
        }
    }
    Ok(())
}

#[cfg(unix)]
fn validate_executable(path: &Path) -> Result<(), String> {
    use std::os::unix::ffi::OsStrExt;

    let path = std::ffi::CString::new(path.as_os_str().as_bytes())
        .map_err(|_| "path contains a NUL byte".to_owned())?;
    // SAFETY: path is a valid NUL-terminated string and access does not retain it.
    if unsafe { libc::access(path.as_ptr(), libc::X_OK) } == 0 {
        Ok(())
    } else {
        Err(io::Error::last_os_error().to_string())
    }
}

#[cfg(not(unix))]
fn validate_executable(path: &Path) -> Result<(), String> {
    path.is_file()
        .then_some(())
        .ok_or_else(|| "executable is not a file".into())
}

#[cfg(unix)]
fn evaluate_access(path: &Path, mode: i32, flags: i32) -> Result<Option<i32>, String> {
    use std::os::unix::ffi::OsStrExt;

    let path_bytes = std::ffi::CString::new(path.as_os_str().as_bytes())
        .map_err(|_| "path contains a NUL byte".to_owned())?;
    #[cfg(target_os = "linux")]
    {
        // SAFETY: path_bytes is a valid NUL-terminated string; faccessat2 does not retain it.
        let answer = unsafe {
            libc::syscall(
                libc::SYS_faccessat2,
                libc::AT_FDCWD,
                path_bytes.as_ptr(),
                mode,
                flags,
            )
        };
        if answer != -1 {
            return Ok(None);
        }
        let error = io::Error::last_os_error();
        if error.raw_os_error() == Some(libc::ENOSYS) && flags == 0 {
            // Kernels before 5.8 lack faccessat2. Plain access(2) has exactly the real-credential
            // semantics the tracer recorded for flags == 0, so the fallback is equivalent.
            // SAFETY: path_bytes is a valid NUL-terminated string.
            if unsafe { libc::access(path_bytes.as_ptr(), mode) } != -1 {
                return Ok(None);
            }
            return Ok(Some(
                io::Error::last_os_error()
                    .raw_os_error()
                    .unwrap_or(libc::EACCES),
            ));
        }
        Ok(Some(error.raw_os_error().unwrap_or(libc::EACCES)))
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = (mode, flags);
        Err("access checks are only replayed on Linux".into())
    }
}

/// Digest of a process's security-relevant identity: real, effective and saved ids, the
/// supplementary group set, and the capability sets that override discretionary access checks.
///
/// `pid == 0` means the calling process. `None` means the identity could not be read, which the
/// guard treats as a refusal.
pub fn credential_identity(pid: u32) -> Option<Hash> {
    let directory = if pid == 0 {
        "self".to_owned()
    } else {
        pid.to_string()
    };
    let status = std::fs::read_to_string(format!("/proc/{directory}/status")).ok()?;
    let mut hasher = blake3::Hasher::new();
    let mut found = 0_usize;
    for key in [
        "Uid:", "Gid:", "Groups:", "CapInh:", "CapPrm:", "CapEff:", "CapAmb:",
    ] {
        let line = status.lines().find(|line| line.starts_with(key))?;
        hasher.update(line.trim_end().as_bytes());
        hasher.update(b"\n");
        found += 1;
    }
    (found == 7).then(|| Hash::from(hasher.finalize()))
}

fn describe_credential(credential: Option<&Hash>) -> String {
    match credential {
        Some(value) => {
            let rendered = value.to_string();
            format!("identity {}", rendered.chars().take(16).collect::<String>())
        }
        None => "identity unavailable".to_owned(),
    }
}

fn describe_access(result: Option<i32>) -> String {
    match result {
        None => "permitted".into(),
        Some(errno) => format!("denied with errno {errno}"),
    }
}

/// Validate every guard in record order, reporting the first failure.
///
/// The result is identical to [`validate_all_inner`]; this wrapper only adds the opt-in cost
/// profile, which must not change control flow, guard order, or the reported failure.
pub fn validate_all(guards: &[Guard], mode: GuardMode) -> GuardReport {
    let scope = profile::PassScope::start();
    let report = validate_all_inner(guards, mode);
    if let Some(scope) = scope {
        let failure = report
            .failure
            .as_ref()
            .map(|failure| (report.checked as u64, failure.guard.kind_slot()));
        scope.finish(guards.len() as u64, report.passed as u64, failure);
    }
    report
}

fn validate_all_inner(guards: &[Guard], mode: GuardMode) -> GuardReport {
    let mut index = 0;
    let mut passed = 0;
    while index < guards.len() {
        if let Guard::FileMetadata { path, expected } = &guards[index] {
            if let Some(hash_guard) = guards.get(index + 1) {
                if content_hash_path(hash_guard) == Some(path.as_path()) {
                    // Absent paths cannot be opened for a shared fd sample; keep the per-guard path.
                    #[cfg(unix)]
                    if !expected.is_absent() {
                        match validate_metadata_hash_pair(path, expected, hash_guard, mode) {
                            Ok(PairResult::Both | PairResult::MetadataOnly) => {
                                // Fast mode counts the skipped hash as passed, matching the
                                // previous pair policy; Strict hashed from the same fd.
                                passed += 2;
                                index += 2;
                                continue;
                            }
                            Err(PairError::Metadata(failure)) => {
                                if metadata_change_allows_hash_fallback(path, expected) {
                                    match hash_guard.validate(mode) {
                                        Ok(()) => {
                                            passed += 2;
                                            index += 2;
                                            continue;
                                        }
                                        Err(hash_failure) => {
                                            return GuardReport {
                                                checked: index + 2,
                                                passed,
                                                failure: Some(hash_failure),
                                            };
                                        }
                                    }
                                }
                                return GuardReport {
                                    checked: index + 1,
                                    passed,
                                    failure: Some(failure),
                                };
                            }
                            Err(PairError::Hash(failure)) => {
                                return GuardReport {
                                    checked: index + 2,
                                    passed,
                                    failure: Some(failure),
                                };
                            }
                        }
                    }
                    // Reached for absent metadata expectations, and on non-Unix hosts.
                    match guards[index].validate(mode) {
                        Ok(()) if mode == GuardMode::Fast => {
                            passed += 2;
                            index += 2;
                            continue;
                        }
                        Ok(()) => {
                            passed += 1;
                            index += 1;
                            continue;
                        }
                        Err(_metadata_failure)
                            if metadata_change_allows_hash_fallback(path, expected) =>
                        {
                            match hash_guard.validate(mode) {
                                Ok(()) => {
                                    passed += 2;
                                    index += 2;
                                    continue;
                                }
                                Err(hash_failure) => {
                                    return GuardReport {
                                        checked: index + 2,
                                        passed,
                                        failure: Some(hash_failure),
                                    };
                                }
                            }
                        }
                        Err(failure) => {
                            return GuardReport {
                                checked: index + 1,
                                passed,
                                failure: Some(failure),
                            };
                        }
                    }
                }
            }
        }
        match guards[index].validate(mode) {
            Ok(()) => passed += 1,
            Err(failure) => {
                return GuardReport {
                    checked: index + 1,
                    passed,
                    failure: Some(failure),
                };
            }
        }
        index += 1;
    }
    GuardReport {
        checked: guards.len(),
        passed,
        failure: None,
    }
}

#[cfg(unix)]
enum PairResult {
    /// Metadata and content hash both passed from one open file description.
    Both,
    /// Fast mode: metadata matched, so the content hash guard is skipped.
    MetadataOnly,
}

#[cfg(unix)]
enum PairError {
    Metadata(GuardFailure),
    Hash(GuardFailure),
}

/// Validate a `FileMetadata` + content-hash pair from one open file description.
///
/// Opening once closes the micro-TOCTOU between a path `stat` and a later path open, and avoids a
/// second open+close on the warm hit path. Content is still fully hashed in `Strict` mode; `Fast`
/// may skip the hash after a metadata match, matching the previous policy.
#[cfg(unix)]
fn validate_metadata_hash_pair(
    path: &Path,
    expected_meta: &FileFingerprint,
    hash_guard: &Guard,
    mode: GuardMode,
) -> Result<PairResult, PairError> {
    // Both halves of the pair are one admission decision; count the metadata half here because
    // this path never calls `Guard::validate` for it.
    profile::count_kind(2);
    profile::observe_path(2, path);
    profile::count_open();
    let file = {
        let _scope = profile::Scoped::start(profile::Slot::Open);
        File::open(path)
    }
    .map_err(|source| {
        PairError::Metadata(GuardFailure {
            guard: Box::new(Guard::FileMetadata {
                path: path.to_path_buf(),
                expected: expected_meta.clone(),
            }),
            reason: "file metadata unavailable".into(),
            expected: format!("{expected_meta:?}"),
            actual: source.to_string(),
        })
    })?;
    profile::count_stat();
    let metadata = {
        let _scope = profile::Scoped::start(profile::Slot::Stat);
        file.metadata()
    }
    .map_err(|source| {
        PairError::Metadata(GuardFailure {
            guard: Box::new(Guard::FileMetadata {
                path: path.to_path_buf(),
                expected: expected_meta.clone(),
            }),
            reason: "file metadata unavailable".into(),
            expected: format!("{expected_meta:?}"),
            actual: source.to_string(),
        })
    })?;
    let actual_meta = fingerprint_from_metadata(metadata).map_err(|error| {
        PairError::Metadata(GuardFailure {
            guard: Box::new(Guard::FileMetadata {
                path: path.to_path_buf(),
                expected: expected_meta.clone(),
            }),
            reason: "file metadata unavailable".into(),
            expected: format!("{expected_meta:?}"),
            actual: error.to_string(),
        })
    })?;
    if &actual_meta != expected_meta {
        return Err(PairError::Metadata(GuardFailure {
            guard: Box::new(Guard::FileMetadata {
                path: path.to_path_buf(),
                expected: expected_meta.clone(),
            }),
            reason: if mode == GuardMode::Strict && path.is_file() {
                "metadata changed; no content hash was recorded".into()
            } else {
                "file metadata changed".into()
            },
            expected: format!("{expected_meta:?}"),
            actual: format!("{actual_meta:?}"),
        }));
    }
    if mode == GuardMode::Fast {
        return Ok(PairResult::MetadataOnly);
    }
    let (expected_hash, require_executable) = match hash_guard {
        Guard::FileHash { expected, .. } => (*expected, false),
        Guard::ExecutableHash { expected, .. } => (*expected, true),
        _ => {
            return Err(PairError::Hash(GuardFailure {
                guard: Box::new(hash_guard.clone()),
                reason: "paired content guard is not a file or executable hash".into(),
                expected: "FileHash or ExecutableHash".into(),
                actual: format!("{hash_guard:?}"),
            }));
        }
    };
    if require_executable {
        validate_executable(path).map_err(|actual| {
            PairError::Hash(GuardFailure {
                guard: Box::new(hash_guard.clone()),
                reason: "executable permission changed".into(),
                expected: "executable access".into(),
                actual,
            })
        })?;
    }
    let actual_hash = hash_reader(file).map_err(|source| {
        PairError::Hash(GuardFailure {
            guard: Box::new(hash_guard.clone()),
            reason: if require_executable {
                "executable could not be hashed".into()
            } else {
                "file could not be hashed".into()
            },
            expected: expected_hash.to_string(),
            actual: source.to_string(),
        })
    })?;
    if actual_hash != expected_hash {
        return Err(PairError::Hash(GuardFailure {
            guard: Box::new(hash_guard.clone()),
            reason: if require_executable {
                "executable content changed".into()
            } else {
                "file content changed".into()
            },
            expected: expected_hash.to_string(),
            actual: actual_hash.to_string(),
        }));
    }
    Ok(PairResult::Both)
}

#[cfg(test)]
mod phase_x_tests;

#[cfg(test)]
mod phase_z_tests;

fn metadata_change_allows_hash_fallback(path: &Path, expected: &FileFingerprint) -> bool {
    if expected.is_absent() {
        return false;
    }
    fingerprint(path).is_ok_and(|actual| {
        actual.mode == expected.mode && actual.uid == expected.uid && actual.gid == expected.gid
    })
}

fn content_hash_path(guard: &Guard) -> Option<&Path> {
    match guard {
        Guard::ExecutableHash { path, .. } | Guard::FileHash { path, .. } => Some(path),
        _ => None,
    }
}

pub fn compile_guards(executable: PathBuf, identity: &ExecutionIdentity) -> Vec<Guard> {
    let executable_metadata = fingerprint(&executable).ok();
    let mut guards = Vec::new();
    if let Some(expected) = executable_metadata {
        guards.push(Guard::FileMetadata {
            path: executable.clone(),
            expected,
        });
    }
    guards.extend([
        Guard::ExecutableHash {
            path: executable,
            expected: identity.executable_hash,
        },
        Guard::WorkingDirectory {
            expected: identity.cwd.clone(),
        },
        Guard::RuntimeIdentity {
            expected: identity.runtime_identity.clone(),
        },
    ]);
    guards.extend(
        identity
            .environment
            .iter()
            .map(|(key, value)| Guard::EnvironmentValue {
                key: key.clone(),
                expected: Some(value.clone()),
            }),
    );
    for dependency in &identity.input_dependencies {
        match dependency {
            InputDependency::Executable {
                path,
                expected_hash,
                fingerprint,
            } => {
                if let Some(expected) = fingerprint {
                    guards.push(Guard::FileMetadata {
                        path: path.clone(),
                        expected: expected.clone(),
                    });
                }
                guards.push(Guard::ExecutableHash {
                    path: path.clone(),
                    expected: *expected_hash,
                });
            }
            InputDependency::File {
                path,
                expected_hash,
                fingerprint,
            } => {
                if let Some(expected) = fingerprint {
                    guards.push(Guard::FileMetadata {
                        path: path.clone(),
                        expected: expected.clone(),
                    });
                }
                guards.push(Guard::FileHash {
                    path: path.clone(),
                    expected: *expected_hash,
                });
            }
            InputDependency::Metadata { path, fingerprint } => guards.push(Guard::FileMetadata {
                path: path.clone(),
                expected: fingerprint.clone(),
            }),
            InputDependency::DirectoryOpened {
                path,
                fingerprint,
                flags,
                credential,
            } => guards.push(Guard::DirectoryOpened {
                path: path.clone(),
                expected: fingerprint.clone(),
                flags: *flags,
                credential: *credential,
            }),
            InputDependency::DirectoryEnumerated {
                path,
                requests,
                fingerprint,
                credential,
                mount_namespace,
            } => guards.push(Guard::DirectoryEnumerated {
                path: path.clone(),
                requests: requests.clone(),
                expected: fingerprint.clone().unwrap_or_else(FileFingerprint::absent),
                credential: *credential,
                mount_namespace: *mount_namespace,
            }),
            InputDependency::FilesystemStats {
                path,
                source,
                stats,
                errno,
                fingerprint,
                credential,
                mount_namespace,
            } => guards.push(Guard::FilesystemStats {
                path: path.clone(),
                source: *source,
                expected: *stats,
                errno: *errno,
                fingerprint: fingerprint.clone(),
                credential: *credential,
                mount_namespace: *mount_namespace,
            }),
            InputDependency::InheritedStream {
                path,
                expected_hash,
                fingerprint,
                start_offset,
                end_offset,
                bytes_read: _,
            } => guards.push(Guard::InheritedStream {
                path: path.clone(),
                expected_hash: *expected_hash,
                fingerprint: fingerprint.clone(),
                start_offset: *start_offset,
                end_offset: *end_offset,
            }),
            InputDependency::ControlledRuntime {
                observation,
                executable,
                executable_hash,
                build_id,
                length,
                value,
                contract,
            } => guards.push(Guard::ControlledRuntime {
                observation: *observation,
                executable: executable.clone(),
                expected: *executable_hash,
                build_id: build_id.clone(),
                length: *length,
                value: *value,
                contract: contract.clone(),
            }),
            InputDependency::FailedOpen {
                path,
                parent,
                flags,
                errno,
                basis,
                parent_fingerprint,
                target_fingerprint,
                credential,
            } => guards.push(Guard::FailedOpen {
                path: path.clone(),
                parent: parent.clone(),
                flags: *flags,
                errno: *errno,
                basis: *basis,
                parent_fingerprint: parent_fingerprint.clone(),
                target_fingerprint: target_fingerprint.clone(),
                credential: *credential,
            }),
            InputDependency::DescriptorFlags {
                fd,
                command,
                value,
                origin,
                credential,
            } => guards.push(Guard::DescriptorFlags {
                fd: *fd,
                command: *command,
                value: *value,
                origin: *origin,
                credential: *credential,
            }),
            InputDependency::ControlledEntropy {
                library,
                library_hash,
                build_id,
                site_offset,
                destination_offset,
                module_offset,
                length,
                flags,
                value,
                contract,
            } => guards.push(Guard::ControlledEntropy {
                library: library.clone(),
                expected: *library_hash,
                build_id: build_id.clone(),
                site_offset: *site_offset,
                destination_offset: *destination_offset,
                module_offset: *module_offset,
                length: *length,
                flags: *flags,
                value: *value,
                contract: contract.clone(),
            }),
            InputDependency::OutputPrestate { path, class } => guards.push(Guard::OutputPrestate {
                path: path.clone(),
                expected: *class,
            }),
            InputDependency::SymlinkMetadata { path, fingerprint } => {
                guards.push(Guard::SymlinkMetadata {
                    path: path.clone(),
                    expected: fingerprint.clone(),
                });
            }
            InputDependency::Symlink { path, target } => guards.push(Guard::SymlinkTarget {
                path: path.clone(),
                expected: target.clone(),
            }),
            InputDependency::Access {
                path,
                mode,
                flags,
                errno,
                credential,
            } => guards.push(Guard::AccessCheck {
                path: path.clone(),
                mode: *mode,
                flags: *flags,
                expected: *errno,
                credential: *credential,
            }),
        }
    }
    guards.push(Guard::NoUnexpectedEffects);
    guards
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;
    use std::io::Write;

    #[cfg(unix)]
    #[test]
    fn an_access_check_without_a_recorded_identity_is_refused() {
        // A record written before identities were captured cannot be replayed soundly, so it must
        // deoptimize rather than be trusted.
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("probe");
        fs::write(&path, b"present").unwrap();
        let guard = Guard::AccessCheck {
            path,
            mode: libc::F_OK,
            flags: 0,
            expected: None,
            credential: None,
        };
        let failure = guard.validate(GuardMode::Strict).unwrap_err();
        assert!(failure.reason.contains("credentials"), "{failure:?}");
    }

    #[cfg(unix)]
    #[test]
    fn an_access_check_replays_only_for_the_recorded_identity() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("probe");
        fs::write(&path, b"present").unwrap();
        let guard = Guard::AccessCheck {
            path: path.clone(),
            mode: libc::F_OK,
            flags: 0,
            expected: None,
            credential: credential_identity(0),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok());
        fs::remove_file(&path).unwrap();
        let failure = guard.validate(GuardMode::Strict).unwrap_err();
        assert!(
            failure.reason.contains("access check result changed"),
            "{failure:?}"
        );
    }

    #[test]
    fn canonical_hash_is_stable_for_sorted_maps() {
        let left = std::collections::BTreeMap::from([("a", 1), ("b", 2)]);
        let right = std::collections::BTreeMap::from([("b", 2), ("a", 1)]);
        assert_eq!(
            canonical_hash(&left).unwrap(),
            canonical_hash(&right).unwrap()
        );
    }

    proptest::proptest! {
        #[test]
        fn canonical_hash_is_deterministic(values in prop::collection::vec(any::<u32>(), 0..32)) {
            let left = canonical_hash(&values).unwrap();
            let right = canonical_hash(&values).unwrap();
            prop_assert_eq!(left, right);
        }

        #[test]
        fn no_unexpected_effects_guard_always_passes(_seed in any::<u8>()) {
            let guard = Guard::NoUnexpectedEffects;
            prop_assert!(guard.validate(GuardMode::Strict).is_ok());
            prop_assert!(guard.validate(GuardMode::Fast).is_ok());
        }
    }

    #[test]
    fn file_hash_guard_detects_change() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("input");
        let mut file = File::create(&path).unwrap();
        file.write_all(b"before").unwrap();
        let guard = Guard::FileHash {
            path: path.clone(),
            expected: hash_file(&path).unwrap(),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok());
        fs::write(&path, b"after").unwrap();
        assert!(guard.validate(GuardMode::Strict).is_err());
    }

    #[test]
    fn guard_report_stops_at_first_failure() {
        let guards = vec![
            Guard::NoUnexpectedEffects,
            Guard::WorkingDirectory {
                expected: PathBuf::from("/not/the/current/directory"),
            },
            Guard::NoUnexpectedEffects,
        ];
        let report = validate_all(&guards, GuardMode::Strict);
        assert_eq!(report.checked, 2);
        assert_eq!(report.passed, 1);
        assert!(report.failure.is_some());
    }

    #[test]
    fn absence_metadata_guard_detects_creation() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("optional-input");
        let guard = Guard::FileMetadata {
            path: path.clone(),
            expected: FileFingerprint::absent(),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok());
        fs::write(&path, b"now present").unwrap();
        assert!(guard.validate(GuardMode::Strict).is_err());
    }

    #[cfg(unix)]
    #[test]
    fn symlink_metadata_guard_detects_target_replacement() {
        let directory = tempfile::tempdir().unwrap();
        let first = directory.path().join("first");
        let second = directory.path().join("second");
        let link = directory.path().join("link");
        fs::write(&first, b"same").unwrap();
        fs::write(&second, b"same").unwrap();
        std::os::unix::fs::symlink(&first, &link).unwrap();
        let guard = Guard::SymlinkMetadata {
            path: link.clone(),
            expected: symlink_fingerprint(&link).unwrap(),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok());
        fs::remove_file(&link).unwrap();
        std::os::unix::fs::symlink(&second, &link).unwrap();
        assert!(guard.validate(GuardMode::Strict).is_err());
    }

    #[test]
    fn fast_mode_accepts_unchanged_metadata_without_hashing() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("input");
        fs::write(&path, b"content").unwrap();
        let guards = vec![
            Guard::FileMetadata {
                path: path.clone(),
                expected: fingerprint(&path).unwrap(),
            },
            Guard::FileHash {
                path,
                expected: Hash::from(blake3::hash(b"deliberately different")),
            },
        ];
        let report = validate_all(&guards, GuardMode::Fast);
        assert_eq!(report.passed, 2);
        assert!(report.failure.is_none());
    }

    #[test]
    fn strict_mode_hashes_after_safe_metadata_change() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("input");
        let replacement = directory.path().join("replacement");
        fs::write(&path, b"same content").unwrap();
        let expected_metadata = fingerprint(&path).unwrap();
        let expected_hash = hash_file(&path).unwrap();
        fs::write(&replacement, b"same content").unwrap();
        fs::rename(replacement, &path).unwrap();
        let guards = vec![
            Guard::FileMetadata {
                path: path.clone(),
                expected: expected_metadata,
            },
            Guard::FileHash {
                path,
                expected: expected_hash,
            },
        ];
        let report = validate_all(&guards, GuardMode::Strict);
        assert_eq!(report.passed, 2);
        assert!(report.failure.is_none());
    }

    #[test]
    fn directory_open_guard_ignores_entries_created_beside_an_input() {
        let root = tempfile::tempdir().unwrap();
        let directory = root.path().join("work");
        fs::create_dir(&directory).unwrap();
        let guard = Guard::DirectoryOpened {
            path: directory.clone(),
            expected: fingerprint(&directory).unwrap(),
            flags: 0,
            credential: credential_identity(0),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok());
        // Every one of these mutates mtime, ctime, size, or link count. An open observes none of
        // them, so none of them may invalidate the entry.
        fs::write(directory.join("sibling"), b"data").unwrap();
        assert!(guard.validate(GuardMode::Strict).is_ok());
        fs::remove_file(directory.join("sibling")).unwrap();
        assert!(guard.validate(GuardMode::Strict).is_ok());
        fs::create_dir(directory.join("child")).unwrap();
        assert!(guard.validate(GuardMode::Strict).is_ok());
    }

    #[cfg(unix)]
    #[test]
    fn output_prestate_admits_only_an_absent_or_writable_regular_file() {
        use std::os::unix::fs::PermissionsExt;
        let temporary = tempfile::tempdir().unwrap();
        let path = temporary.path().join("output.o");
        let guard = Guard::OutputPrestate {
            path: path.clone(),
            expected: tracejit_effects::OutputPrestateClass::AbsentOrWritableFile,
        };
        assert!(guard.validate(GuardMode::Strict).is_ok(), "absent");
        fs::write(&path, b"old object").unwrap();
        assert!(guard.validate(GuardMode::Strict).is_ok(), "writable file");
        // The class deliberately ignores content, size, inode and timestamps: the audited
        // compiler overwrites the path, so the old bytes cannot reach the artifact.
        fs::write(&path, b"different bytes").unwrap();
        assert!(guard.validate(GuardMode::Strict).is_ok(), "content changed");
        let mut permissions = fs::metadata(&path).unwrap().permissions();
        permissions.set_mode(0o444);
        fs::set_permissions(&path, permissions).unwrap();
        assert!(guard.validate(GuardMode::Strict).is_err(), "read-only file");
        fs::remove_file(&path).unwrap();
        fs::create_dir(&path).unwrap();
        assert!(guard.validate(GuardMode::Strict).is_err(), "directory");
        fs::remove_dir(&path).unwrap();
        fs::write(temporary.path().join("target"), b"x").unwrap();
        std::os::unix::fs::symlink(temporary.path().join("target"), &path).unwrap();
        assert!(guard.validate(GuardMode::Strict).is_err(), "symlink");
        let recorded_other = Guard::OutputPrestate {
            path,
            expected: tracejit_effects::OutputPrestateClass::Other,
        };
        assert!(
            recorded_other.validate(GuardMode::Strict).is_err(),
            "a pre-state that was never writable is not reusable"
        );
    }

    #[cfg(unix)]
    #[test]
    fn compiler_runtime_guard_requires_the_audited_profile() {
        use tracejit_effects::ControlledRuntimeObservation;
        let executable = Path::new("/usr/bin/x86_64-linux-gnu-as");
        if !executable.exists() {
            eprintln!("RESULT compiler-runtime-guard SKIP no audited assembler");
            return;
        }
        let Some(build_id) = tracejit_effects::elf_build_id(executable) else {
            eprintln!("RESULT compiler-runtime-guard SKIP unreadable build id");
            return;
        };
        let Some(profile) = tracejit_effects::compiler_runtime_profile(executable, &build_id)
        else {
            eprintln!("RESULT compiler-runtime-guard SKIP unaudited build {build_id}");
            return;
        };
        assert!(profile.allows(ControlledRuntimeObservation::GetrusageSelf));
        let guard = Guard::ControlledRuntime {
            observation: ControlledRuntimeObservation::GetrusageSelf,
            executable: executable.to_path_buf(),
            expected: hash_file(executable).unwrap(),
            build_id: build_id.clone(),
            length: ControlledRuntimeObservation::GetrusageSelf.length(),
            value: ControlledRuntimeObservation::GetrusageSelf.value(),
            contract: tracejit_effects::COMPILER_RUNTIME_CONTRACT.into(),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok(), "{guard:?}");

        // A different contract cannot claim the record.
        let mut wrong_contract = guard.clone();
        if let Guard::ControlledRuntime { contract, .. } = &mut wrong_contract {
            *contract = tracejit_effects::ALLOCATOR_ENTROPY_CONTRACT.into();
        }
        assert!(wrong_contract.validate(GuardMode::Strict).is_err());

        // A changed binary refuses the record even if the build ID still matches.
        let mut wrong_binary = guard.clone();
        if let Guard::ControlledRuntime { expected, .. } = &mut wrong_binary {
            *expected = canonical_hash(&"a different compiler").unwrap();
        }
        assert!(wrong_binary.validate(GuardMode::Strict).is_err());

        // An observation the profile does not admit is refused rather than trusted.
        let mut wrong_observation = guard.clone();
        if let Guard::ControlledRuntime {
            observation,
            length,
            value,
            ..
        } = &mut wrong_observation
        {
            *observation = ControlledRuntimeObservation::SysinfoMemory;
            *length = ControlledRuntimeObservation::SysinfoMemory.length();
            *value = ControlledRuntimeObservation::SysinfoMemory.value();
        }
        assert!(wrong_observation.validate(GuardMode::Strict).is_err());
    }

    #[cfg(unix)]
    #[test]
    fn controlled_entropy_guard_requires_the_recorded_runtime_and_shape() {
        let library = Path::new("/lib/x86_64-linux-gnu/libc.so.6");
        if !library.exists() {
            eprintln!("RESULT controlled-entropy-guard SKIP");
            return;
        }
        let expected = hash_file(library).unwrap();
        let Some(build_id) = tracejit_effects::elf_build_id(library) else {
            eprintln!("RESULT controlled-entropy-guard SKIP");
            return;
        };
        let Some(profile) = tracejit_effects::allocator_entropy_profile(&build_id) else {
            eprintln!("RESULT controlled-entropy-guard SKIP unaudited build {build_id}");
            return;
        };
        let guard = Guard::ControlledEntropy {
            library: library.to_path_buf(),
            expected,
            build_id: build_id.clone(),
            site_offset: profile.site_offset,
            destination_offset: profile.destination_offset,
            module_offset: profile.site_offset,
            length: 8,
            flags: 1,
            value: tracejit_effects::ALLOCATOR_ENTROPY_VALUE,
            contract: tracejit_effects::ALLOCATOR_ENTROPY_CONTRACT.into(),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok(), "{guard:?}");

        // A runtime whose bytes changed invalidates the record.
        let mut wrong_runtime = guard.clone();
        if let Guard::ControlledEntropy { expected, .. } = &mut wrong_runtime {
            *expected = canonical_hash(&"a different runtime").unwrap();
        }
        assert!(wrong_runtime.validate(GuardMode::Strict).is_err());

        // A record claiming another contract is not interpretable here.
        let mut wrong_contract = guard.clone();
        if let Guard::ControlledEntropy { contract, .. } = &mut wrong_contract {
            *contract = "something-else".into();
        }
        assert!(wrong_contract.validate(GuardMode::Strict).is_err());

        // Only the contract value and the admitted request shape are replayable.
        let mut wrong_value = guard.clone();
        if let Guard::ControlledEntropy { value, .. } = &mut wrong_value {
            *value ^= 1;
        }
        assert!(wrong_value.validate(GuardMode::Strict).is_err());
        let mut wrong_shape = guard.clone();
        if let Guard::ControlledEntropy { flags, .. } = &mut wrong_shape {
            *flags = 0;
        }
        assert!(wrong_shape.validate(GuardMode::Strict).is_err());

        // A build that is not in the audited table is refused even with an apparently valid shape.
        let mut unknown_build = guard.clone();
        if let Guard::ControlledEntropy { build_id, .. } = &mut unknown_build {
            *build_id = "00".repeat(20);
        }
        assert!(unknown_build.validate(GuardMode::Strict).is_err());

        // Degenerate allocator keys are never replayable.
        for degenerate in [0_u64, u64::MAX] {
            let mut wrong = guard.clone();
            if let Guard::ControlledEntropy { value, .. } = &mut wrong {
                *value = degenerate;
            }
            assert!(wrong.validate(GuardMode::Strict).is_err());
        }
    }

    #[test]
    fn directory_open_guard_ignores_timestamps_size_and_link_count() {
        let root = tempfile::tempdir().unwrap();
        let directory = root.path().join("work");
        fs::create_dir(&directory).unwrap();
        let mut expected = fingerprint(&directory).unwrap();
        expected.accessed_ns += 1_000_000_000;
        expected.modified_ns += 1_000_000_000;
        expected.changed_ns += 1_000_000_000;
        expected.size += 4096;
        expected.blocks += 8;
        expected.link_count += 1;
        let guard = Guard::DirectoryOpened {
            path: directory.clone(),
            expected,
            flags: 0,
            credential: credential_identity(0),
        };
        // None of these are observable through an open, so none may invalidate reuse.
        assert!(guard.validate(GuardMode::Strict).is_ok());
    }

    #[test]
    fn directory_open_guard_detects_permission_change() {
        use std::os::unix::fs::PermissionsExt;

        let root = tempfile::tempdir().unwrap();
        let directory = root.path().join("work");
        fs::create_dir(&directory).unwrap();
        let guard = Guard::DirectoryOpened {
            path: directory.clone(),
            expected: fingerprint(&directory).unwrap(),
            flags: 0,
            credential: credential_identity(0),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok());
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o500)).unwrap();
        assert_eq!(
            guard.validate(GuardMode::Strict).unwrap_err().reason,
            "directory identity or permissions changed"
        );
    }

    #[test]
    fn directory_open_guard_detects_removal() {
        let root = tempfile::tempdir().unwrap();
        let directory = root.path().join("work");
        fs::create_dir(&directory).unwrap();
        let guard = Guard::DirectoryOpened {
            path: directory.clone(),
            expected: fingerprint(&directory).unwrap(),
            flags: 0,
            credential: credential_identity(0),
        };
        fs::remove_dir(&directory).unwrap();
        assert_eq!(
            guard.validate(GuardMode::Strict).unwrap_err().reason,
            "directory is unavailable"
        );
    }

    /// Replacement is tested with both directories alive at once so the replacement cannot land on
    /// the just-freed inode: a filesystem is free to reuse it, which would make this test flaky
    /// rather than wrong.
    #[test]
    fn directory_open_guard_detects_replacement() {
        let root = tempfile::tempdir().unwrap();
        let directory = root.path().join("work");
        let replacement = root.path().join("replacement");
        fs::create_dir(&directory).unwrap();
        fs::create_dir(&replacement).unwrap();
        let guard = Guard::DirectoryOpened {
            path: directory.clone(),
            expected: fingerprint(&directory).unwrap(),
            flags: 0,
            credential: credential_identity(0),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok());
        fs::remove_dir(&directory).unwrap();
        fs::rename(&replacement, &directory).unwrap();
        assert_eq!(
            guard.validate(GuardMode::Strict).unwrap_err().reason,
            "directory identity or permissions changed"
        );
    }

    #[test]
    fn directory_open_guard_detects_a_type_change() {
        let root = tempfile::tempdir().unwrap();
        let directory = root.path().join("work");
        fs::create_dir(&directory).unwrap();
        let guard = Guard::DirectoryOpened {
            path: directory.clone(),
            expected: fingerprint(&directory).unwrap(),
            flags: 0,
            credential: credential_identity(0),
        };
        fs::remove_dir(&directory).unwrap();
        fs::write(&directory, b"a file where a directory was").unwrap();
        assert_eq!(
            guard.validate(GuardMode::Strict).unwrap_err().reason,
            "path is no longer a directory"
        );
    }

    /// The reduced comparison must not leak into genuine directory metadata reads.
    #[test]
    fn explicit_directory_metadata_guard_still_compares_timestamps() {
        let root = tempfile::tempdir().unwrap();
        let directory = root.path().join("work");
        fs::create_dir(&directory).unwrap();
        assert!(Guard::DirectoryOpened {
            path: directory.clone(),
            expected: fingerprint(&directory).unwrap(),
            flags: 0,
            credential: credential_identity(0),
        }
        .validate(GuardMode::Strict)
        .is_ok());
        // The expected fingerprint is synthesized so the assertion depends on the comparison
        // itself, not on how quickly this filesystem publishes an entry-creation timestamp to a
        // later `stat` in the same process (measured: it can lag by tens of milliseconds here).
        let mut changed = fingerprint(&directory).unwrap();
        changed.modified_ns += 1_000_000_000;
        changed.changed_ns += 1_000_000_000;
        let guard = Guard::FileMetadata {
            path: directory.clone(),
            expected: changed,
        };
        assert_eq!(
            guard.validate(GuardMode::Strict).unwrap_err().reason,
            "file metadata changed"
        );
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn access_guard_replays_the_kernel_answer() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("probe");
        fs::write(&path, b"x").unwrap();
        let guard = Guard::AccessCheck {
            path: path.clone(),
            mode: libc::F_OK,
            flags: 0,
            expected: None,
            credential: credential_identity(0),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok());
        fs::remove_file(&path).unwrap();
        let failure = guard.validate(GuardMode::Strict).unwrap_err();
        assert_eq!(failure.reason, "access check result changed");
        assert!(failure.actual.contains(&libc::ENOENT.to_string()));
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn access_guard_keeps_a_recorded_denial_that_still_holds() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("absent");
        let guard = Guard::AccessCheck {
            path,
            mode: libc::F_OK,
            flags: 0,
            expected: Some(libc::ENOENT),
            credential: credential_identity(0),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok());
    }

    #[cfg(unix)]
    #[test]
    fn content_hash_does_not_override_permission_change() {
        use std::os::unix::fs::PermissionsExt;

        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("input");
        fs::write(&path, b"same content").unwrap();
        let expected_metadata = fingerprint(&path).unwrap();
        let expected_hash = hash_file(&path).unwrap();
        let changed_mode = expected_metadata.mode ^ 0o100;
        fs::set_permissions(&path, fs::Permissions::from_mode(changed_mode)).unwrap();
        let guards = vec![
            Guard::FileMetadata {
                path: path.clone(),
                expected: expected_metadata,
            },
            Guard::FileHash {
                path,
                expected: expected_hash,
            },
        ];
        assert!(validate_all(&guards, GuardMode::Strict).failure.is_some());
    }
    #[cfg(target_os = "linux")]
    #[test]
    fn filesystem_stat_guard_replays_every_field_and_detects_capacity_change() {
        // `/proc` is a pseudo-filesystem whose statfs answer is constant, so the assertion is
        // about the comparison and not about how busy the host is.
        let path = Path::new("/proc");
        let (stats, errno) = statfs_query(path, FilesystemStatsSource::Path).unwrap();
        let stats = stats.expect("statfs on /proc succeeds");
        assert!(errno.is_none());
        let guard = Guard::FilesystemStats {
            path: path.to_path_buf(),
            source: FilesystemStatsSource::Path,
            expected: Some(stats),
            errno: None,
            fingerprint: Some(fingerprint(path).unwrap()),
            credential: credential_identity(0),
            mount_namespace: namespace_identity(0),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok());
        // A capacity field is exactly the kind of value a program can read, so a change to it
        // must deoptimize instead of being treated as noise.
        let mut moved = stats;
        moved.f_bfree = moved.f_bfree.wrapping_sub(1);
        let moved_guard = Guard::FilesystemStats {
            path: path.to_path_buf(),
            source: FilesystemStatsSource::Path,
            expected: Some(moved),
            errno: None,
            fingerprint: Some(fingerprint(path).unwrap()),
            credential: credential_identity(0),
            mount_namespace: namespace_identity(0),
        };
        let failure = moved_guard.validate(GuardMode::Strict).unwrap_err();
        assert!(
            failure.reason.contains("filesystem statistics changed"),
            "{failure:?}"
        );
        // A descriptor-sourced query is replayed as a descriptor query, not as a pathname one.
        let descriptor = Guard::FilesystemStats {
            path: path.to_path_buf(),
            source: FilesystemStatsSource::Descriptor,
            expected: Some(stats),
            errno: None,
            fingerprint: Some(fingerprint(path).unwrap()),
            credential: credential_identity(0),
            mount_namespace: namespace_identity(0),
        };
        assert!(descriptor.validate(GuardMode::Strict).is_ok());
    }

    #[cfg(target_os = "linux")]
    fn enumerate(path: &Path) -> Vec<DirectoryEnumerationRequest> {
        use std::os::unix::ffi::OsStrExt;

        let name = std::ffi::CString::new(path.as_os_str().as_bytes()).unwrap();
        // SAFETY: name is a valid NUL-terminated string.
        let fd = unsafe {
            libc::open(
                name.as_ptr(),
                libc::O_RDONLY | libc::O_DIRECTORY | libc::O_CLOEXEC,
            )
        };
        assert!(fd >= 0);
        let mut requests = Vec::new();
        loop {
            let requested = 4096_u64;
            let mut buffer = vec![0_u8; requested as usize];
            // SAFETY: buffer is valid for `requested` bytes and fd is an open directory.
            let read =
                unsafe { libc::syscall(libc::SYS_getdents64, fd, buffer.as_mut_ptr(), requested) };
            assert!(read >= 0);
            buffer.truncate(read as usize);
            let eof = buffer.is_empty();
            requests.push(DirectoryEnumerationRequest {
                requested,
                returned: buffer,
            });
            if eof {
                break;
            }
        }
        // SAFETY: fd was opened above and is not used afterwards.
        unsafe { libc::close(fd) };
        requests
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn directory_enumeration_guard_replays_the_exact_entry_stream() {
        let directory = tempfile::tempdir().unwrap();
        fs::write(directory.path().join("a"), b"a").unwrap();
        fs::write(directory.path().join("b"), b"b").unwrap();
        let requests = enumerate(directory.path());
        assert!(!requests.is_empty());
        let guard = Guard::DirectoryEnumerated {
            path: directory.path().to_path_buf(),
            requests,
            expected: fingerprint(directory.path()).unwrap(),
            credential: credential_identity(0),
            mount_namespace: namespace_identity(0),
        };
        assert!(guard.validate(GuardMode::Strict).is_ok());
        // A new entry changes the byte stream, including its order and cookies.
        fs::write(directory.path().join("c"), b"c").unwrap();
        let failure = guard.validate(GuardMode::Strict).unwrap_err();
        assert!(
            failure.reason.contains("entry stream changed"),
            "{failure:?}"
        );
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn inherited_stream_guard_refuses_stdin_that_is_not_the_recorded_file() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("input.txt");
        fs::write(&path, b"payload").unwrap();
        let guard = Guard::InheritedStream {
            path: path.clone(),
            expected_hash: Some(hash_file(&path).unwrap()),
            fingerprint: Some(fingerprint(&path).unwrap()),
            start_offset: 0,
            end_offset: 7,
        };
        // The test harness stdin is not this file, so the guard must fail closed rather than
        // reuse output computed from different bytes.
        let failure = guard.validate(GuardMode::Strict).unwrap_err();
        assert!(failure.reason.contains("inherited stdin"), "{failure:?}");
    }

    struct FakeDescriptorDirectory {
        directory_fd: Result<i32, i32>,
        entries: std::collections::VecDeque<Result<i32, i32>>,
        close: Result<(), i32>,
        closed: bool,
    }

    impl FakeDescriptorDirectory {
        fn new(directory_fd: i32, entries: Vec<Result<i32, i32>>) -> Self {
            Self {
                directory_fd: Ok(directory_fd),
                entries: entries.into(),
                close: Ok(()),
                closed: false,
            }
        }
    }

    impl DescriptorDirectory for FakeDescriptorDirectory {
        fn directory_fd(&self) -> Result<i32, io::Error> {
            self.directory_fd.map_err(io::Error::from_raw_os_error)
        }

        fn next_fd(&mut self) -> Result<Option<i32>, io::Error> {
            match self.entries.pop_front() {
                Some(entry) => entry.map(Some).map_err(io::Error::from_raw_os_error),
                None => Ok(None),
            }
        }

        fn close(&mut self) -> Result<(), io::Error> {
            self.closed = true;
            self.close.map_err(io::Error::from_raw_os_error)
        }
    }

    fn scan_fake(
        entries: Vec<Result<i32, i32>>,
        mut cloexec: impl FnMut(i32) -> Result<bool, i32>,
    ) -> Result<Option<i32>, io::Error> {
        let mut directory = FakeDescriptorDirectory::new(4, entries);
        scan_inherited_descriptors(&mut directory, |fd| {
            cloexec(fd).map_err(io::Error::from_raw_os_error)
        })
    }

    #[test]
    fn descriptor_scan_returns_first_surviving_descriptor() {
        let found = scan_fake(vec![Ok(4), Ok(5), Ok(6)], |fd| Ok(fd == 5)).unwrap();
        assert_eq!(found, Some(6));
    }

    #[test]
    fn descriptor_scan_fails_before_the_first_entry() {
        let error = scan_fake(vec![Err(libc::EIO)], |_| Ok(false)).unwrap_err();
        assert_eq!(error.raw_os_error(), Some(libc::EIO));
    }

    #[test]
    fn descriptor_scan_fails_after_entries_without_treating_them_as_eof() {
        let error = scan_fake(vec![Ok(4), Err(libc::EINTR), Ok(5)], |_| Ok(true)).unwrap_err();
        assert_eq!(error.raw_os_error(), Some(libc::EINTR));
    }

    #[test]
    fn descriptor_scan_fails_when_fcntl_cannot_establish_identity() {
        let error = scan_fake(vec![Ok(5)], |_| Err(libc::EBADF)).unwrap_err();
        assert_eq!(error.raw_os_error(), Some(libc::EBADF));
    }

    #[test]
    fn descriptor_scan_skips_cloexec_and_directory_descriptors() {
        let mut directory =
            FakeDescriptorDirectory::new(4, vec![Ok(0), Ok(1), Ok(2), Ok(4), Ok(5)]);
        let found = scan_inherited_descriptors(&mut directory, |_| Ok(true)).unwrap();
        assert_eq!(found, None);
        assert!(directory.closed);
    }

    #[test]
    fn descriptor_scan_reports_close_failure_even_when_no_descriptor_was_found() {
        let mut directory = FakeDescriptorDirectory::new(4, vec![Ok(3)]);
        directory.close = Err(libc::EIO);
        let error = scan_inherited_descriptors(&mut directory, |_| Ok(true)).unwrap_err();
        assert_eq!(error.raw_os_error(), Some(libc::EIO));
    }

    #[test]
    fn descriptor_scan_reports_directory_fd_failure_and_closes() {
        let mut directory = FakeDescriptorDirectory::new(4, vec![]);
        directory.directory_fd = Err(libc::EIO);
        let error = scan_inherited_descriptors(&mut directory, |_| Ok(false)).unwrap_err();
        assert_eq!(error.raw_os_error(), Some(libc::EIO));
        assert!(directory.closed);
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn directory_open_guard_replays_o_path_without_read_permission() {
        use std::os::unix::fs::PermissionsExt;

        let root = tempfile::tempdir().unwrap();
        let directory = root.path().join("search-only");
        fs::create_dir(&directory).unwrap();
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o100)).unwrap();
        let expected = fingerprint(&directory).unwrap();
        let guard = Guard::DirectoryOpened {
            path: directory.clone(),
            expected,
            flags: libc::O_PATH,
            credential: credential_identity(0),
        };
        // `O_PATH` needs search permission only. Replaying it as a read would deoptimize a
        // record that a fresh `O_PATH` open still satisfies.
        assert!(guard.validate(GuardMode::Strict).is_ok());
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o700)).unwrap();
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn directory_open_guard_requires_the_recorded_credentials() {
        let root = tempfile::tempdir().unwrap();
        let guard = Guard::DirectoryOpened {
            path: root.path().to_path_buf(),
            expected: fingerprint(root.path()).unwrap(),
            flags: 0,
            credential: None,
        };
        let failure = guard.validate(GuardMode::Strict).unwrap_err();
        assert!(failure.reason.contains("credentials"), "{failure:?}");
    }
}

#[cfg(all(test, target_os = "linux"))]
mod denied_effect_tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    fn denied_parent(directory: &Path, target: &Path) -> (Guard, FileFingerprint) {
        let fingerprint = symlink_fingerprint(directory).unwrap();
        let guard = Guard::FailedOpen {
            path: target.to_path_buf(),
            parent: directory.to_path_buf(),
            flags: libc::O_WRONLY | libc::O_CREAT,
            errno: libc::EACCES,
            basis: tracejit_effects::DenialBasis::ParentDirectory,
            parent_fingerprint: fingerprint.clone(),
            target_fingerprint: None,
            credential: credential_identity(0),
        };
        (guard, fingerprint)
    }

    #[test]
    fn a_denied_create_guard_holds_while_the_directory_still_denies() {
        if effective_capabilities() != Some(0) {
            // A process that can override discretionary checks cannot use this contract.
            return;
        }
        let temporary = tempfile::tempdir().unwrap();
        let directory = temporary.path().join("readonly");
        fs::create_dir(&directory).unwrap();
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o555)).unwrap();
        let target = directory.join("out.bin");
        let (guard, _) = denied_parent(&directory, &target);
        guard.validate(GuardMode::Strict).unwrap();
    }

    #[test]
    fn a_denied_create_guard_refuses_when_the_target_appears() {
        if effective_capabilities() != Some(0) {
            return;
        }
        let temporary = tempfile::tempdir().unwrap();
        let directory = temporary.path().join("readonly");
        fs::create_dir(&directory).unwrap();
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o555)).unwrap();
        let target = directory.join("out.bin");
        let (guard, fingerprint) = denied_parent(&directory, &target);
        // A target cannot appear in a directory without moving that directory's change time, so
        // the recorded guard now refuses one step earlier. Both refusals are correct; the
        // stricter one is what an ordinary appearance produces.
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o755)).unwrap();
        fs::write(&target, b"appeared").unwrap();
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o555)).unwrap();
        assert_eq!(
            symlink_fingerprint(&directory)
                .unwrap()
                .permission_identity(),
            fingerprint.permission_identity()
        );
        assert!(
            guard.validate(GuardMode::Strict).is_err(),
            "an appeared target must withdraw the record"
        );
        // Reach the absence check itself by recording the directory as it is now, so the
        // target's existence is the only thing left to fail on.
        let live = symlink_fingerprint(&directory).unwrap();
        let refreshed = Guard::FailedOpen {
            path: target.clone(),
            parent: directory.clone(),
            flags: libc::O_WRONLY | libc::O_CREAT,
            errno: libc::EACCES,
            basis: tracejit_effects::DenialBasis::ParentDirectory,
            parent_fingerprint: live,
            target_fingerprint: None,
            credential: credential_identity(0),
        };
        let failure = refreshed.validate(GuardMode::Strict).unwrap_err();
        assert!(
            failure.reason.contains("now exists"),
            "expected the target's appearance to withdraw the denial: {failure:?}"
        );
    }

    #[test]
    fn a_denied_create_guard_refuses_under_different_credentials() {
        let temporary = tempfile::tempdir().unwrap();
        let directory = temporary.path().join("readonly");
        fs::create_dir(&directory).unwrap();
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o555)).unwrap();
        let target = directory.join("out.bin");
        let (guard, _) = denied_parent(&directory, &target);
        let unbound = match guard {
            Guard::FailedOpen {
                path,
                parent,
                flags,
                errno,
                basis,
                parent_fingerprint,
                target_fingerprint,
                ..
            } => Guard::FailedOpen {
                path,
                parent,
                flags,
                errno,
                basis,
                parent_fingerprint,
                target_fingerprint,
                credential: None,
            },
            other => panic!("unexpected guard {other:?}"),
        };
        let failure = unbound.validate(GuardMode::Strict).unwrap_err();
        assert!(failure.reason.contains("credentials"), "{failure:?}");
    }

    #[test]
    fn a_capture_descriptor_record_holds_only_its_constructed_values() {
        for (command, value) in [
            (libc::F_GETFD, 0_i64),
            (libc::F_GETFL, i64::from(libc::O_WRONLY)),
        ] {
            Guard::DescriptorFlags {
                fd: 1,
                command,
                value,
                origin: tracejit_effects::DescriptorOrigin::TracerCapturePipe,
                credential: None,
            }
            .validate(GuardMode::Strict)
            .unwrap();
        }
        // A capture pipe cannot report a different access mode, and a query that the tracer does
        // not construct a value for is refused rather than assumed.
        let wrong = Guard::DescriptorFlags {
            fd: 1,
            command: libc::F_GETFL,
            value: i64::from(libc::O_RDWR),
            origin: tracejit_effects::DescriptorOrigin::TracerCapturePipe,
            credential: None,
        };
        assert!(wrong.validate(GuardMode::Strict).is_err());
        let unmodelled = Guard::DescriptorFlags {
            fd: 2,
            command: libc::F_GETPIPE_SZ,
            value: 65536,
            origin: tracejit_effects::DescriptorOrigin::TracerCapturePipe,
            credential: None,
        };
        assert!(unmodelled.validate(GuardMode::Strict).is_err());
    }

    #[test]
    fn an_inherited_descriptor_record_is_re_observed_on_descriptor_zero() {
        let temporary = tempfile::tempdir().unwrap();
        let input = temporary.path().join("input.txt");
        fs::write(&input, b"").unwrap();
        let file = fs::File::open(&input).unwrap();
        // SAFETY: the test owns descriptor 0 only for the duration of this assertion; the file is
        // opened read-only and never read.
        let value = unsafe { libc::fcntl(std::os::fd::AsRawFd::as_raw_fd(&file), libc::F_GETFL) };
        let record = |value: i64| Guard::DescriptorFlags {
            fd: 0,
            command: libc::F_GETFL,
            value,
            origin: tracejit_effects::DescriptorOrigin::InheritedStdin,
            credential: credential_identity(0),
        };
        // Descriptor 0 of *this* process is whatever the test runner gave it, so the assertion is
        // that the guard compares against the live answer rather than trusting the record: the
        // recorded value must be the one the kernel reports now.
        let live = unsafe { libc::fcntl(0, libc::F_GETFL) } as i64;
        record(live).validate(GuardMode::Strict).unwrap();
        let failure = record(live ^ 1).validate(GuardMode::Strict).unwrap_err();
        assert!(
            failure.reason.contains("flags changed") || failure.reason.contains("query failed"),
            "{failure:?}"
        );
        let _ = value;
    }
}
