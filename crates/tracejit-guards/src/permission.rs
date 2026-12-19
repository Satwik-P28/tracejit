//! Validation of the P0-F1 output-permission obligations.
//!
//! Every expectation recorded by `tracejit-trace` is re-derived here from the live filesystem at
//! reuse. Validation is read-only. A probe that cannot answer is a refusal, never an absence: the
//! distinction between "confirmed absent" and "unresolved" is the whole point of the probe
//! taxonomy in `docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md` §5.4.5.

use crate::credential_identity;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::ffi::CString;
use std::fs;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::os::unix::io::AsRawFd;
use std::path::Path;
use tracejit_effects::{
    AccessMode, CredentialDomain, FilesystemIdentity, Hash, LifetimeId, MetadataOperation,
    MountIdMapping, ObligationId, ObligationKind, ObligationManifest, ParentContext, PathState,
    PermissionExpectation, ProcessIdentity,
};

const FS_IOC_GETFLAGS: libc::c_ulong = 0x8008_6601;
const FS_IMMUTABLE_FL: libc::c_int = 0x0000_0010;
const FS_APPEND_FL: libc::c_int = 0x0000_0020;

const CAP_DAC_OVERRIDE: u64 = 1 << 1;
const CAP_DAC_READ_SEARCH: u64 = 1 << 2;
const CAP_FOWNER: u64 = 1 << 3;
const CAP_FSETID: u64 = 1 << 4;

/// A failed obligation: the compiler builds a `GuardFailure` from these three strings.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct PermissionFailure {
    pub reason: String,
    pub expected: String,
    pub actual: String,
}

impl PermissionFailure {
    pub fn new(
        reason: impl Into<String>,
        expected: impl Into<String>,
        actual: impl Into<String>,
    ) -> Self {
        Self {
            reason: reason.into(),
            expected: expected.into(),
            actual: actual.into(),
        }
    }
}

/// One process's inherited mask and its parent link, for fork-consistency replay.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct UmaskExpectation {
    pub process: ProcessIdentity,
    pub inherited: u32,
    pub parent: Option<ProcessIdentity>,
    pub fork_sequence: Option<u64>,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct UmaskChangeRecord {
    pub process: ProcessIdentity,
    pub sequence: u64,
    pub previous: u32,
    pub set: u32,
}

/// The mask a creation actually used, anchored to its ordinary effect occurrence.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct UmaskCreation {
    pub process: ProcessIdentity,
    pub sequence: u64,
    pub mask: u32,
}

fn self_status() -> Option<String> {
    fs::read_to_string("/proc/self/status").ok()
}

fn self_umask() -> Option<u32> {
    let status = self_status()?;
    let line = status.lines().find(|line| line.starts_with("Umask:"))?;
    u32::from_str_radix(line.split_whitespace().nth(1)?, 8)
        .ok()
        .map(|mask| mask & 0o777)
}

#[derive(Clone, Copy, Debug)]
struct Credentials {
    euid: u32,
    egid: u32,
    groups: [u32; 64],
    group_count: usize,
    cap_eff: u64,
}

impl Credentials {
    fn in_group(&self, gid: u32) -> bool {
        gid == self.egid || self.groups[..self.group_count].contains(&gid)
    }
}

fn self_credentials() -> Option<Credentials> {
    let status = self_status()?;
    let uid_line = status.lines().find(|line| line.starts_with("Uid:"))?;
    let euid = uid_line.split_whitespace().nth(2)?.parse().ok()?;
    let gid_line = status.lines().find(|line| line.starts_with("Gid:"))?;
    let egid = gid_line.split_whitespace().nth(2)?.parse().ok()?;
    let mut groups = [0_u32; 64];
    let mut group_count = 0;
    if let Some(line) = status.lines().find(|line| line.starts_with("Groups:")) {
        for value in line.split_whitespace().skip(1) {
            if group_count == groups.len() {
                break;
            }
            if let Ok(gid) = value.parse() {
                groups[group_count] = gid;
                group_count += 1;
            }
        }
    }
    let cap_eff = status
        .lines()
        .find(|line| line.starts_with("CapEff:"))
        .and_then(|line| u64::from_str_radix(line.split_whitespace().nth(1)?, 16).ok())
        .unwrap_or(0);
    Some(Credentials {
        euid,
        egid,
        groups,
        group_count,
        cap_eff,
    })
}

/// The credential domain of the supervisor, computed exactly as capture does.
pub fn credential_domain_self() -> Option<CredentialDomain> {
    let digest = credential_identity(0)?;
    let status = self_status()?;
    // This runs in the supervisor, which never had the enforcement policy applied to itself, so
    // its `NoNewPrivs` is the inherited value that capture records from the supervisor too.
    let extra = ["CapBnd:", "NoNewPrivs:"]
        .iter()
        .filter_map(|key| status.lines().find(|line| line.starts_with(key)))
        .collect::<Vec<_>>()
        .join("\n");
    let user_ns = fs::metadata("/proc/self/ns/user").ok()?.ino();
    let uid_map = fs::read_to_string("/proc/self/uid_map").ok()?;
    let gid_map = fs::read_to_string("/proc/self/gid_map").ok()?;
    let lsm_label = fs::read_to_string("/proc/self/attr/current")
        .ok()?
        .trim_end()
        .to_owned();
    Some(CredentialDomain {
        digest,
        extra,
        user_ns,
        uid_map,
        gid_map,
        lsm_label,
    })
}

/// The live path state, using the same classification capture recorded.
pub fn probe_path_state(path: &Path) -> PathState {
    let metadata = match fs::symlink_metadata(path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return PathState::Absent,
        Err(_) => return PathState::Other,
    };
    if metadata.file_type().is_symlink() {
        return PathState::Other;
    }
    let mode = metadata.mode() & 0o7777;
    if metadata.file_type().is_file() {
        PathState::Regular {
            dev: metadata.dev(),
            ino: metadata.ino(),
            mode,
            uid: metadata.uid(),
            gid: metadata.gid(),
            nlink: metadata.nlink(),
        }
    } else if metadata.is_dir() {
        PathState::Directory {
            dev: metadata.dev(),
            ino: metadata.ino(),
            mode,
            uid: metadata.uid(),
            gid: metadata.gid(),
        }
    } else {
        PathState::Other
    }
}

thread_local! {
    static DESTINATION_OBSERVER: std::cell::RefCell<Option<Vec<(std::path::PathBuf, PathState)>>> =
        const { std::cell::RefCell::new(None) };
}

/// Run a guard pass while recording the destination state each permission check decided against.
///
/// The recorded state is the one the check observed, not a later sample. It exists so a caller can
/// hold exactly the state the permission guards authorized and bind later filesystem work to it,
/// instead of re-deriving authorization from a fresh read. Nothing is recorded unless an observer
/// is installed.
pub fn observe_destinations<T>(
    pass: impl FnOnce() -> T,
) -> (T, Vec<(std::path::PathBuf, PathState)>) {
    // Nesting restores the outer collector instead of discarding it. A panicking pass leaves the
    // last collection installed; the next call replaces it, and the record is dropped, so a stale
    // collection is never read as a decision.
    let previous = DESTINATION_OBSERVER.with(|slot| slot.replace(Some(Vec::new())));
    let outcome = pass();
    let observed = DESTINATION_OBSERVER
        .with(|slot| slot.borrow_mut().take())
        .unwrap_or_default();
    DESTINATION_OBSERVER.with(|slot| *slot.borrow_mut() = previous);
    (outcome, observed)
}

fn record_destination(path: &Path, state: PathState) {
    DESTINATION_OBSERVER.with(|slot| {
        if let Some(observed) = slot.borrow_mut().as_mut() {
            observed.push((path.to_path_buf(), state));
        }
    });
}

/// `Ok(true)` present, `Ok(false)` confirmed absent, `Err` unresolved.
fn xattr_probe(path: &Path, name: &str) -> Result<bool, String> {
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

/// Probes the immutable/append-only inode flags without waiting on a non-regular replacement.
/// `O_NONBLOCK` returns at once for a FIFO and `O_NOFOLLOW` refuses a symlink; the opened
/// descriptor must be a regular file or a directory (the parent probe uses this too).
fn inode_flags(path: &Path) -> Result<(bool, bool), String> {
    use std::os::unix::fs::OpenOptionsExt;
    let file = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
        .map_err(|error| format!("inode-flag probe failed: {error}"))?;
    let metadata = file
        .metadata()
        .map_err(|error| format!("inode-flag probe failed: {error}"))?;
    if !metadata.file_type().is_file() && !metadata.is_dir() {
        return Err("inode-flag probe refused: path is not a regular file or directory".to_owned());
    }
    let mut flags: libc::c_int = 0;
    let result = unsafe { libc::ioctl(file.as_raw_fd(), FS_IOC_GETFLAGS, &mut flags) };
    if result == 0 {
        return Ok((flags & FS_IMMUTABLE_FL != 0, flags & FS_APPEND_FL != 0));
    }
    match std::io::Error::last_os_error().raw_os_error() {
        Some(libc::ENOTTY) | Some(libc::ENOTSUP) => Ok((false, false)),
        Some(errno) => Err(format!("inode-flag probe failed with errno {errno}")),
        None => Err("inode-flag probe failed without an errno".to_owned()),
    }
}

/// Re-derives the parent context. Any probe error is unresolved and therefore a refusal.
pub fn probe_parent(path: &Path) -> Result<ParentContext, String> {
    let parent = path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
        .ok_or_else(|| format!("{} has no parent directory", path.display()))?;
    let metadata =
        fs::symlink_metadata(parent).map_err(|error| format!("parent unreadable: {error}"))?;
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        return Err(format!(
            "parent {} is not a real directory",
            parent.display()
        ));
    }
    Ok(ParentContext {
        dev: metadata.dev(),
        ino: metadata.ino(),
        uid: metadata.uid(),
        gid: metadata.gid(),
        mode: metadata.mode() & 0o7777,
        setgid: metadata.mode() & 0o2000 != 0,
        sticky: metadata.mode() & 0o1000 != 0,
        default_acl: xattr_probe(parent, "system.posix_acl_default")?,
        access_acl: xattr_probe(parent, "system.posix_acl_access")?,
        immutable: inode_flags(parent)?.0,
        append_only: inode_flags(parent)?.1,
    })
}

