//! Ordered output-permission obligations (P0-F1).
//!
//! This module is the data model for the approved design
//! `docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md`. It is deliberately independent of `libc`: capture
//! lives in `tracejit-trace`, validation in `tracejit-guards`, and this module only defines the
//! recorded shape and the derivations the completeness check needs.
//!
//! An obligation is an **occurrence**, not a pathname. `ObligationId` therefore carries the
//! ordinary-effect sequence that produced it, the performing process, the logical inode lifetime
//! and the operation kind. `path` is diagnostic and never part of the identity.

use crate::{ControlEffect, Effect, EffectRecord, Hash, WriteEffect};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;

/// Schema of the record-level obligation manifest. `2` is current; `0` (absent) and `1` are
/// legacy and are never admitted.
pub const PERMISSION_OBLIGATION_SCHEMA: u16 = 2;

/// A process occurrence. `start_time` disambiguates pid reuse.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Ord, PartialOrd, Hash, Serialize, Deserialize)]
pub struct ProcessIdentity {
    pub pid: u32,
    pub start_time: u64,
}

/// A logical inode lifetime, derived from the trace's own create/unlink/recreate sequence.
///
/// Raw `(dev, ino)` identifies an inode only while it exists; a filesystem may recycle the number
/// after unlink. `External` is keyed by the first observation of a pre-existing inode, `Created` by
/// the creating occurrence, so repeated creations of one pathname stay distinct.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Ord, PartialOrd, Hash, Serialize, Deserialize)]
pub enum LifetimeId {
    External {
        dev: u64,
        ino: u64,
        first_sequence: u64,
    },
    Created {
        sequence: u64,
    },
}

/// The access mode of a recorded open, mirrored here so validation can derive `R_OK`/`W_OK`.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum AccessMode {
    Read,
    Write,
    ReadWrite,
    PathOnly,
}

impl AccessMode {
    /// `R_OK`/`W_OK` bits this mode requires, as `(read, write)`.
    pub const fn requires(self) -> (bool, bool) {
        match self {
            Self::Read => (true, false),
            Self::Write => (false, true),
            Self::ReadWrite => (true, true),
            Self::PathOnly => (false, false),
        }
    }
}

/// The recorded state of a path relevant to a permission obligation.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum PathState {
    Absent,
    Regular {
        dev: u64,
        ino: u64,
        /// Permission bits only, `st_mode & 0o7777`.
        mode: u32,
        uid: u32,
        gid: u32,
        nlink: u64,
    },
    Directory {
        dev: u64,
        ino: u64,
        mode: u32,
        uid: u32,
        gid: u32,
    },
    Other,
}

impl PathState {
    pub const fn is_absent(&self) -> bool {
        matches!(self, Self::Absent)
    }

    pub const fn is_regular(&self) -> bool {
        matches!(self, Self::Regular { .. })
    }

    /// Permission-relevant equality: same kind, mode, owner, group and link count, but not the
    /// inode or device. A path recreated between record and reuse is a different inode with the
    /// same permissions, and the file's *content* is guarded by the ordinary dependency guards.
    /// Comparing inode identity here made every recreated input a spurious deoptimisation.
    pub fn same_permissions(&self, other: &Self) -> bool {
        match (self, other) {
            (Self::Absent, Self::Absent) | (Self::Other, Self::Other) => true,
            (
                Self::Regular {
                    mode,
                    uid,
                    gid,
                    nlink,
                    ..
                },
                Self::Regular {
                    mode: other_mode,
                    uid: other_uid,
                    gid: other_gid,
                    nlink: other_nlink,
                    ..
                },
            ) => mode == other_mode && uid == other_uid && gid == other_gid && nlink == other_nlink,
            (
                Self::Directory { mode, uid, gid, .. },
                Self::Directory {
                    mode: other_mode,
                    uid: other_uid,
                    gid: other_gid,
                    ..
                },
            ) => mode == other_mode && uid == other_uid && gid == other_gid,
            _ => false,
        }
    }
}

