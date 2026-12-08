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
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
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

impl Default for PathState {
    /// A record that predates the post-creation capture decodes as `Other` and is refused.
    fn default() -> Self {
        Self::Other
    }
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
///
/// `fsid` and `dev` identify the *filesystem*; they are equal for a same-device bind mount, so
/// `mount_id` (the kernel's mount identifier from `statx`/fdinfo) is what distinguishes two mount
/// instances of one superblock. `read_only` and `id_mapped` record the permission configuration of
/// that mount, because neither is expressible in the file mode. A pre-Revision-2 record decodes
/// `mount_id` as `0`, which is never a live mount id and is refused at admission.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct FilesystemIdentity {
    /// `statfs(2)` `f_type`.
    pub f_type: i64,
    /// `statfs(2)` `f_fsid` folded to its low word, plus the recorded `st_dev`.
    pub fsid: u64,
    pub dev: u64,
    /// Kernel mount id of the mount that contains `path`.
    #[serde(default)]
    pub mount_id: u64,
    /// The mount was read-only when recorded.
    #[serde(default)]
    pub read_only: bool,
    /// The mount carried an id-mapping (`idmapped` in mountinfo).
    #[serde(default)]
    pub id_mapped: bool,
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
        /// The external pre-state the creating `open` observed. A plain `O_CREAT` applies
        /// `requested_mode & !umask` only when this is `Absent`; truncating an existing file
        /// leaves its metadata untouched. The guard therefore enforces this class exactly.
        destination: PathState,
        /// The state the same creation produced: probed at syscall exit, then replaced by the
        /// restoring artifact's final metadata when this occurrence anchors an output. Reuse is
        /// admissible when the live path matches either the external pre-state or this state.
        #[serde(default)]
        produced: PathState,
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
///
/// Every occurrence is keyed by the ordinary effect sequence that produced it. Two operations on
/// one path (a delete followed by a create, or a create followed by a chmod) are two distinct
/// anchors, so dropping either an observation or its guard leaves A longer or shorter than B/C
/// even when the path names, and their count, are unchanged.
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct ManifestDerivation {
    /// Anchor sequence → the process and diagnostic path of that permission decision.
    pub occurrences: BTreeMap<u64, (u32, PathBuf)>,
    /// Processes that require an initial-umask obligation.
    pub umask_processes: BTreeSet<u32>,
    /// The anchor sequence of every `umask(2)` call.
    pub umask_changes: BTreeSet<u64>,
    /// Paths that require a filesystem-context obligation.
    pub filesystem_paths: BTreeSet<PathBuf>,
    /// Whether a credential-domain obligation is required.
    pub credential_domain: bool,
}

/// Set **A**: required occurrences, derived only from the ordinary effect stream.
pub fn derive_required(effects: &[EffectRecord]) -> ManifestDerivation {
    let mut derivation = ManifestDerivation::default();
    for record in effects {
        match &record.effect {
            // A plain `write(2)` to an already-open descriptor is not a permission decision: the
            // opening effect carries `allows_create`, the writing effect does not. Rename and
            // delete are decisions of their own.
            Effect::Write(WriteEffect::File(write))
                if matches!(
                    write.operation,
                    crate::FileWriteKind::RenameDestination | crate::FileWriteKind::Delete
                ) || (write.operation == crate::FileWriteKind::CreateOrModify
                    && write.allows_create.is_some()) =>
            {
                derivation
                    .occurrences
                    .insert(record.sequence, (record.pid, write.path.clone()));
                derivation.umask_processes.insert(record.pid);
                derivation.credential_domain = true;
            }
            Effect::Control(ControlEffect::Umask(_)) => {
                derivation.umask_changes.insert(record.sequence);
            }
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
            PermissionExpectation::UmaskChange { .. } => {
                derivation
                    .umask_changes
                    .insert(observation.id.effect_sequence);
            }
            PermissionExpectation::CredentialDomain { .. } => {
                derivation.credential_domain = true;
            }
            PermissionExpectation::FilesystemContext { .. } => {
                derivation
                    .filesystem_paths
                    .insert(observation.id.path.clone());
            }
            _ => {
                derivation.occurrences.insert(
                    observation.id.effect_sequence,
                    (observation.id.process.pid, observation.id.path.clone()),
                );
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
            PermissionExpectation::UmaskChange { .. } => {
                derivation.umask_changes.insert(entry.id.effect_sequence);
            }
            PermissionExpectation::CredentialDomain { .. } => derivation.credential_domain = true,
            PermissionExpectation::FilesystemContext { .. } => {
                derivation.filesystem_paths.insert(entry.id.path.clone());
            }
            _ => {
                derivation.occurrences.insert(
                    entry.id.effect_sequence,
                    (entry.id.process.pid, entry.id.path.clone()),
                );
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
                    produced: PathState::Regular {
                        dev: 1,
                        ino: 2,
                        mode: 0o644,
                        uid: 3,
                        gid: 4,
                        nlink: 1,
                    },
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
    fn every_permission_decision_has_its_own_anchor() {
        // A delete followed by a create on one path is two decisions, not one. A `(pid, path)`
        // key collapsed them, so a record with only the create observation still reconciled.
        let ordinary = vec![write(4, 11, "out"), write(6, 11, "out")];
        let observed = vec![write(4, 11, "out"), observation(4, 11, "out")];
        assert_ne!(derive_required(&ordinary), derive_observed(&observed));
        assert_eq!(derive_required(&ordinary).occurrences.len(), 2);
    }

    #[test]
    fn repeated_writes_share_the_open_anchor() {
        // Two `write(2)` records for one open are not two decisions: the anchor is the sequence of
        // the opening effect, and the second record has no permission observation.
        let effects = vec![write(4, 11, "out"), observation(4, 11, "out")];
        assert_eq!(derive_required(&effects).occurrences.len(), 1);
        assert_eq!(derive_required(&effects), derive_observed(&effects));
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
    fn a_missing_intermediate_decision_is_detected() {
        // Three decisions in order: create, chmod, create again. Only the middle observation is
        // dropped, together with its guard. The collapsed key saw one occurrence either way.
        let ordinary = vec![
            write(4, 11, "out"),
            write(5, 11, "out"),
            write(6, 11, "out"),
        ];
        let observed = vec![
            write(4, 11, "out"),
            observation(4, 11, "out"),
            write(6, 11, "out"),
            observation(6, 11, "out"),
        ];
        assert_ne!(derive_required(&ordinary), derive_observed(&observed));
        let manifest = ObligationManifest::new(
            observations(&observed)
                .into_iter()
                .map(|observation| ManifestEntry {
                    id: observation.id.clone(),
                    expectation: observation.expectation.clone(),
                })
                .collect(),
        );
        assert_eq!(derive_observed(&observed), derive_enforced(&manifest));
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
        assert_eq!(required.umask_changes, BTreeSet::from([2]));
        assert!(derive_observed(&effects).umask_changes.is_empty());
    }
}