/// Mode arithmetic for one access request. `CAP_DAC_OVERRIDE` and `CAP_DAC_READ_SEARCH` are
/// modelled explicitly; root has no separate rule because its `CapEff` supplies the bypass.
fn mode_permits(
    state: &PathState,
    credentials: &Credentials,
    read: bool,
    write: bool,
    search: bool,
) -> bool {
    let (mode, uid, gid) = match state {
        PathState::Regular { mode, uid, gid, .. } | PathState::Directory { mode, uid, gid, .. } => {
            (*mode, *uid, *gid)
        }
        _ => return false,
    };
    if credentials.cap_eff & CAP_DAC_OVERRIDE != 0 {
        return true;
    }
    if !write && credentials.cap_eff & CAP_DAC_READ_SEARCH != 0 {
        return true;
    }
    let class = if credentials.euid == uid {
        (mode >> 6) & 0o7
    } else if credentials.in_group(gid) {
        (mode >> 3) & 0o7
    } else {
        mode & 0o7
    };
    (!read || class & 0o4 != 0) && (!write || class & 0o2 != 0) && (!search || class & 0o1 != 0)
}

fn same_identity(recorded: &PathState, actual: &PathState) -> bool {
    match (recorded, actual) {
        (
            PathState::Regular {
                dev, ino, uid, gid, ..
            },
            PathState::Regular {
                dev: actual_dev,
                ino: actual_ino,
                uid: actual_uid,
                gid: actual_gid,
                ..
            },
        )
        | (
            PathState::Directory {
                dev, ino, uid, gid, ..
            },
            PathState::Directory {
                dev: actual_dev,
                ino: actual_ino,
                uid: actual_uid,
                gid: actual_gid,
                ..
            },
        ) => dev == actual_dev && ino == actual_ino && uid == actual_uid && gid == actual_gid,
        _ => recorded == actual,
    }
}

fn check_credential(recorded: &Hash) -> Result<(), PermissionFailure> {
    let Some(actual) = credential_identity(0) else {
        return Err(PermissionFailure::new(
            "credential identity is unreadable",
            recorded.to_string(),
            "unreadable",
        ));
    };
    if &actual == recorded {
        Ok(())
    } else {
        Err(PermissionFailure::new(
            "credential identity changed",
            recorded.to_string(),
            actual.to_string(),
        ))
    }
}

fn check_path_state(path: &Path, expected: &PathState) -> Result<(), PermissionFailure> {
    let actual = probe_path_state(path);
    record_destination(path, actual);
    if actual.same_permissions(expected) {
        Ok(())
    } else {
        Err(PermissionFailure::new(
            "path state changed",
            format!("{expected:?}"),
            format!("{actual:?}"),
        ))
    }
}

/// Refuse an endpoint whose metadata can change the result of an operation or the restored
/// output without changing the mode: a POSIX ACL or capability attribute grants authority the
/// permission bits do not describe, and an immutable/append-only inode flag makes the operation
/// fail in a fresh execution.
fn check_no_metadata_extensions(path: &Path, role: &str) -> Result<(), PermissionFailure> {
    // An absent path carries no extensions. Every caller that requires presence has already
    // compared the state; a create whose destination is confirmed absent has nothing to inspect.
    if probe_path_state(path).is_absent() {
        return Ok(());
    }
    match xattr_probe(path, "system.posix_acl_access") {
        Ok(false) => {}
        Ok(true) => {
            return Err(PermissionFailure::new(
                format!("{role} carries an access ACL"),
                "confirmed absent",
                "present",
            ))
        }
        Err(detail) => {
            return Err(PermissionFailure::new(
                format!("{role} ACL probe is unresolved"),
                "confirmed absent",
                detail,
            ))
        }
    }
    match xattr_probe(path, "security.capability") {
        Ok(false) => {}
        Ok(true) => {
            return Err(PermissionFailure::new(
                format!("{role} carries a capability attribute"),
                "confirmed absent",
                "present",
            ))
        }
        Err(detail) => {
            return Err(PermissionFailure::new(
                format!("{role} capability probe is unresolved"),
                "confirmed absent",
                detail,
            ))
        }
    }
    match inode_flags(path) {
        Ok((false, false)) => Ok(()),
        Ok((immutable, append_only)) => Err(PermissionFailure::new(
            format!("{role} has an inode restriction"),
            "no immutable/append-only flag",
            format!("immutable={immutable} append_only={append_only}"),
        )),
        Err(detail) => Err(PermissionFailure::new(
            format!("{role} inode-flag probe is unresolved"),
            "no restriction",
            detail,
        )),
    }
}

fn check_no_inode_restriction(path: &Path, role: &str) -> Result<(), PermissionFailure> {
    match inode_flags(path) {
        Ok((false, false)) => Ok(()),
        Ok((immutable, append_only)) => Err(PermissionFailure::new(
            format!("{role} has an inode restriction"),
            "no immutable/append-only flag",
            format!("immutable={immutable} append_only={append_only}"),
        )),
        Err(detail) => Err(PermissionFailure::new(
            format!("{role} inode-flag probe is unresolved"),
            "no restriction",
            detail,
        )),
    }
}

fn check_parent(path: &Path, expected: &ParentContext) -> Result<(), PermissionFailure> {
    let actual = probe_parent(path).map_err(|detail| {
        PermissionFailure::new(
            "parent context is unresolved",
            format!("{expected:?}"),
            detail,
        )
    })?;
    if &actual == expected {
        Ok(())
    } else {
        Err(PermissionFailure::new(
            "parent context changed",
            format!("{expected:?}"),
            format!("{actual:?}"),
        ))
    }
}

fn check_access(
    state: &PathState,
    access: AccessMode,
    path_description: &str,
) -> Result<(), PermissionFailure> {
    let credentials = self_credentials().ok_or_else(|| {
        PermissionFailure::new(
            "supervisor credentials are unreadable",
            "readable credential set",
            "unreadable",
        )
    })?;
    let (read, write) = access.requires();
    if mode_permits(state, &credentials, read, write, false) {
        Ok(())
    } else {
        Err(PermissionFailure::new(
            format!("recorded access mode cannot be replayed on {path_description}"),
            format!("{access:?}"),
            format!("{state:?}"),
        ))
    }
}

fn check_directory_access(parent: &ParentContext) -> Result<(), PermissionFailure> {
    let credentials = self_credentials().ok_or_else(|| {
        PermissionFailure::new(
            "supervisor credentials are unreadable",
            "readable credential set",
            "unreadable",
        )
    })?;
    let state = PathState::Directory {
        dev: parent.dev,
        ino: parent.ino,
        mode: parent.mode,
        uid: parent.uid,
        gid: parent.gid,
    };
    if mode_permits(&state, &credentials, false, true, true) {
        Ok(())
    } else {
        Err(PermissionFailure::new(
            "parent no longer grants write and search permission",
            "write and search",
            format!("mode {:03o}", parent.mode),
        ))
    }
}

fn path_mode(state: &PathState) -> Option<u32> {
    match state {
        PathState::Regular { mode, .. } | PathState::Directory { mode, .. } => Some(*mode),
        _ => None,
    }
}

fn path_owner(state: &PathState) -> Option<u32> {
    match state {
        PathState::Regular { uid, .. } | PathState::Directory { uid, .. } => Some(*uid),
        _ => None,
    }
}

fn check_sticky(parent: &ParentContext, entry_uid: u32) -> Result<(), PermissionFailure> {
    if !parent.sticky {
        return Ok(());
    }
    let credentials = self_credentials().ok_or_else(|| {
        PermissionFailure::new(
            "supervisor credentials are unreadable",
            "credentials",
            "unreadable",
        )
    })?;
    if entry_uid == credentials.euid
        || parent.uid == credentials.euid
        || credentials.cap_eff & CAP_FOWNER != 0
    {
        Ok(())
    } else {
        Err(PermissionFailure::new(
            "sticky-directory replacement is not authorized",
            format!("entry owned by {}", credentials.euid),
            format!(
                "entry owned by {entry_uid} in directory owned by {}",
                parent.uid
            ),
        ))
    }
}