/// The parent directory's full context: identity, ownership, mode and the restrictions that
/// independently decide whether creating, deleting or renaming inside it can succeed.
///
/// ACL and inode-flag fields are captured as *probe results*. A state where either ACL is present,
/// or where an inode flag obstructs the operation, is refused at capture; the fields exist so a
/// later reuse-time probe must reproduce the same confirmed absence.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct ParentContext {
    pub dev: u64,
    pub ino: u64,
    pub uid: u32,
    pub gid: u32,
    /// Permission bits only, `st_mode & 0o7777`.
    pub mode: u32,
    pub setgid: bool,
    pub sticky: bool,
    pub default_acl: bool,
    pub access_acl: bool,
    pub immutable: bool,
    pub append_only: bool,
}

/// Filesystem and mount identity for an output filesystem.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct FilesystemIdentity {
    /// `statfs(2)` `f_type`.
    pub f_type: i64,
    /// `statfs(2)` `f_fsid` folded to its low word, plus the recorded `st_dev`.
    pub fsid: u64,
    pub dev: u64,
    /// A path on the recorded filesystem, used only to re-probe its identity at reuse.
    pub path: PathBuf,
}

/// The credential context in which a permission operation was performed.
///
/// `digest` is `tracejit_guards::credential_identity`'s seven-key digest. `extra` carries
/// `CapBnd:` and `NoNewPrivs:` so an exec-time privilege gain is represented. `user_ns`,
/// `uid_map`, `gid_map` and `lsm_label` make the supported domain an evaluated predicate rather
/// than an assumption.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct CredentialDomain {
    pub digest: Hash,
    pub extra: String,
    pub user_ns: u64,
    pub uid_map: String,
    pub gid_map: String,
    pub lsm_label: String,
}

/// The operation a metadata write performs. `chmod` and `chown` are different authorities.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum MetadataOperation {
    Chmod,
    ChownGid,
}

/// The expected permission state for one occurrence. Validation re-derives every field from the
/// live filesystem and refuses on any difference; it never recomputes a mode.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum PermissionExpectation {
    InitialUmask {
        inherited: u32,
        /// The forking process, when this is a child. `None` is the trace root.
        parent: Option<ProcessIdentity>,
        /// The ordinary effect sequence of the creating event.
        fork_sequence: Option<u64>,
    },
    UmaskChange {
        previous: u32,
        set: u32,
    },
    CredentialDomain {
        domain: CredentialDomain,
    },
    FilesystemContext {
        identity: FilesystemIdentity,
    },
    Creation {
        umask: u32,
        requested_mode: u32,
        flags: i32,
        parent: ParentContext,
        destination: PathState,
        access: AccessMode,
        credential: Hash,
    },
    ExistingWrite {
        prestate: PathState,
        parent: ParentContext,
        access: AccessMode,
        credential: Hash,
    },
    Delete {
        target: PathState,
        parent: ParentContext,
        credential: Hash,
    },
    Rename {
        source: PathState,
        source_path: PathBuf,
        source_parent: ParentContext,
        destination: PathState,
        destination_path: PathBuf,
        destination_parent: ParentContext,
        credential: Hash,
    },
    Metadata {
        operation: MetadataOperation,
        requested: u32,
        target: PathState,
        credential: Hash,
    },
}

/// The operation class of one obligation.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Ord, PartialOrd, Hash, Serialize, Deserialize)]
pub enum ObligationKind {
    InitialUmask,
    UmaskChange,
    CredentialDomain,
    FilesystemContext,
    Create,
    ExistingWrite,
    Delete,
    RenameSource,
    RenameDestination,
    Metadata,
}

impl ObligationKind {
    pub const fn name(self) -> &'static str {
        match self {
            Self::InitialUmask => "InitialUmask",
            Self::UmaskChange => "UmaskChange",
            Self::CredentialDomain => "CredentialDomain",
            Self::FilesystemContext => "FilesystemContext",
            Self::Create => "Create",
            Self::ExistingWrite => "ExistingWrite",
            Self::Delete => "Delete",
            Self::RenameSource => "RenameSource",
            Self::RenameDestination => "RenameDestination",
            Self::Metadata => "Metadata",
        }
    }

    /// Whether this kind is anchored to one ordinary file-write occurrence.
    pub const fn is_file_occurrence(self) -> bool {
        matches!(
            self,
            Self::Create
                | Self::ExistingWrite
                | Self::Delete
                | Self::RenameSource
                | Self::RenameDestination
                | Self::Metadata
        )
    }
}

impl PermissionExpectation {
    pub const fn kind(&self) -> ObligationKind {
        match self {
            Self::InitialUmask { .. } => ObligationKind::InitialUmask,
            Self::UmaskChange { .. } => ObligationKind::UmaskChange,
            Self::CredentialDomain { .. } => ObligationKind::CredentialDomain,
            Self::FilesystemContext { .. } => ObligationKind::FilesystemContext,
            Self::Creation { .. } => ObligationKind::Create,
            Self::ExistingWrite { .. } => ObligationKind::ExistingWrite,
            Self::Delete { .. } => ObligationKind::Delete,
            Self::Rename { .. } => ObligationKind::RenameSource,
            Self::Metadata { .. } => ObligationKind::Metadata,
        }
    }
}

/// One occurrence's identity. `path` is diagnostic only.
#[derive(Clone, Debug, Eq, PartialEq, Ord, PartialOrd, Hash, Serialize, Deserialize)]
pub struct ObligationId {
    /// The ordinary effect record that produced this occurrence.
    pub effect_sequence: u64,
    pub process: ProcessIdentity,
    pub lifetime: Option<LifetimeId>,
    pub operation: ObligationKind,
    pub path: PathBuf,
}

/// One observed permission occurrence: the identity, the diagnostic path and the expectation.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct PermissionObservation {
    pub id: ObligationId,
    pub path: PathBuf,
    pub expectation: PermissionExpectation,
}

impl PermissionObservation {
    pub fn new(
        effect_sequence: u64,
        process: ProcessIdentity,
        lifetime: Option<LifetimeId>,
        path: PathBuf,
        expectation: PermissionExpectation,
    ) -> Self {
        let id = ObligationId {
            effect_sequence,
            process,
            lifetime,
            operation: expectation.kind(),
            path: path.clone(),
        };
        Self {
            id,
            path,
            expectation,
        }
    }
}

/// One manifest entry: the occurrence and the payload the compiled guard must carry.
///
/// Identity equality alone is not enough; the guard's expected umask or destination mode must
/// agree with the observation, so the payload is part of the manifest.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct ManifestEntry {
    pub id: ObligationId,
    pub expectation: PermissionExpectation,
}

/// The record-level obligation manifest.
#[derive(Clone, Debug, Default, Eq, PartialEq, Serialize, Deserialize)]
pub struct ObligationManifest {
    /// `0` is a legacy/absent manifest and is never admitted; `2` is current.
    pub schema: u16,
    pub entries: Vec<ManifestEntry>,
}

impl ObligationManifest {
    pub fn new(entries: Vec<ManifestEntry>) -> Self {
        Self {
            schema: PERMISSION_OBLIGATION_SCHEMA,
            entries,
        }
    }

    pub fn is_current(&self) -> bool {
        self.schema == PERMISSION_OBLIGATION_SCHEMA
    }

    pub fn ids(&self) -> Vec<ObligationId> {
        self.entries.iter().map(|entry| entry.id.clone()).collect()
    }
}

/// The anchor a v3 artifact carries: which occurrence produced the final inode state.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct PermissionArtifact {
    pub final_lifetime: LifetimeId,
    pub origin: ObligationId,
}