/// Validate one occurrence. `path` is the diagnostic path the occurrence names.
pub fn validate_permission(
    id: &ObligationId,
    expected: &PermissionExpectation,
) -> Result<(), PermissionFailure> {
    // A path this execution created is restored from its artifact before the program's effects
    // are replayed. Its workspace state at guard time is whatever the previous run left, not the
    // pre-state the obligation saw, so re-probing it would reject ordinary reuse (a create then
    // chmod, or a create then rename). Creation mode, umask and parent are still checked, and the
    // artifact restore establishes the final metadata.
    let owned = matches!(id.lifetime, Some(LifetimeId::Created { .. }));
    match expected {
        PermissionExpectation::InitialUmask { inherited, .. } => {
            let actual = self_umask().ok_or_else(|| {
                PermissionFailure::new(
                    "umask is unreadable",
                    format!("{inherited:03o}"),
                    "unreadable",
                )
            })?;
            if actual == *inherited {
                Ok(())
            } else {
                Err(PermissionFailure::new(
                    "inherited umask changed",
                    format!("{inherited:03o}"),
                    format!("{actual:03o}"),
                ))
            }
        }
        PermissionExpectation::UmaskChange { .. }
        | PermissionExpectation::CredentialDomain { .. }
        | PermissionExpectation::FilesystemContext { .. } => Ok(()),
        PermissionExpectation::Creation {
            umask: _,
            parent,
            destination,
            produced,
            transition,
            access,
            credential,
            flags,
            ..
        } => {
            check_credential(credential)?;
            // The creation mask is validated by the `ProcessUmask` guard, which replays the
            // initial mask and every recorded `umask(2)` in order and checks each creation
            // against the mask in force at that sequence. Comparing it to the supervisor's
            // *initial* mask here rejected every program that calls `umask(2)` itself.
            check_parent(&id.path, parent)?;
            if *produced == PathState::Other {
                return Err(PermissionFailure::new(
                    "creation has no recorded post-creation state",
                    "a probed created state",
                    "unrecorded",
                ));
            }
            // Three admissible destination states, and nothing else. The external class is the
            // pre-state the creating open observed: `O_CREAT|O_TRUNC` on an existing file leaves
            // its mode, owner and group untouched, so a destination of another class would
            // produce a different output. The produced class is the state this creation leaves,
            // as read from its own descriptor. The transition class is a later state the effect
            // stream independently established through recorded metadata operations (a creation
            // followed by `chmod`); it is admitted only when that chain is present, so the
            // artifact's metadata is never substituted for the creation's own observation.
            //
            // Equivalence with that repeat execution is enforced below, not assumed: the live
            // destination must be openable with the recorded access mode (an existing file the
            // caller cannot open fails with EACCES instead of being written), and it must not
            // carry set-user-ID/set-group-ID bits, which an unprivileged truncation clears.
            let actual = probe_path_state(&id.path);
            record_destination(&id.path, actual);
            let same_external_class = actual.same_permissions(destination);
            let same_produced = actual.same_permissions(produced);
            let same_transition = transition
                .as_ref()
                .is_some_and(|transition| actual.same_permissions(&transition.final_state));
            if !same_external_class && !same_produced && !same_transition {
                return Err(PermissionFailure::new(
                    "creation destination class changed",
                    format!(
                        "external {destination:?}, produced {produced:?} or transitioned {:?}",
                        transition
                            .as_ref()
                            .map(|transition| &transition.final_state)
                    ),
                    format!("{actual:?}"),
                ));
            }
            // An exclusive create cannot replace an existing entry, and a directory create fails
            // with `EEXIST`; a fresh execution would behave differently from the restore.
            let exclusive = flags & libc::O_EXCL != 0
                || flags & libc::O_DIRECTORY != 0
                || matches!(access, AccessMode::PathOnly);
            if exclusive && !matches!(actual, PathState::Absent) {
                return Err(PermissionFailure::new(
                    "exclusive creation destination is not absent",
                    "absent",
                    format!("{actual:?}"),
                ));
            }
            if let PathState::Regular { nlink, .. } = actual {
                if nlink != 1 {
                    return Err(PermissionFailure::new(
                        "creation destination has multiple hard links",
                        "one link",
                        format!("{nlink} links"),
                    ));
                }
            }
            if !actual.is_absent() {
                // Existing-open authorization: the recorded creation succeeds on this destination
                // only if the caller may open it with the recorded access mode. Without this, a
                // record whose creation was successful on an absent name is admitted when the
                // same name exists but the open would fail, and the restore serves an output the
                // program could not have produced.
                check_access(&actual, *access, "the creation destination")?;
                if path_mode(&actual).is_some_and(|mode| mode & 0o6000 != 0) {
                    return Err(PermissionFailure::new(
                        "creation destination carries set-user-ID or set-group-ID bits",
                        "no special mode bits",
                        format!("mode {:04o}", path_mode(&actual).unwrap_or(0)),
                    ));
                }
            }
            check_directory_access(parent)?;
            check_no_metadata_extensions(&id.path, "the creation destination")?;
            check_parent(&id.path, parent)
        }
        PermissionExpectation::ExistingWrite {
            prestate,
            parent,
            access,
            credential,
        } => {
            check_credential(credential)?;
            if !owned {
                check_path_state(&id.path, prestate)?;
                check_access(prestate, *access, "the destination")?;
            }
            check_parent(&id.path, parent)?;
            // An access ACL, capability, or immutable/append-only flag independently changes the
            // answer, and a changed one is a refusal rather than a mode approximation.
            check_no_metadata_extensions(&id.path, "the destination")
        }
        PermissionExpectation::Delete {
            target,
            parent,
            credential,
        } => {
            check_credential(credential)?;
            if !owned {
                check_path_state(&id.path, target)?;
                // An immutable target cannot be unlinked by a fresh execution.
                check_no_inode_restriction(&id.path, "the delete target")?;
            }
            check_parent(&id.path, parent)?;
            check_directory_access(parent)?;
            match target {
                PathState::Regular { uid, .. } => check_sticky(parent, *uid),
                _ => Ok(()),
            }
        }
        PermissionExpectation::Rename {
            source,
            source_path,
            source_parent,
            destination,
            destination_path,
            destination_parent,
            credential,
            internal_source,
        } => {
            check_credential(credential)?;
            if source_path == destination_path {
                return Err(PermissionFailure::new(
                    "rename source and destination are the same path",
                    "two distinct paths",
                    source_path.display().to_string(),
                ));
            }
            check_parent(source_path, source_parent)?;
            check_parent(destination_path, destination_parent)?;
            check_directory_access(source_parent)?;
            check_directory_access(destination_parent)?;
            let expected_internal = match id.lifetime {
                Some(LifetimeId::Created { sequence }) => Some(sequence),
                _ => None,
            };
            if *internal_source != expected_internal {
                return Err(PermissionFailure::new(
                    "internal rename source cannot be established",
                    "a creation anchor for a created source, none otherwise",
                    format!("recorded {internal_source:?} for lifetime {expected_internal:?}"),
                ));
            }
            let actual_source = probe_path_state(source_path);
            let actual_destination = probe_path_state(destination_path);
            // Both endpoints are inspected by this check, so both are recorded. A rename source
            // that becomes an output (a rename onto itself later in the record, or a deleted
            // source) then has the state its guard actually decided against.
            record_destination(source_path, actual_source);
            record_destination(destination_path, actual_destination);
            // Source side: a recorded external file must still carry the metadata the rename moves
            // (mode, owner, group, link count). Its inode may differ only when its bytes are the
            // same, which the ordinary content guard decides. A source this execution created is
            // re-created by the fresh execution, so its workspace state at reuse is not a
            // pre-state the rename observed; its authorization comes from that creation.
            if !owned {
                if !actual_source.same_permissions(source) {
                    return Err(PermissionFailure::new(
                        "rename source metadata changed",
                        format!("{source:?}"),
                        format!("{actual_source:?}"),
                    ));
                }
                check_no_metadata_extensions(source_path, "the rename source")?;
            } else {
                match actual_source {
                    PathState::Absent => {}
                    PathState::Regular { .. } | PathState::Directory { .. } => {}
                    _ => {
                        return Err(PermissionFailure::new(
                            "internal rename source is neither absent nor a file",
                            "absent or the created file",
                            format!("{actual_source:?}"),
                        ))
                    }
                }
            }
            // Destination side: either the recorded external destination class, or the metadata
            // the rename itself installs (the source's), which is what a repeat run and the
            // restore both leave behind. Anything else means a fresh rename would install a
            // different mode, owner or link count than the restore publishes.
            if !actual_destination.same_permissions(destination)
                && !actual_destination.same_permissions(source)
            {
                return Err(PermissionFailure::new(
                    "rename destination metadata changed",
                    format!("external {destination:?} or renamed {source:?}"),
                    format!("{actual_destination:?}"),
                ));
            }
            if let PathState::Regular { nlink, .. } = actual_destination {
                if nlink != 1 {
                    return Err(PermissionFailure::new(
                        "rename destination has multiple hard links",
                        "one link",
                        format!("{nlink} links"),
                    ));
                }
            }
            check_no_metadata_extensions(destination_path, "the rename destination")?;
            // Sticky-directory replacement authorization uses the owner the entry has *now*.
            // Comparing the recorded pre-state owner authorized a replacement of an entry that
            // has since become someone else's.
            if !actual_source.is_absent() {
                let Some(uid) = path_owner(&actual_source) else {
                    return Err(PermissionFailure::new(
                        "rename source is not a regular file or directory",
                        "a file or directory",
                        format!("{actual_source:?}"),
                    ));
                };
                check_sticky(source_parent, uid)?;
            }
            if let Some(uid) = path_owner(&actual_destination) {
                check_sticky(destination_parent, uid)?;
            }
            Ok(())
        }
        PermissionExpectation::Metadata {
            operation,
            requested,
            target,
            credential,
            outcome,
            observed: _,
        } => {
            check_credential(credential)?;
            // A metadata write that failed did not establish the requested state. The artifact may
            // still match the eventual metadata, but the recorded obligation would then describe
            // an operation that never happened, so a failed or uncaptured outcome is refused.
            if !outcome.succeeded() {
                return Err(PermissionFailure::new(
                    "metadata operation outcome is not a captured success",
                    "Succeeded",
                    format!("{outcome:?}"),
                ));
            }
            let actual = probe_path_state(&id.path);
            record_destination(&id.path, actual);
            if !same_identity(target, &actual) {
                return Err(PermissionFailure::new(
                    "metadata target changed",
                    format!("{target:?}"),
                    format!("{actual:?}"),
                ));
            }
            let credentials = self_credentials().ok_or_else(|| {
                PermissionFailure::new(
                    "supervisor credentials are unreadable",
                    "credential set",
                    "unreadable",
                )
            })?;
            let (PathState::Regular { uid, gid, .. } | PathState::Directory { uid, gid, .. }) =
                target
            else {
                return Ok(());
            };
            if credentials.euid != *uid && credentials.cap_eff & CAP_FOWNER == 0 {
                return Err(PermissionFailure::new(
                    "metadata target is not owned by the caller",
                    format!("owner {uid}"),
                    format!("euid {}", credentials.euid),
                ));
            }
            if *operation == MetadataOperation::ChownGid
                && *requested != u32::MAX
                && !credentials.in_group(*requested)
            {
                return Err(PermissionFailure::new(
                    "chown target group is not a member group",
                    format!("member of {requested}"),
                    format!("euid {}", credentials.euid),
                ));
            }
            if *operation == MetadataOperation::Chmod
                && *requested & 0o2000 != 0
                && !credentials.in_group(*gid)
                && credentials.cap_eff & CAP_FSETID == 0
            {
                return Err(PermissionFailure::new(
                    "set-group-ID chmod needs group membership or CAP_FSETID",
                    "member of the file's group",
                    format!("group {gid}"),
                ));
            }
            Ok(())
        }
    }
}