/// The three independent derivations A (ordinary effects), B (observations) and C (guards).
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct ManifestDerivation {
    /// One entry per `(pid, path)` write obligation, holding the ordinary effect sequence that
    /// anchors it. Several ordinary writes to the same path in one process are one obligation,
    /// not several: the second `write(2)` to an already-open descriptor adds no permission
    /// decision. Keying by sequence instead would demand one observation per write record and
    /// make a legitimate open-then-write sequence ineligible.
    pub occurrences: BTreeMap<(u32, PathBuf), u64>,
    /// Processes that require an initial-umask obligation.
    pub umask_processes: BTreeSet<u32>,
    /// Number of `umask(2)` calls in the ordinary syscall journal.
    pub umask_changes: usize,
    /// Output filesystems that require a filesystem-context obligation.
    pub filesystem_devs: BTreeSet<u64>,
    /// Whether a credential-domain obligation is required.
    pub credential_domain: bool,
}

/// Set **A**: required occurrences, derived only from the ordinary effect stream.
pub fn derive_required(effects: &[EffectRecord]) -> ManifestDerivation {
    let mut derivation = ManifestDerivation::default();
    for record in effects {
        match &record.effect {
            Effect::Write(WriteEffect::File(write))
                if matches!(
                    write.operation,
                    crate::FileWriteKind::CreateOrModify
                        | crate::FileWriteKind::RenameDestination
                        | crate::FileWriteKind::Delete
                ) =>
            {
                derivation
                    .occurrences
                    .entry((record.pid, write.path.clone()))
                    .or_insert(record.sequence);
                derivation.umask_processes.insert(record.pid);
                derivation.credential_domain = true;
            }
            Effect::Control(ControlEffect::Umask(_)) => derivation.umask_changes += 1,
            _ => {}
        }
    }
    derivation
}

/// Set **B**: observed occurrences, derived only from the permission observations.
pub fn derive_observed(effects: &[EffectRecord]) -> ManifestDerivation {
    let mut derivation = ManifestDerivation::default();
    for record in effects {
        let Effect::Read(crate::ReadEffect::Permission(observation)) = &record.effect else {
            continue;
        };
        match &observation.expectation {
            PermissionExpectation::InitialUmask { .. } => {
                derivation
                    .umask_processes
                    .insert(observation.id.process.pid);
            }
            PermissionExpectation::UmaskChange { .. } => derivation.umask_changes += 1,
            PermissionExpectation::CredentialDomain { .. } => {
                derivation.credential_domain = true;
            }
            PermissionExpectation::FilesystemContext { identity } => {
                derivation.filesystem_devs.insert(identity.dev);
            }
            _ => {
                derivation
                    .occurrences
                    .entry((observation.id.process.pid, observation.id.path.clone()))
                    .or_insert(observation.id.effect_sequence);
                derivation
                    .umask_processes
                    .insert(observation.id.process.pid);
                derivation.credential_domain = true;
            }
        }
    }
    derivation
}

/// Set **C**: enforced occurrences, derived only from the compiled obligation ids.
pub fn derive_enforced(manifest: &ObligationManifest) -> ManifestDerivation {
    let mut derivation = ManifestDerivation::default();
    for entry in &manifest.entries {
        match &entry.expectation {
            PermissionExpectation::InitialUmask { .. } => {
                derivation.umask_processes.insert(entry.id.process.pid);
            }
            PermissionExpectation::UmaskChange { .. } => derivation.umask_changes += 1,
            PermissionExpectation::CredentialDomain { .. } => derivation.credential_domain = true,
            PermissionExpectation::FilesystemContext { identity } => {
                derivation.filesystem_devs.insert(identity.dev);
            }
            _ => {
                derivation
                    .occurrences
                    .entry((entry.id.process.pid, entry.id.path.clone()))
                    .or_insert(entry.id.effect_sequence);
                derivation.umask_processes.insert(entry.id.process.pid);
                derivation.credential_domain = true;
            }
        }
    }
    derivation
}

/// Collect every permission observation in record order.
pub fn observations(effects: &[EffectRecord]) -> Vec<&PermissionObservation> {
    effects
        .iter()
        .filter_map(|record| match &record.effect {
            Effect::Read(crate::ReadEffect::Permission(observation)) => Some(observation),
            _ => None,
        })
        .collect()
}

/// The last permission observation for each path, used to anchor output artifacts.
pub fn final_observations(effects: &[EffectRecord]) -> BTreeMap<PathBuf, PermissionObservation> {
    let mut finals = BTreeMap::new();
    for observation in observations(effects) {
        if observation.id.operation.is_file_occurrence() {
            finals.insert(observation.path.clone(), observation.clone());
        }
    }
    finals
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{FileWrite, FileWriteKind, UmaskEffect};

    fn write(sequence: u64, pid: u32, path: &str) -> EffectRecord {
        EffectRecord {
            sequence,
            pid,
            effect: Effect::Write(WriteEffect::File(FileWrite {
                path: PathBuf::from(path),
                operation: FileWriteKind::CreateOrModify,
                allows_create: Some(true),
            })),
        }
    }

    fn observation(sequence: u64, pid: u32, path: &str) -> EffectRecord {
        EffectRecord {
            sequence: sequence + 100,
            pid,
            effect: Effect::Read(crate::ReadEffect::Permission(PermissionObservation::new(
                sequence,
                ProcessIdentity { pid, start_time: 7 },
                None,
                PathBuf::from(path),
                PermissionExpectation::Creation {
                    umask: 0o022,
                    requested_mode: 0o666,
                    flags: 0o101,
                    parent: ParentContext {
                        dev: 1,
                        ino: 2,
                        uid: 3,
                        gid: 4,
                        mode: 0o755,
                        setgid: false,
                        sticky: false,
                        default_acl: false,
                        access_acl: false,
                        immutable: false,
                        append_only: false,
                    },
                    destination: PathState::Absent,
                    access: AccessMode::Write,
                    credential: Hash::from(blake3::hash(b"c")),
                },
            ))),
        }
    }

    #[test]
    fn ordinary_and_observed_occurrences_reconcile() {
        let effects = vec![write(4, 11, "out"), observation(4, 11, "out")];
        assert_eq!(derive_required(&effects), derive_observed(&effects));
    }

    #[test]
    fn repeated_writes_to_one_path_are_one_obligation() {
        let effects = vec![
            write(4, 11, "out"),
            write(6, 11, "out"),
            observation(4, 11, "out"),
        ];
        assert_eq!(derive_required(&effects), derive_observed(&effects));
        assert_eq!(derive_required(&effects).occurrences.len(), 1);
    }

    #[test]
    fn dropping_observation_leaves_ordinary_occurrence() {
        let effects = vec![write(4, 11, "out")];
        assert_ne!(derive_required(&effects), derive_observed(&effects));
    }

    #[test]
    fn dropping_both_observation_and_guard_leaves_required_occurrence() {
        let ordinary = vec![write(4, 11, "out")];
        let reduced = vec![write(4, 11, "out")];
        // The manifest was reduced to match the dropped pair; set A still disagrees.
        let manifest = ObligationManifest::new(Vec::new());
        assert_eq!(derive_observed(&reduced), derive_enforced(&manifest));
        assert_ne!(derive_required(&ordinary), derive_enforced(&manifest));
    }

    #[test]
    fn umask_journal_is_independent_of_observations() {
        let effects = vec![
            write(1, 5, "out"),
            EffectRecord {
                sequence: 2,
                pid: 5,
                effect: Effect::Control(ControlEffect::Umask(UmaskEffect {
                    previous: 0o022,
                    set: 0o077,
                })),
            },
        ];
        let required = derive_required(&effects);
        assert_eq!(required.umask_changes, 1);
        assert_eq!(derive_observed(&effects).umask_changes, 0);
    }
}