/// Replay every process's mask from the guarded initial value and require every recorded change
/// and creation to follow from it.
pub fn validate_process_umask(
    expectations: &[UmaskExpectation],
    changes: &[UmaskChangeRecord],
    creations: &[UmaskCreation],
) -> Result<(), PermissionFailure> {
    let Some(current) = self_umask() else {
        return Err(PermissionFailure::new(
            "supervisor umask is unreadable",
            "a readable initial mask",
            "unreadable",
        ));
    };
    let mut seen = std::collections::BTreeSet::new();
    for expectation in expectations {
        if !seen.insert((expectation.process.pid, expectation.process.start_time)) {
            return Err(PermissionFailure::new(
                "duplicate initial-umask expectation",
                "one expectation per process identity",
                format!("pid {}", expectation.process.pid),
            ));
        }
    }
    if expectations
        .iter()
        .filter(|expectation| expectation.parent.is_none())
        .count()
        != 1
    {
        return Err(PermissionFailure::new(
            "no unique root umask expectation",
            "exactly one root process expectation",
            format!(
                "{} root expectations",
                expectations
                    .iter()
                    .filter(|expectation| expectation.parent.is_none())
                    .count()
            ),
        ));
    }
    let Some(root) = expectations
        .iter()
        .find(|expectation| expectation.parent.is_none())
    else {
        return Err(PermissionFailure::new(
            "no root umask expectation",
            "one root process expectation",
            "none",
        ));
    };
    if expectations
        .iter()
        .any(|expectation| expectation.parent.is_some() && expectation.fork_sequence.is_none())
    {
        return Err(PermissionFailure::new(
            "child umask expectation has no forking sequence",
            "a forking anchor per child",
            "unrecorded",
        ));
    }
    if current != root.inherited {
        return Err(PermissionFailure::new(
            "inherited umask changed",
            format!("{:03o}", root.inherited),
            format!("{current:03o}"),
        ));
    }
    let key = |process: &ProcessIdentity| (process.pid, process.start_time);
    let mut replayed = BTreeMap::new();
    replayed.insert(key(&root.process), root.inherited);
    // Children inherit the parent's mask as it stands at the forking event.
    for expectation in expectations.iter().filter(|item| item.parent.is_some()) {
        let parent = expectation
            .parent
            .as_ref()
            .and_then(|parent| replayed.get(&key(parent)).copied());
        let Some(parent_inherited) = parent else {
            return Err(PermissionFailure::new(
                "child umask has no replayed parent",
                "a known parent expectation",
                format!("pid {}", expectation.process.pid),
            ));
        };
        let mut mask = parent_inherited;
        for change in changes.iter().filter(|change| {
            key(&change.process) == key(expectation.parent.as_ref().expect("parent checked above"))
                && Some(change.sequence) <= expectation.fork_sequence
        }) {
            if change.previous != mask {
                return Err(PermissionFailure::new(
                    "umask change sequence disagrees with the replayed mask",
                    format!("{:03o}", mask),
                    format!("{:03o}", change.previous),
                ));
            }
            mask = change.set;
        }
        if expectation.inherited != mask {
            return Err(PermissionFailure::new(
                "child inherited a different mask than the parent at the forking event",
                format!("{:03o}", mask),
                format!("{:03o}", expectation.inherited),
            ));
        }
        replayed.insert(key(&expectation.process), expectation.inherited);
    }
    let mut masks: BTreeMap<(u32, u64), u32> = replayed.clone();
    let mut ordered = changes.to_vec();
    ordered.sort_by_key(|change| change.sequence);
    for change in &ordered {
        let Some(mask) = masks.get_mut(&key(&change.process)) else {
            return Err(PermissionFailure::new(
                "umask change belongs to an unknown process",
                "a recorded process",
                format!("pid {}", change.process.pid),
            ));
        };
        if change.previous != *mask {
            return Err(PermissionFailure::new(
                "umask change previous value disagrees with the replay",
                format!("{:03o}", mask),
                format!("{:03o}", change.previous),
            ));
        }
        *mask = change.set;
    }
    for creation in creations {
        let Some(mask) = masks.get(&key(&creation.process)) else {
            return Err(PermissionFailure::new(
                "creation belongs to an unknown process",
                "a recorded process",
                format!("pid {}", creation.process.pid),
            ));
        };
        if *mask != creation.mask {
            return Err(PermissionFailure::new(
                "creation mask disagrees with the replayed mask",
                format!("{:03o}", creation.mask),
                format!("{mask:03o}"),
            ));
        }
    }
    Ok(())
}

pub fn validate_credential_domain(expected: &CredentialDomain) -> Result<(), PermissionFailure> {
    let actual = credential_domain_self().ok_or_else(|| {
        PermissionFailure::new(
            "credential domain is unreadable",
            format!("{expected:?}"),
            "unreadable",
        )
    })?;
    if &actual == expected {
        Ok(())
    } else {
        Err(PermissionFailure::new(
            "credential domain changed",
            format!("{expected:?}"),
            format!("{actual:?}"),
        ))
    }
}

/// Supported `statfs(2)` types for the first patch: ext-family, XFS, btrfs and tmpfs.
const SUPPORTED_FS_TYPES: [i64; 4] = [
    0xEF53,      // ext2/ext3/ext4
    0x5846_5342, // XFS
    0x9123_683E, // btrfs
    0x0102_1994, // tmpfs
];

/// Optional `mountinfo` fields whose semantics are understood and do not change permission or
/// resolution semantics. Any other optional field is refused rather than ignored: a field this
/// build does not model could describe a mount whose permission behaviour differs from the one
/// the record assumes.
///
/// There is deliberately no id-mapping field here. `mountinfo` has none (an id-mapped mount is an
/// ordinary-looking bind mount of the same superblock), so accepting an `idmapped` token would be
/// reading a field the kernel never writes and calling the result a detection.
fn supported_optional_field(field: &str) -> bool {
    field == "unbindable"
        || field.starts_with("shared:")
        || field.starts_with("master:")
        || field.starts_with("propagate_from:")
}

/// The kernel mount id of the mount that contains `path`.
///
/// `st_dev` and `f_fsid` identify the *superblock*; two mounts of one superblock (a same-device
/// bind mount) share both, so neither can distinguish them. The mount id does. It is read twice,
/// from independent descriptors: a disagreement (a concurrent mount change) or any malformed
/// `fdinfo` is unresolved, and an unresolved mount id is a refusal.
fn mount_id_of(path: &Path) -> Result<u64, String> {
    use std::os::unix::fs::OpenOptionsExt;
    let mut probes = Vec::with_capacity(2);
    for _ in 0..2 {
        let file = fs::OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_PATH)
            .open(path)
            .map_err(|error| format!("mount probe cannot open {}: {error}", path.display()))?;
        // SAFETY: the descriptor is owned by `file` and valid for the read below.
        let info = fs::read_to_string(format!("/proc/self/fdinfo/{}", file.as_raw_fd()))
            .map_err(|error| format!("mount descriptor info is unreadable: {error}"))?;
        let mut ids = info
            .lines()
            .filter_map(|line| line.strip_prefix("mnt_id:"))
            .map(|value| value.trim().parse::<u64>());
        let Some(id) = ids.next() else {
            return Err("the mount descriptor reports no mount id".into());
        };
        let id = id.map_err(|_| "the mount id is malformed".to_owned())?;
        if ids.next().is_some() {
            return Err("the mount descriptor reports more than one mount id".into());
        }
        probes.push(id);
    }
    if probes[0] != probes[1] {
        return Err(format!(
            "the mount id changed between probes ({} then {})",
            probes[0], probes[1]
        ));
    }
    if probes[0] == 0 {
        return Err("the kernel reported mount id 0".into());
    }
    Ok(probes[0])
}

/// The result bits of `statmount(2)` that report a mount's id-mapping. The kernel raises them
/// exactly when the mount has one, even when none of the individual mappings can be resolved in
/// the caller's user namespace.
const STATMOUNT_MNT_UIDMAP: u64 = 0x0000_2000;
const STATMOUNT_MNT_GIDMAP: u64 = 0x0000_4000;
const STATMOUNT_MNT_BASIC: u64 = 0x0000_0002;
const STATMOUNT_SB_BASIC: u64 = 0x0000_0001;
const STATMOUNT_SUPPORTED_MASK: u64 = 0x0000_1000;
/// `statx(2)` request bit for the unique mount id. `statmount(2)` takes unique ids; `fdinfo` and
/// `/proc/self/mountinfo` report the reused ones, which is why both are read.
const STATX_MNT_ID_UNIQUE: u32 = 0x0000_4000;
/// `statmount(2)` on the 64-bit architectures whose syscall table is `asm-generic`.
const SYS_STATMOUNT: libc::c_long = 457;
const MNT_ID_REQ_SIZE_VER0: u32 = 24;

/// `struct mnt_id_req` (`linux/mount.h`), version 0.
#[repr(C)]
struct MountIdRequest {
    size: u32,
    spare: u32,
    mnt_id: u64,
    param: u64,
    mnt_ns_id: u64,
}

/// The fixed part of `struct statmount` (`linux/mount.h`). The trailing string area is not read:
/// the id-mapping answer is the result mask, which the kernel raises even when no mapping is
/// visible from this user namespace.
#[repr(C)]
struct Statmount {
    size: u32,
    mnt_opts: u32,
    mask: u64,
    sb_dev_major: u32,
    sb_dev_minor: u32,
    sb_magic: u64,
    sb_flags: u32,
    fs_type: u32,
    mnt_id: u64,
    mnt_parent_id: u64,
    mnt_id_old: u32,
    mnt_parent_id_old: u32,
    mnt_attr: u64,
    mnt_propagation: u64,
    mnt_peer_group: u64,
    mnt_master: u64,
    propagate_from: u64,
    mnt_root: u32,
    mnt_point: u32,
    mnt_ns_id: u64,
    fs_subtype: u32,
    sb_source: u32,
    opt_num: u32,
    opt_array: u32,
    opt_sec_num: u32,
    opt_sec_array: u32,
    supported_mask: u64,
    mnt_uidmap_num: u32,
    mnt_uidmap: u32,
    mnt_gidmap_num: u32,
    mnt_gidmap: u32,
    spare2: [u64; 43],
}

/// The statmount answer plus the string area after its fixed part. The uid/gid mappings are string
/// fields, so a buffer of exactly the fixed size is rejected with `EOVERFLOW` even when the mount
/// has no mapping to report.
#[repr(C)]
struct StatmountBuffer {
    fixed: Statmount,
    strings: [u8; 4096],
}

/// The unique mount id of the mount that contains `path`, from `statx(2)`.
fn unique_mount_id(path: &Path) -> Result<u64, String> {
    let c_path = CString::new(path.as_os_str().as_bytes())
        .map_err(|_| "path contains a NUL byte".to_owned())?;
    let mut stats: libc::statx = unsafe { std::mem::zeroed() };
    if unsafe {
        libc::statx(
            libc::AT_FDCWD,
            c_path.as_ptr(),
            0,
            STATX_MNT_ID_UNIQUE,
            &mut stats,
        )
    } != 0
    {
        return Err(format!(
            "the unique mount id is unreadable: {}",
            std::io::Error::last_os_error()
        ));
    }
    if stats.stx_mask & STATX_MNT_ID_UNIQUE == 0 {
        return Err("the kernel does not report a unique mount id".into());
    }
    Ok(stats.stx_mnt_id)
}

/// Whether the mount translates ids, from `statmount(2)`.
///
/// This is a detection, not an assumption: the kernel sets `STATMOUNT_MNT_UIDMAP` and
/// `STATMOUNT_MNT_GIDMAP` in the result mask exactly when the mount carries an id-mapping, and
/// `STATMOUNT_SUPPORTED_MASK` says whether this kernel can answer at all. A kernel that cannot
/// (before 6.15, or a refused syscall) yields `Unverified`, which admission refuses: an unasked
/// question is not evidence the mount is un-mapped. The answer is cross-checked against the two
/// identities already in hand, so a response for a different mount is unresolved rather than
/// trusted.
fn mount_idmap(unique_id: u64, mount_id: u64, dev: u64) -> Result<MountIdMapping, String> {
    let request = MountIdRequest {
        size: MNT_ID_REQ_SIZE_VER0,
        spare: 0,
        mnt_id: unique_id,
        param: STATMOUNT_MNT_UIDMAP
            | STATMOUNT_MNT_GIDMAP
            | STATMOUNT_MNT_BASIC
            | STATMOUNT_SB_BASIC
            | STATMOUNT_SUPPORTED_MASK,
        mnt_ns_id: 0,
    };
    // SAFETY: every field is an integer and all-zero is a valid initial state for the buffer the
    // kernel writes into.
    let mut buffer: StatmountBuffer = unsafe { std::mem::zeroed() };
    // SAFETY: both pointers name live, correctly sized, initialized storage for the duration of
    // the call, and the kernel only writes into the buffer.
    let result = unsafe {
        libc::syscall(
            SYS_STATMOUNT,
            &request as *const MountIdRequest,
            &mut buffer as *mut StatmountBuffer,
            std::mem::size_of::<StatmountBuffer>(),
            0_u32,
        )
    };
    if result < 0 {
        return Err(format!(
            "the mount's id-mapping cannot be read: {}",
            std::io::Error::last_os_error()
        ));
    }
    let buffer = &buffer.fixed;
    if buffer.supported_mask & (STATMOUNT_MNT_UIDMAP | STATMOUNT_MNT_GIDMAP)
        != (STATMOUNT_MNT_UIDMAP | STATMOUNT_MNT_GIDMAP)
    {
        return Err("this kernel does not report mount id mappings".into());
    }
    if buffer.mnt_id != unique_id || u64::from(buffer.mnt_id_old) != mount_id {
        return Err(format!(
            "the mount status names mount {} (previously {}) but the path reports {unique_id} ({mount_id})",
            buffer.mnt_id, buffer.mnt_id_old
        ));
    }
    if (buffer.sb_dev_major, buffer.sb_dev_minor) != (libc::major(dev), libc::minor(dev)) {
        return Err(format!(
            "the mount status names device {}:{} but the path reports {}:{}",
            buffer.sb_dev_major,
            buffer.sb_dev_minor,
            libc::major(dev),
            libc::minor(dev)
        ));
    }
    Ok(
        if buffer.mask & (STATMOUNT_MNT_UIDMAP | STATMOUNT_MNT_GIDMAP) != 0 {
            MountIdMapping::Present
        } else {
            MountIdMapping::Absent
        },
    )
}

/// The configuration of one mount, requiring exactly one matching, fully understood entry whose
/// recorded `st_dev` agrees with the device that answered.
fn mount_configuration(mount_id: u64, dev: u64) -> Result<bool, String> {
    let mountinfo = fs::read_to_string("/proc/self/mountinfo")
        .map_err(|error| format!("mountinfo is unreadable: {error}"))?;
    let mut matches = 0_usize;
    let mut configuration = None;
    for line in mountinfo.lines() {
        let fields: Vec<&str> = line.split_whitespace().collect();
        if fields.len() < 7 {
            continue;
        }
        let Ok(id) = fields[0].parse::<u64>() else {
            continue;
        };
        if id != mount_id {
            continue;
        }
        matches += 1;
        let separator = fields
            .iter()
            .position(|field| *field == "-")
            .ok_or_else(|| "a mountinfo entry has no separator".to_owned())?;
        if separator < 6 || separator + 4 != fields.len() {
            return Err("a mountinfo entry has an unexpected field count".into());
        }
        // Field 2 is `major:minor` of the mounted filesystem; the device that answered the probe
        // must be that filesystem, or the entry is not describing this path.
        let (dev_major, dev_minor) = (libc::major(dev), libc::minor(dev));
        if fields[2] != format!("{dev_major}:{dev_minor}") {
            return Err(format!(
                "the mount entry names device {} but the path reports {dev_major}:{dev_minor}",
                fields[2]
            ));
        }
        let optional = &fields[6..separator];
        for field in optional {
            if !supported_optional_field(field) {
                return Err(format!(
                    "the mount carries an unmodelled optional field {field:?}"
                ));
            }
        }
        // After the mount id: parent, major:minor, root, mount point, mount options, then the
        // optional fields, then `-`, filesystem type, source and superblock options.
        let read_only = fields[5].split(',').any(|option| option == "ro")
            || fields[separator + 3]
                .split(',')
                .any(|option| option == "ro");
        configuration = Some(read_only);
    }
    match (matches, configuration) {
        (1, Some(read_only)) => Ok(read_only),
        (0, _) => Err(format!("mount id {mount_id} does not appear in mountinfo")),
        _ => Err(format!("mount id {mount_id} is ambiguous in mountinfo")),
    }
}

/// Filesystem and mount identity for `path`.
///
/// The parent is used only for a *confirmed absent* destination, where the entry will be created
/// on the parent's filesystem. An existing destination is probed directly: it may be a bind mount
/// or an id-mapped mount with different permission semantics even though `statfs` and `st_dev`
/// agree with the parent. An unresolved destination is a refusal, never a parent guess.
pub fn filesystem_identity(path: &Path) -> Result<FilesystemIdentity, String> {
    let probe = match probe_path_state(path) {
        PathState::Absent => path
            .parent()
            .filter(|parent| !parent.as_os_str().is_empty())
            .ok_or_else(|| format!("{} has no parent to probe", path.display()))?,
        PathState::Other => {
            return Err(format!(
                "{} is not a regular file or directory",
                path.display()
            ))
        }
        _ => path,
    };
    let mut identity = filesystem_identity_of(probe)?;
    // The identity is compared whole, and `path` is only the rule's location: normalize it so a
    // parent fallback does not look like a changed filesystem. The mount fields describe the
    // probe that actually answered.
    identity.path = path.to_path_buf();
    Ok(identity)
}

fn filesystem_identity_of(path: &Path) -> Result<FilesystemIdentity, String> {
    let c_path = CString::new(path.as_os_str().as_bytes())
        .map_err(|_| "path contains a NUL byte".to_owned())?;
    let mut stats: libc::statfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::statfs(c_path.as_ptr(), &mut stats) } != 0 {
        return Err(format!(
            "statfs failed: {}",
            std::io::Error::last_os_error()
        ));
    }
    let dev = fs::metadata(path)
        .map_err(|error| format!("the probed path is unreadable: {error}"))?
        .dev();
    // `fsid_t` is `[i32; 2]`; its fields are private, so read the two words as one value.
    let fsid: u64 = unsafe { std::mem::transmute_copy(&stats.f_fsid) };
    let mount_id = mount_id_of(path)?;
    let read_only = mount_configuration(mount_id, dev)?;
    let idmap = mount_idmap(unique_mount_id(path)?, mount_id, dev)?;
    Ok(FilesystemIdentity {
        f_type: stats.f_type,
        fsid,
        dev,
        mount_id,
        read_only,
        idmap,
        path: path.to_path_buf(),
    })
}

pub fn supported_filesystem(identity: &FilesystemIdentity) -> bool {
    SUPPORTED_FS_TYPES.contains(&identity.f_type)
}

pub fn validate_filesystem(expected: &[FilesystemIdentity]) -> Result<(), PermissionFailure> {
    for recorded in expected {
        if !supported_filesystem(recorded) {
            return Err(PermissionFailure::new(
                "filesystem type is outside the supported allowlist",
                "ext/xfs/btrfs/tmpfs",
                format!("f_type {:#x}", recorded.f_type),
            ));
        }
        // A pre-Revision-2 record has no mount id and cannot be trusted to identify the mount.
        if recorded.mount_id == 0 {
            return Err(PermissionFailure::new(
                "filesystem identity carries no mount id",
                "a kernel mount id",
                "unrecorded",
            ));
        }
        // Only a positive "this mount has no id-mapping" answer is admissible. `Present` is
        // refused because the permission calculus here is stated in the caller's own ids, and
        // `Unverified` is refused because a mount whose id-mapping could not be read is not known
        // to be un-mapped.
        if recorded.idmap != MountIdMapping::Absent {
            return Err(PermissionFailure::new(
                "output mount is not a verified un-mapped mount",
                "a mount without an id-mapping",
                match recorded.idmap {
                    MountIdMapping::Present => "idmapped",
                    MountIdMapping::Unverified | MountIdMapping::Absent => "unverified",
                },
            ));
        }
        if recorded.read_only {
            return Err(PermissionFailure::new(
                "output mount was read-only",
                "a writable mount",
                "read-only",
            ));
        }
        let actual = match filesystem_identity(&recorded.path) {
            Ok(actual) => actual,
            Err(detail) => {
                return Err(PermissionFailure::new(
                    "filesystem identity is unresolved",
                    format!("{recorded:?}"),
                    detail,
                ))
            }
        };
        if actual.mount_id == 0 || actual.idmap != MountIdMapping::Absent || actual.read_only {
            return Err(PermissionFailure::new(
                "filesystem mount is not a supported writable mount",
                format!("{recorded:?}"),
                format!("{actual:?}"),
            ));
        }
        if &actual != recorded {
            return Err(PermissionFailure::new(
                "filesystem or mount identity changed",
                format!("{recorded:?}"),
                format!("{actual:?}"),
            ));
        }
    }
    Ok(())
}

/// Build the guard list for an admitted manifest, in the validation order of design §5.7.
pub fn compile(manifest: &ObligationManifest) -> Vec<crate::Guard> {
    use crate::Guard;
    let mut guards = Vec::new();
    if let Some(entry) = manifest
        .entries
        .iter()
        .find(|entry| entry.id.operation == ObligationKind::CredentialDomain)
    {
        if let PermissionExpectation::CredentialDomain { domain } = &entry.expectation {
            guards.push(Guard::CredentialDomain {
                expected: domain.clone(),
            });
        }
    }
    let mut expectations = Vec::new();
    let mut changes = Vec::new();
    let mut creations = Vec::new();
    for entry in &manifest.entries {
        match &entry.expectation {
            PermissionExpectation::InitialUmask {
                inherited,
                parent,
                fork_sequence,
            } => {
                expectations.push(UmaskExpectation {
                    process: entry.id.process,
                    inherited: *inherited,
                    parent: *parent,
                    fork_sequence: *fork_sequence,
                });
            }
            PermissionExpectation::UmaskChange { previous, set } => {
                changes.push(UmaskChangeRecord {
                    process: entry.id.process,
                    sequence: entry.id.effect_sequence,
                    previous: *previous,
                    set: *set,
                });
            }
            PermissionExpectation::Creation { umask, .. } => {
                creations.push(UmaskCreation {
                    process: entry.id.process,
                    sequence: entry.id.effect_sequence,
                    mask: *umask,
                });
            }
            _ => {}
        }
    }
    if !expectations.is_empty() || !changes.is_empty() || !creations.is_empty() {
        guards.push(Guard::ProcessUmask {
            expectations,
            changes,
            creations,
        });
    }
    let filesystems: Vec<FilesystemIdentity> = manifest
        .entries
        .iter()
        .filter_map(|entry| match &entry.expectation {
            PermissionExpectation::FilesystemContext { identity } => Some(identity.clone()),
            _ => None,
        })
        .collect();
    if !filesystems.is_empty() {
        guards.push(Guard::FilesystemContext {
            expected: filesystems,
        });
    }
    for entry in &manifest.entries {
        if entry.id.operation.is_file_occurrence() {
            guards.push(Guard::Permission {
                id: entry.id.clone(),
                expected: entry.expectation.clone(),
            });
        }
    }
    guards
}

/// Artifact anchors must name an occurrence that exists in the manifest.
pub fn anchor_present(manifest: &ObligationManifest, origin: &ObligationId) -> bool {
    manifest.entries.iter().any(|entry| &entry.id == origin)
}

/// Manifest identities must be unique.
pub fn unique_ids(manifest: &ObligationManifest) -> bool {
    let mut ids = manifest.ids();
    let before = ids.len();
    ids.sort();
    ids.dedup();
    ids.len() == before
}

/// A lifetime is anchored to either an external observation or a creation occurrence.
pub fn lifetime_anchored(lifetime: &LifetimeId, manifest: &ObligationManifest) -> bool {
    match lifetime {
        LifetimeId::Created { sequence } => manifest.entries.iter().any(|entry| {
            entry.id.effect_sequence == *sequence && entry.id.operation == ObligationKind::Create
        }),
        LifetimeId::External {
            dev: _,
            ino: _,
            first_sequence,
        } => manifest
            .entries
            .iter()
            .any(|entry| entry.id.effect_sequence == *first_sequence),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mode_default_class_matches_ordinary_semantics() {
        let credentials = Credentials {
            euid: 1000,
            egid: 1000,
            groups: [0; 64],
            group_count: 0,
            cap_eff: 0,
        };
        let state = PathState::Regular {
            dev: 1,
            ino: 2,
            mode: 0o640,
            uid: 1000,
            gid: 1000,
            nlink: 1,
        };
        assert!(mode_permits(&state, &credentials, true, true, false));
        let other = PathState::Regular {
            dev: 1,
            ino: 2,
            mode: 0o222,
            uid: 1000,
            gid: 1000,
            nlink: 1,
        };
        assert!(mode_permits(&other, &credentials, false, true, false));
        assert!(!mode_permits(&other, &credentials, true, true, false));
    }

    fn create_id(path: &Path) -> ObligationId {
        ObligationId {
            effect_sequence: 1,
            process: ProcessIdentity {
                pid: 1,
                start_time: 0,
            },
            lifetime: None,
            operation: ObligationKind::Create,
            path: path.to_path_buf(),
        }
    }

    #[test]
    fn a_changed_inherited_mask_is_rejected_by_the_umask_guard() {
        let current = self_umask().unwrap();
        let process = ProcessIdentity {
            pid: 1,
            start_time: 0,
        };
        let matching = UmaskExpectation {
            process,
            inherited: current,
            parent: None,
            fork_sequence: None,
        };
        assert!(validate_process_umask(&[matching], &[], &[]).is_ok());
        let mismatched = UmaskExpectation {
            process,
            inherited: current ^ 0o077,
            parent: None,
            fork_sequence: None,
        };
        assert!(validate_process_umask(&[mismatched], &[], &[]).is_err());
    }

    #[test]
    fn existing_write_rejects_a_changed_mode() {
        use std::os::unix::fs::PermissionsExt;
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("out.bin");
        std::fs::write(&path, b"previous").unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o644)).unwrap();
        let prestate = probe_path_state(&path);
        let parent = probe_parent(&path).unwrap();
        let id = ObligationId {
            effect_sequence: 2,
            process: ProcessIdentity {
                pid: 1,
                start_time: 0,
            },
            lifetime: None,
            operation: ObligationKind::ExistingWrite,
            path: path.clone(),
        };
        let expectation = PermissionExpectation::ExistingWrite {
            prestate,
            parent,
            access: AccessMode::Write,
            credential: credential_identity(0).unwrap(),
        };
        assert!(validate_permission(&id, &expectation).is_ok());
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
        assert!(validate_permission(&id, &expectation).is_err());
    }

    #[test]
    fn full_mode_is_not_a_permission_mask() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("out.txt");
        std::fs::write(&path, b"x").unwrap();
        let state = probe_path_state(&path);
        match state {
            PathState::Regular { mode, .. } => assert_eq!(mode, 0o644),
            other => panic!("unexpected state {other:?}"),
        }
    }

    #[test]
    fn creation_requires_the_exact_external_destination_class() {
        use std::os::unix::fs::PermissionsExt;
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("out.bin");
        std::fs::write(&path, b"previous").unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
        let produced = PathState::Regular {
            dev: 0,
            ino: 0,
            mode: 0o644,
            uid: unsafe { libc::geteuid() },
            gid: unsafe { libc::getegid() },
            nlink: 1,
        };
        let id = create_id(&path);
        let expectation = PermissionExpectation::Creation {
            umask: 0o022,
            requested_mode: 0o666,
            flags: libc::O_CREAT | libc::O_TRUNC | libc::O_WRONLY,
            parent: probe_parent(&path).unwrap(),
            destination: PathState::Absent,
            produced,
            transition: None,
            access: AccessMode::Write,
            credential: credential_identity(0).unwrap(),
        };
        // Absent at recording, an existing 0600 file at reuse: a truncating create would keep
        // 0600 while the restore publishes 0644. This is the review's counterexample.
        assert!(validate_permission(&id, &expectation).is_err());
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o644)).unwrap();
        assert!(validate_permission(&id, &expectation).is_ok());
        // An exclusive create cannot replace any existing entry.
        std::fs::remove_file(&path).unwrap();
        let exclusive = PermissionExpectation::Creation {
            umask: 0o022,
            requested_mode: 0o666,
            flags: libc::O_CREAT | libc::O_EXCL | libc::O_WRONLY,
            parent: probe_parent(&path).unwrap(),
            destination: PathState::Absent,
            produced,
            transition: None,
            access: AccessMode::Write,
            credential: credential_identity(0).unwrap(),
        };
        assert!(validate_permission(&id, &exclusive).is_ok());
        std::fs::write(&path, b"previous").unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o644)).unwrap();
        assert!(validate_permission(&id, &exclusive).is_err());
    }

    #[test]
    fn a_creation_destination_that_the_recorded_access_cannot_open_is_refused() {
        use std::os::unix::fs::PermissionsExt;
        // The review's equivalence question: the recorded run created the file, so the destination
        // was absent and the creation succeeded. At reuse the same name exists with the metadata
        // the restore publishes; a repeat `O_WRONLY|O_CREAT|O_TRUNC` would fail with EACCES, so
        // admitting it would serve an output the program could not have produced.
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("out.bin");
        std::fs::write(&path, b"payload").unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o444)).unwrap();
        let produced = probe_path_state(&path);
        let id = create_id(&path);
        let expectation = PermissionExpectation::Creation {
            umask: 0o022,
            requested_mode: 0o666,
            flags: libc::O_CREAT | libc::O_TRUNC | libc::O_WRONLY,
            parent: probe_parent(&path).unwrap(),
            destination: PathState::Absent,
            produced,
            transition: None,
            access: AccessMode::Write,
            credential: credential_identity(0).unwrap(),
        };
        assert!(
            validate_permission(&id, &expectation).is_err(),
            "a destination the recorded open could not write must be refused"
        );
        // A writable destination of the produced class is the repeat execution this guard admits.
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o644)).unwrap();
        let produced = probe_path_state(&path);
        let admissible = PermissionExpectation::Creation {
            umask: 0o022,
            requested_mode: 0o666,
            flags: libc::O_CREAT | libc::O_TRUNC | libc::O_WRONLY,
            parent: probe_parent(&path).unwrap(),
            destination: PathState::Absent,
            produced,
            transition: None,
            access: AccessMode::Write,
            credential: credential_identity(0).unwrap(),
        };
        assert!(validate_permission(&id, &admissible).is_ok());
    }

    #[test]
    fn sticky_authorization_uses_the_actual_entry_owner() {
        let credentials = self_credentials().unwrap();
        if credentials.cap_eff & CAP_FOWNER != 0 {
            // A privileged caller bypasses the check entirely; the unprivileged rule is what the
            // guard enforces here.
            assert!(check_sticky(&own_sticky(credentials.euid), 0).is_ok());
            return;
        }
        // The sticky directory belongs to someone else, so only the entry's own owner authorizes.
        let foreign_directory = ParentContext {
            uid: credentials.euid.wrapping_add(1),
            ..own_sticky(credentials.euid)
        };
        assert!(check_sticky(&foreign_directory, credentials.euid).is_ok());
        // An entry that belongs to someone else does not, even when the recorded pre-state owner
        // was this process. This is the check a recorded-owner comparison skipped.
        assert!(check_sticky(&foreign_directory, credentials.euid.wrapping_add(1)).is_err());
        // A directory the caller owns authorizes replacement of any entry in it.
        assert!(check_sticky(&own_sticky(credentials.euid), 0).is_ok());
    }

    fn own_sticky(euid: u32) -> ParentContext {
        ParentContext {
            dev: 1,
            ino: 2,
            uid: euid,
            gid: 0,
            mode: 0o1777,
            setgid: false,
            sticky: true,
            default_acl: false,
            access_acl: false,
            immutable: false,
            append_only: false,
        }
    }

    #[test]
    fn a_metadata_operation_without_a_captured_success_is_refused() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("out.bin");
        std::fs::write(&path, b"payload").unwrap();
        let target = probe_path_state(&path);
        let id = ObligationId {
            effect_sequence: 4,
            process: ProcessIdentity {
                pid: 1,
                start_time: 0,
            },
            lifetime: None,
            operation: ObligationKind::Metadata,
            path: path.clone(),
        };
        for (outcome, expected) in [
            (tracejit_effects::MetadataOutcome::Succeeded, true),
            (
                tracejit_effects::MetadataOutcome::Failed { errno: libc::EPERM },
                false,
            ),
            (tracejit_effects::MetadataOutcome::Unrecorded, false),
        ] {
            let expectation = PermissionExpectation::Metadata {
                operation: tracejit_effects::MetadataOperation::Chmod,
                requested: 0o600,
                target,
                credential: credential_identity(0).unwrap(),
                outcome,
                observed: target,
            };
            assert_eq!(
                validate_permission(&id, &expectation).is_ok(),
                expected,
                "{outcome:?}"
            );
        }
    }

    /// The live-mount tests need a temporary filesystem that the allowlist supports and a kernel
    /// that reports mount id mappings. Where either is absent the guard already refuses the
    /// mount, which is the documented fail-closed contract, so the positive probe has nothing to
    /// assert and reports a skip instead of a failure.
    fn live_mount_identity(directory: &Path) -> Option<FilesystemIdentity> {
        match filesystem_identity(directory) {
            Ok(identity) if supported_filesystem(&identity) => Some(identity),
            Ok(_) => {
                eprintln!("SKIP: the host's temporary filesystem is outside the allowlist");
                None
            }
            Err(error) => {
                assert!(
                    error.contains("does not report mount id mappings"),
                    "the live mount is resolvable: {error}"
                );
                eprintln!("SKIP: the live mount does not report a mount id mapping");
                None
            }
        }
    }

    #[test]
    fn the_live_filesystem_identity_is_a_supported_writable_mount() {
        let directory = tempfile::tempdir().unwrap();
        let Some(identity) = live_mount_identity(directory.path()) else {
            return;
        };
        assert_ne!(identity.mount_id, 0);
        // The test filesystem is a plain mount, and the answer is a positive probe result rather
        // than a default: `statmount(2)` reported no uid or gid mapping.
        assert_eq!(identity.idmap, MountIdMapping::Absent);
        assert!(!identity.read_only);
        assert!(supported_filesystem(&identity));
        // An unknown optional mountinfo field is unsupported rather than ignored.
        assert!(!supported_optional_field("future_flag"));
        assert!(supported_optional_field("shared:42"));
        // `mountinfo` never describes an id-mapping, so a record claiming such a token proves
        // nothing about the mount and is refused as unmodelled.
        assert!(!supported_optional_field("idmapped"));
    }

    /// A mount whose id-mapping is present, or whose id-mapping could not be read, is refused. The
    /// permission calculus in this patch is stated in the caller's ids, and "we did not ask" is
    /// not "there is none".
    #[test]
    fn a_mount_without_a_verified_absence_of_an_id_mapping_is_refused() {
        let directory = tempfile::tempdir().unwrap();
        // The refusal is decided on the recorded identity, before the mount is re-probed, so it
        // holds on every kernel, including one that cannot report a mount id mapping.
        let recorded = FilesystemIdentity {
            f_type: 0xef53,
            fsid: 1,
            dev: 1,
            mount_id: 1,
            read_only: false,
            idmap: MountIdMapping::Absent,
            path: directory.path().join("out.bin"),
        };
        for mapping in [MountIdMapping::Present, MountIdMapping::Unverified] {
            let mut refused = recorded.clone();
            refused.idmap = mapping;
            assert!(
                validate_filesystem(std::slice::from_ref(&refused)).is_err(),
                "{mapping:?}"
            );
        }
        // The positive baseline needs a live mount whose mapping the kernel reports.
        let Some(live) = live_mount_identity(directory.path()) else {
            return;
        };
        assert!(validate_filesystem(std::slice::from_ref(&live)).is_ok());
    }

    #[test]
    fn a_missing_post_creation_state_is_refused() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("out.bin");
        let id = create_id(&path);
        let expectation = PermissionExpectation::Creation {
            umask: 0o022,
            requested_mode: 0o666,
            flags: libc::O_CREAT | libc::O_WRONLY,
            parent: probe_parent(&path).unwrap(),
            destination: PathState::Absent,
            produced: PathState::Other,
            transition: None,
            access: AccessMode::Write,
            credential: credential_identity(0).unwrap(),
        };
        assert!(validate_permission(&id, &expectation).is_err());
    }

    #[test]
    fn rename_requires_both_endpoint_metadata() {
        use std::os::unix::fs::PermissionsExt;
        let directory = tempfile::tempdir().unwrap();
        let source_path = directory.path().join("src.bin");
        let destination_path = directory.path().join("dst.bin");
        std::fs::write(&source_path, b"payload").unwrap();
        std::fs::set_permissions(&source_path, std::fs::Permissions::from_mode(0o644)).unwrap();
        let source = probe_path_state(&source_path);
        let id = ObligationId {
            effect_sequence: 3,
            process: ProcessIdentity {
                pid: 1,
                start_time: 0,
            },
            lifetime: None,
            operation: ObligationKind::RenameSource,
            path: source_path.clone(),
        };
        let expectation = PermissionExpectation::Rename {
            source,
            source_path: source_path.clone(),
            source_parent: probe_parent(&source_path).unwrap(),
            destination: PathState::Absent,
            destination_path: destination_path.clone(),
            destination_parent: probe_parent(&destination_path).unwrap(),
            credential: credential_identity(0).unwrap(),
            internal_source: None,
        };
        assert!(validate_permission(&id, &expectation).is_ok());
        // The rename moves the source inode, so its mode is the output's mode.
        std::fs::set_permissions(&source_path, std::fs::Permissions::from_mode(0o664)).unwrap();
        assert!(validate_permission(&id, &expectation).is_err());
        // A destination whose metadata is neither the recorded external class nor the source's
        // class is a refusal too.
        std::fs::set_permissions(&source_path, std::fs::Permissions::from_mode(0o644)).unwrap();
        std::fs::write(&destination_path, b"old").unwrap();
        std::fs::set_permissions(&destination_path, std::fs::Permissions::from_mode(0o700))
            .unwrap();
        assert!(validate_permission(&id, &expectation).is_err());
    }

    /// The rename check inspects both endpoints, so both are part of the authorization. A source
    /// that becomes an output must not be refused for lack of an observation.
    #[test]
    fn a_rename_observation_records_both_endpoints() {
        use std::os::unix::fs::PermissionsExt;
        let directory = tempfile::tempdir().unwrap();
        let source_path = directory.path().join("src.bin");
        let destination_path = directory.path().join("dst.bin");
        std::fs::write(&source_path, b"payload").unwrap();
        std::fs::set_permissions(&source_path, std::fs::Permissions::from_mode(0o644)).unwrap();
        let source = probe_path_state(&source_path);
        let id = ObligationId {
            effect_sequence: 3,
            process: ProcessIdentity {
                pid: 1,
                start_time: 0,
            },
            lifetime: None,
            operation: ObligationKind::RenameSource,
            path: source_path.clone(),
        };
        let expectation = PermissionExpectation::Rename {
            source,
            source_path: source_path.clone(),
            source_parent: probe_parent(&source_path).unwrap(),
            destination: PathState::Absent,
            destination_path: destination_path.clone(),
            destination_parent: probe_parent(&destination_path).unwrap(),
            credential: credential_identity(0).unwrap(),
            internal_source: None,
        };
        let (outcome, observed) = observe_destinations(|| validate_permission(&id, &expectation));
        assert!(outcome.is_ok(), "{outcome:?}");
        let paths: Vec<&Path> = observed.iter().map(|(path, _)| path.as_path()).collect();
        assert!(paths.contains(&source_path.as_path()), "{paths:?}");
        assert!(paths.contains(&destination_path.as_path()), "{paths:?}");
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
                panic!("the inode-flag probe waited on a FIFO: it must carry O_NONBLOCK");
            }
            Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                handle.join().unwrap();
                unreachable!("the worker exited without sending a result")
            }
        }
    }

    #[cfg(unix)]
    fn create_fifo_for_test(path: &Path) {
        use std::os::unix::ffi::OsStrExt;
        let name = CString::new(path.as_os_str().as_bytes()).unwrap();
        // SAFETY: `name` is a NUL-terminated path in a directory this test owns, and `mkfifo` reads
        // only that string and its mode.
        assert_eq!(unsafe { libc::mkfifo(name.as_ptr(), 0o600) }, 0);
    }

    /// Issue #126: the guarded path-based inode-flag probe must not block on a FIFO and must fail
    /// closed on a non-regular replacement. The call runs on a worker thread with a timeout so a
    /// missing `O_NONBLOCK` fails the test instead of hanging the suite.
    #[cfg(unix)]
    #[test]
    fn inode_flag_probe_refuses_a_fifo_without_waiting() {
        let detail = run_with_timeout(|| {
            let directory = tempfile::tempdir().unwrap();
            let path = directory.path().join("out.fifo");
            create_fifo_for_test(&path);
            inode_flags(&path).expect_err("a FIFO must be refused, not opened")
        });
        assert!(
            detail.contains("not a regular file or directory"),
            "{detail}"
        );
    }

    #[cfg(unix)]
    #[test]
    fn inode_flag_probe_passes_regular_file_and_directory_and_refuses_symlink() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("out.bin");
        std::fs::write(&path, b"payload").unwrap();
        assert_eq!(inode_flags(&path).unwrap(), (false, false));
        assert_eq!(inode_flags(directory.path()).unwrap(), (false, false));
        let link = directory.path().join("link.bin");
        std::os::unix::fs::symlink(&path, &link).unwrap();
        let detail = inode_flags(&link).expect_err("a symlink must not be followed");
        assert!(detail.contains("inode-flag probe failed"), "{detail}");
    }

    #[test]
    fn replayed_umask_requires_every_step() {
        let process = ProcessIdentity {
            pid: 7,
            start_time: 9,
        };
        let expectations = vec![UmaskExpectation {
            process,
            inherited: 0o022,
            parent: None,
            fork_sequence: None,
        }];
        let changes = vec![
            UmaskChangeRecord {
                process,
                sequence: 3,
                previous: 0o022,
                set: 0o077,
            },
            UmaskChangeRecord {
                process,
                sequence: 5,
                previous: 0o077,
                set: 0o002,
            },
        ];
        let creations = vec![UmaskCreation {
            process,
            sequence: 6,
            mask: 0o002,
        }];
        // The supervisor's own umask is whatever the test runner inherited; only the replay
        // structure is exercised when it matches.
        if self_umask() == Some(0o022) {
            assert!(validate_process_umask(&expectations, &changes, &creations).is_ok());
            let mut wrong = creations.clone();
            wrong[0].mask = 0o022;
            assert!(validate_process_umask(&expectations, &changes, &wrong).is_err());
        }
    }
}
