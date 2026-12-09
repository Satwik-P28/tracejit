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

/// The exit status of a recorded metadata write.
///
/// `chmod`/`chown` can fail. A failed request does not establish the state the record's artifact
/// claims, so admission requires a captured success; a record whose outcome was never captured is
/// refused rather than assumed. `Failed` is preserved so the refusal can name the errno.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq, Serialize, Deserialize)]
pub enum MetadataOutcome {
    Succeeded,
    Failed {
        errno: i32,
    },
    /// A record written before the outcome was captured. Never admitted.
    #[default]
    Unrecorded,
}

impl MetadataOutcome {
    pub const fn succeeded(self) -> bool {
        matches!(self, Self::Succeeded)
    }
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

impl LifetimeId {
    /// The class of a lifetime: established by one of this execution's creations, or inherited
    /// from an object that already existed. A class-only derivation is what the ordinary effect
    /// stream can decide independently of the captured identity.
    pub const fn class(self) -> LifetimeClass {
        match self {
            Self::Created { .. } => LifetimeClass::Created,
            Self::External { .. } => LifetimeClass::External,
        }
    }
}

/// Whether an inode lifetime was established by this execution or predates it.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Ord, PartialOrd, Hash, Serialize, Deserialize)]
pub enum LifetimeClass {
    Created,
    External,
}

/// A set of admissible lifetime classes for one anchor. The ordinary effect stream cannot always
/// decide between the two (a plain `O_CREAT` may create or truncate), so set A records the
/// admissible set and set B must fall inside it.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Ord, PartialOrd)]
pub struct LifetimeClasses(u8);

impl LifetimeClasses {
    const CREATED: u8 = 0b01;
    const EXTERNAL: u8 = 0b10;

    pub const fn one(class: LifetimeClass) -> Self {
        Self(match class {
            LifetimeClass::Created => Self::CREATED,
            LifetimeClass::External => Self::EXTERNAL,
        })
    }

    pub const fn both() -> Self {
        Self(Self::CREATED | Self::EXTERNAL)
    }

    pub const fn contains(self, class: LifetimeClass) -> bool {
        self.0 & Self::one(class).0 != 0
    }
}

/// The operation class of one anchor, as the ordinary effect stream or an observation states it.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Ord, PartialOrd, Hash, Serialize, Deserialize)]
pub enum OperationClass {
    Create,
    ExistingWrite,
    Delete,
    RenameSource,
    RenameDestination,
    Metadata,
}

impl OperationClass {
    const fn bit(self) -> u8 {
        match self {
            Self::Create => 0b000001,
            Self::ExistingWrite => 0b000010,
            Self::Delete => 0b000100,
            Self::RenameSource => 0b001000,
            Self::RenameDestination => 0b010000,
            Self::Metadata => 0b100000,
        }
    }

    /// The class of an obligation kind, or `None` for the process-level obligations that are not
    /// file occurrences.
    pub const fn of(kind: ObligationKind) -> Option<Self> {
        match kind {
            ObligationKind::Create => Some(Self::Create),
            ObligationKind::ExistingWrite => Some(Self::ExistingWrite),
            ObligationKind::Delete => Some(Self::Delete),
            ObligationKind::RenameSource => Some(Self::RenameSource),
            ObligationKind::RenameDestination => Some(Self::RenameDestination),
            ObligationKind::Metadata => Some(Self::Metadata),
            ObligationKind::InitialUmask
            | ObligationKind::UmaskChange
            | ObligationKind::CredentialDomain
            | ObligationKind::FilesystemContext => None,
        }
    }
}

/// A set of admissible operation classes for one anchor.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Ord, PartialOrd)]
pub struct OperationClasses(u8);

impl OperationClasses {
    pub const fn one(class: OperationClass) -> Self {
        Self(class.bit())
    }

    pub const fn union(self, other: Self) -> Self {
        Self(self.0 | other.0)
    }

    pub const fn contains(self, class: OperationClass) -> bool {
        self.0 & class.bit() != 0
    }

    /// The one class in this set, or `None` when it names several (or none).
    pub const fn single(self) -> Option<OperationClass> {
        let classes = [
            OperationClass::Create,
            OperationClass::ExistingWrite,
            OperationClass::Delete,
            OperationClass::RenameSource,
            OperationClass::RenameDestination,
            OperationClass::Metadata,
        ];
        let mut found = None;
        let mut index = 0;
        while index < classes.len() {
            if self.contains(classes[index]) {
                if found.is_some() {
                    return None;
                }
                found = Some(classes[index]);
            }
            index += 1;
        }
        found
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

/// Whether the mount carrying a path translates ids, i.e. was created with `MOUNT_ATTR_IDMAP`.
///
/// `/proc/self/mountinfo` cannot answer this: an id-mapped mount is a separate mount of the same
/// superblock and its entry carries no id-mapping field, so it is indistinguishable there from a
/// plain bind mount. `statmount(2)` is the interface that reports the mount's uid and gid mappings,
/// and its `STATMOUNT_MNT_UIDMAP`/`STATMOUNT_MNT_GIDMAP` result bits are raised exactly when the
/// mount has an id-mapping. `Unverified` is the default so a record that predates or cannot obtain
/// that probe is refused: not having asked is not the same answer as "not mapped".
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq, Serialize, Deserialize)]
pub enum MountIdMapping {
    /// No probe was recorded, or the probe could not be completed.
    #[default]
    Unverified,
    /// `statmount(2)` reported neither a uid nor a gid mapping on the mount.
    Absent,
    /// `statmount(2)` reported a uid or gid mapping on the mount.
    Present,
}

/// Filesystem and mount identity for an output filesystem.
///
/// `fsid` and `dev` identify the *filesystem*; they are equal for a same-device bind mount, so
/// `mount_id` (the kernel's mount identifier from `statx`/fdinfo) is what distinguishes two mount
/// instances of one superblock. `read_only` and `idmap` record the permission configuration of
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
    /// Whether the mount translates ids, as reported by `statmount(2)`.
    #[serde(default)]
    pub idmap: MountIdMapping,
    /// A path on the recorded filesystem, used only to re-probe its identity at reuse.
    pub path: PathBuf,
}

/// The credential context in which a permission operation was performed.
///
/// `digest` is `tracejit_guards::credential_identity`'s seven-key digest. `extra` carries
/// `CapBnd:` so an exec-time privilege gain is represented. `user_ns`, `uid_map`, `gid_map` and
/// `lsm_label` make the supported domain an evaluated predicate rather than an assumption.
///
/// `NoNewPrivs` is part of the domain, and both sides name the same thing: the value the command
/// *inherited*. Capture reads it from the supervisor, not from the tracee, because the supervisor
/// sets it before `execve` when it installs the enforcement policy; a tracee value of `1` there
/// describes that policy rather than the command's inheritance. Validation also runs in the
/// supervisor, which never had the policy applied to itself. A supervisor that starts with the bit
/// set records `1`, and only an equally restricted replay matches. The property the field
/// protects — an exec-time privilege gain — is additionally covered by `digest`, which carries
/// `CapInh`/`CapPrm`/`CapEff`/`CapAmb` of the credential at the observation.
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

/// A recorded transition from a creation's own post-state to the state the execution finally left.
///
/// The creation observation keeps what the creating syscall's descriptor showed (`produced`). A
/// later state is recorded here only when the effect stream itself establishes the path to it, step
/// by step, through succeeded metadata observations; the artifact correspondence re-walks those
/// observations. The artifact's metadata is never written into `produced`.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct CreationTransition {
    /// The metadata occurrences that connect `produced` to `final_state`, in execution order.
    pub sequence: Vec<u64>,
    /// The state the last of those observations reached.
    pub final_state: PathState,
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
        /// The state the same creation produced, probed at syscall exit from the created
        /// descriptor. This is an independent observation and is never replaced by the artifact's
        /// metadata. Reuse is admissible when the live path matches the external pre-state, this
        /// state, or the state a recorded transition reaches.
        #[serde(default)]
        produced: PathState,
        /// The recorded transition from `produced` to a later final state, when this occurrence
        /// anchors an output whose final metadata differs from what the creation itself produced.
        /// `None` means `produced` is the final state. A record that cannot establish the
        /// transition is refused rather than given the artifact's state.
        #[serde(default)]
        transition: Option<CreationTransition>,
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
        /// When the moved source was created by this same execution, the ordinary effect sequence
        /// of that creation. Internal-source authorization is then established by the creation
        /// (the acting credential owns the entry it is about to move); a record that claims an
        /// internal lifetime without this anchor cannot establish it and is refused.
        #[serde(default)]
        internal_source: Option<u64>,
    },
    Metadata {
        operation: MetadataOperation,
        requested: u32,
        target: PathState,
        credential: Hash,
        /// The syscall's exit status. Admission requires `Succeeded`; a legacy record that predates
        /// the field decodes as `Unrecorded` and is refused.
        #[serde(default)]
        outcome: MetadataOutcome,
        /// The permission state read back from the target after the syscall, which is what the
        /// operation actually produced. A successful `chmod` request does not establish the
        /// requested bits: the kernel clears `S_ISGID` for a caller outside the file's group and
        /// clears set-user-ID/set-group-ID on `chown`, so a success marker cannot stand in for the
        /// resulting metadata. A record that predates the field decodes as `Other` and is refused.
        #[serde(default)]
        observed: PathState,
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
///
/// The remaining fields are reconciled independently rather than inferred from the occurrence
/// map: which processes owe an initial-umask obligation, which anchors carry a `umask(2)` call,
/// which process owes the credential-domain obligation, which operation class each anchor can be,
/// and which inode lifetime class each anchor must carry.
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct ManifestDerivation {
    /// Anchor sequence → the process and diagnostic path of that permission decision.
    pub occurrences: BTreeMap<u64, (u32, PathBuf)>,
    /// Processes that owe an initial-umask observation. Set A derives them from the processes
    /// that perform a permission decision, set B and C from the recorded `InitialUmask` entries,
    /// so the two are reconciled independently of the occurrence map.
    pub initial_umask_processes: BTreeSet<u32>,
    /// The anchor sequence of every `umask(2)` call.
    pub umask_changes: BTreeSet<u64>,
    /// Paths that require a filesystem-context obligation.
    pub filesystem_paths: BTreeSet<PathBuf>,
    /// The trace root, which owes the credential-domain obligation.
    pub credential_domain: Option<u32>,
    /// Anchor sequence → the operation classes that anchor can name.
    pub operations: BTreeMap<u64, OperationClasses>,
    /// Anchor sequence → the lifetime classes that anchor can carry.
    pub lifetime_classes: BTreeMap<u64, LifetimeClasses>,
}

/// The operation class a captured semantic names.
fn semantic_operation(semantic: crate::FileWriteSemantic) -> Option<OperationClass> {
    match semantic {
        crate::FileWriteSemantic::Create => Some(OperationClass::Create),
        crate::FileWriteSemantic::ExistingWrite => Some(OperationClass::ExistingWrite),
        crate::FileWriteSemantic::Metadata => Some(OperationClass::Metadata),
        crate::FileWriteSemantic::Delete => Some(OperationClass::Delete),
        crate::FileWriteSemantic::RenameSource => Some(OperationClass::RenameSource),
        crate::FileWriteSemantic::RenameDestination => Some(OperationClass::RenameDestination),
        crate::FileWriteSemantic::Unrecorded => None,
    }
}

/// The operation classes an ordinary effect makes admissible.
///
/// The captured semantic decides the class exactly. Only a record that predates the field, or one
/// whose entry probe did not resolve, falls back to the shape-derived set; the completeness check
/// refuses any anchor that is still admissible as more than one class, so the fallback can never be
/// admitted and the two admitted derivations are exact.
fn required_operation(
    operation: crate::FileWriteKind,
    allows_create: Option<bool>,
    semantic: crate::FileWriteSemantic,
) -> Option<OperationClasses> {
    // A repeated `write(2)` on an already-open descriptor performs no permission decision of its
    // own: it is recorded for dependency tracking and continues the anchor of the open.
    if operation == crate::FileWriteKind::CreateOrModify && allows_create.is_none() {
        return None;
    }
    if let Some(class) = semantic_operation(semantic) {
        return Some(OperationClasses::one(class));
    }
    match operation {
        // `open(O_CREAT|O_TRUNC)` on an existing file is an `ExistingWrite`; the same effect on an
        // absent name is a `Create`. The effect stream carries the create permission but not the
        // outcome, so both are admissible here and set B must name one of them.
        crate::FileWriteKind::CreateOrModify => match allows_create {
            Some(true) => Some(
                OperationClasses::one(OperationClass::Create)
                    .union(OperationClasses::one(OperationClass::ExistingWrite)),
            ),
            // A write-capable open without `O_CREAT` is an `ExistingWrite`; the same ordinary
            // shape is also used for a metadata-preserving change (`utimensat`/`ftruncate`), which
            // capture records as its own `ExistingWrite` or `Metadata` occurrence.
            Some(false) => Some(
                OperationClasses::one(OperationClass::Metadata)
                    .union(OperationClasses::one(OperationClass::ExistingWrite)),
            ),
            None => None,
        },
        // A delete effect is either a plain unlink or the source side of a rename.
        crate::FileWriteKind::Delete => Some(
            OperationClasses::one(OperationClass::Delete)
                .union(OperationClasses::one(OperationClass::RenameSource)),
        ),
        crate::FileWriteKind::RenameDestination => {
            Some(OperationClasses::one(OperationClass::RenameDestination))
        }
    }
}

/// Set **A**: required occurrences, derived only from the ordinary effect stream.
pub fn derive_required(effects: &[EffectRecord]) -> ManifestDerivation {
    let mut derivation = ManifestDerivation {
        // The root is the process that produced the first recorded effect; capture records its
        // credential-domain obligation at trace start.
        credential_domain: effects.first().map(|record| record.pid),
        ..ManifestDerivation::default()
    };
    // Path → the lifetime classes its current name can be bound to. A first occurrence of a path
    // is unknown between `Created` and `External`: an `O_CREAT` write may truncate an existing
    // file or create a new one.
    let mut classes: BTreeMap<PathBuf, LifetimeClasses> = BTreeMap::new();
    // A delete immediately followed by a rename destination is one rename: the destination
    // continues the source's lifetime.
    let mut renamed_source: Option<LifetimeClasses> = None;
    for record in effects {
        let Effect::Write(WriteEffect::File(write)) = &record.effect else {
            if matches!(record.effect, Effect::Control(ControlEffect::Umask(_))) {
                derivation.umask_changes.insert(record.sequence);
            }
            continue;
        };
        let Some(operations) =
            required_operation(write.operation, write.allows_create, write.semantic)
        else {
            continue;
        };
        let known = classes.get(&write.path).copied();
        let admissible = match write.operation {
            // The destination continues the moved source's lifetime.
            crate::FileWriteKind::RenameDestination => renamed_source
                .take()
                .unwrap_or_else(|| LifetimeClasses::one(LifetimeClass::External)),
            // A captured creation establishes a new inode: the lifetime cannot be an inherited
            // one, whatever the path held before.
            crate::FileWriteKind::CreateOrModify
                if write.semantic == crate::FileWriteSemantic::Create =>
            {
                LifetimeClasses::one(LifetimeClass::Created)
            }
            // A write-capable open that did not create may have truncated an existing file or
            // modified one this execution created earlier, so the path's known classes decide.
            crate::FileWriteKind::CreateOrModify if write.allows_create == Some(true) => {
                known.unwrap_or_else(LifetimeClasses::both)
            }
            // A metadata change, a plain modification and a delete all act on an object that
            // already exists, so the path cannot be created by them.
            _ => known.unwrap_or_else(|| LifetimeClasses::one(LifetimeClass::External)),
        };
        derivation
            .occurrences
            .insert(record.sequence, (record.pid, write.path.clone()));
        derivation.operations.insert(record.sequence, operations);
        derivation
            .lifetime_classes
            .insert(record.sequence, admissible);
        derivation.initial_umask_processes.insert(record.pid);
        match write.operation {
            crate::FileWriteKind::Delete => {
                classes.remove(&write.path);
                renamed_source = Some(admissible);
            }
            _ => {
                classes.insert(write.path.clone(), admissible);
            }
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
                    .initial_umask_processes
                    .insert(observation.id.process.pid);
            }
            PermissionExpectation::UmaskChange { .. } => {
                derivation
                    .umask_changes
                    .insert(observation.id.effect_sequence);
            }
            PermissionExpectation::CredentialDomain { .. } => {
                derivation.credential_domain = Some(observation.id.process.pid);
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
                if let Some(class) = OperationClass::of(observation.id.operation) {
                    derivation
                        .operations
                        .insert(observation.id.effect_sequence, OperationClasses::one(class));
                }
                if let Some(lifetime) = observation.id.lifetime {
                    derivation.lifetime_classes.insert(
                        observation.id.effect_sequence,
                        LifetimeClasses::one(lifetime.class()),
                    );
                }
                // A process with an occurrence owes an initial-umask observation, but this set
                // is set B's: it records what was observed, not what is required.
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
                derivation
                    .initial_umask_processes
                    .insert(entry.id.process.pid);
            }
            PermissionExpectation::UmaskChange { .. } => {
                derivation.umask_changes.insert(entry.id.effect_sequence);
            }
            PermissionExpectation::CredentialDomain { .. } => {
                derivation.credential_domain = Some(entry.id.process.pid)
            }
            PermissionExpectation::FilesystemContext { .. } => {
                derivation.filesystem_paths.insert(entry.id.path.clone());
            }
            _ => {
                derivation.occurrences.insert(
                    entry.id.effect_sequence,
                    (entry.id.process.pid, entry.id.path.clone()),
                );
                if let Some(class) = OperationClass::of(entry.id.operation) {
                    derivation
                        .operations
                        .insert(entry.id.effect_sequence, OperationClasses::one(class));
                }
                if let Some(lifetime) = entry.id.lifetime {
                    derivation.lifetime_classes.insert(
                        entry.id.effect_sequence,
                        LifetimeClasses::one(lifetime.class()),
                    );
                }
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

/// Independently reconciles the recorded logical inode lifetimes with the ordinary effect stream.
///
/// The ordinary stream decides which anchors can establish a lifetime and which anchors can only
/// continue one. A recorded lifetime that names an anchor the stream never records, names a
/// non-creation anchor as `Created`, or disagrees about the first observation of an inode is a
/// record whose identities cannot be re-derived, so it is refused rather than trusted.
pub fn lifetime_consistency(effects: &[EffectRecord]) -> Result<(), String> {
    let required = derive_required(effects);
    let mut first_anchor: BTreeMap<(u64, u64), u64> = BTreeMap::new();
    for observation in observations(effects) {
        if !observation.id.operation.is_file_occurrence() {
            continue;
        }
        let anchor = observation.id.effect_sequence;
        let Some(lifetime) = observation.id.lifetime else {
            return Err(format!(
                "permission obligation at sequence {anchor} carries no logical inode lifetime"
            ));
        };
        match lifetime {
            LifetimeId::Created { sequence } => {
                let Some(admissible) = required.operations.get(&sequence) else {
                    return Err(format!(
                        "created lifetime at sequence {anchor} names an anchor with no permission decision: {sequence}"
                    ));
                };
                if !admissible.contains(OperationClass::Create) {
                    return Err(format!(
                        "created lifetime at sequence {anchor} names a non-creation anchor: {sequence}"
                    ));
                }
                if sequence > anchor {
                    return Err(format!(
                        "created lifetime at sequence {anchor} names a later anchor: {sequence}"
                    ));
                }
                let classes = required.lifetime_classes.get(&sequence).ok_or_else(|| {
                    format!(
                        "created lifetime at sequence {anchor} names an anchor with no lifetime: {sequence}"
                    )
                })?;
                if !classes.contains(LifetimeClass::Created) {
                    return Err(format!(
                        "created lifetime at sequence {anchor} names an anchor that cannot create: {sequence}"
                    ));
                }
            }
            LifetimeId::External {
                dev,
                ino,
                first_sequence,
            } => {
                let Some(classes) = required.lifetime_classes.get(&first_sequence) else {
                    return Err(format!(
                        "external lifetime at sequence {anchor} names an anchor with no permission decision: {first_sequence}"
                    ));
                };
                if !classes.contains(LifetimeClass::External) {
                    return Err(format!(
                        "external lifetime at sequence {anchor} names an anchor that cannot be external: {first_sequence}"
                    ));
                }
                if first_sequence > anchor {
                    return Err(format!(
                        "external lifetime at sequence {anchor} names a later anchor: {first_sequence}"
                    ));
                }
                let first = first_anchor.entry((dev, ino)).or_insert(anchor);
                if *first != first_sequence {
                    return Err(format!(
                        "external lifetime at sequence {anchor} names {first_sequence} as the first observation of inode {dev}:{ino}, but the stream's first is {first}"
                    ));
                }
            }
        }
    }
    Ok(())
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
                semantic: crate::FileWriteSemantic::Create,
            })),
        }
    }

    fn write_with(
        sequence: u64,
        pid: u32,
        path: &str,
        allows_create: Option<bool>,
        semantic: crate::FileWriteSemantic,
    ) -> EffectRecord {
        write_kind(
            sequence,
            pid,
            path,
            FileWriteKind::CreateOrModify,
            allows_create,
            semantic,
        )
    }

    fn write_kind(
        sequence: u64,
        pid: u32,
        path: &str,
        operation: FileWriteKind,
        allows_create: Option<bool>,
        semantic: crate::FileWriteSemantic,
    ) -> EffectRecord {
        EffectRecord {
            sequence,
            pid,
            effect: Effect::Write(WriteEffect::File(FileWrite {
                path: PathBuf::from(path),
                operation,
                allows_create,
                semantic,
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
                Some(LifetimeId::Created { sequence }),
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
                    transition: None,
                    access: AccessMode::Write,
                    credential: Hash::from(blake3::hash(b"c")),
                },
            ))),
        }
    }

    #[test]
    fn ordinary_and_observed_occurrences_reconcile() {
        let effects = vec![write(4, 11, "out"), observation(4, 11, "out")];
        let required = derive_required(&effects);
        let observed = derive_observed(&effects);
        assert_eq!(required.occurrences, observed.occurrences);
        // Set A names the process that owes an initial-umask observation; set B names only what
        // was observed. This stream records no `InitialUmask`, so B is empty here.
        assert!(required.initial_umask_processes.contains(&11));
        assert!(observed.initial_umask_processes.is_empty());
        // The ordinary stream cannot tell a create from a truncation of an existing file for the
        // first occurrence of a path, so it admits both classes; the observation names one.
        assert!(required.lifetime_classes[&4].contains(LifetimeClass::Created));
        assert_eq!(
            observed.lifetime_classes[&4],
            LifetimeClasses::one(LifetimeClass::Created)
        );
        assert!(required.operations[&4].contains(OperationClass::Create));
        assert_eq!(
            observed.operations[&4],
            OperationClasses::one(OperationClass::Create)
        );
        assert!(lifetime_consistency(&effects).is_ok());
    }

    #[test]
    fn created_lifetime_must_name_a_creation_anchor() {
        let mut effects = vec![write(4, 11, "out")];
        let mut observation_record = observation(4, 11, "out");
        if let Effect::Read(crate::ReadEffect::Permission(observation)) =
            &mut observation_record.effect
        {
            observation.id.lifetime = Some(LifetimeId::Created { sequence: 9 });
        }
        effects.push(observation_record);
        let reason = lifetime_consistency(&effects).unwrap_err();
        assert!(reason.contains("no permission decision"), "{reason}");
    }

    #[test]
    fn external_lifetime_must_name_the_first_observation_of_its_inode() {
        // Two truncating opens of a pre-existing file: both anchors admit an external lifetime.
        let mut first = observation(4, 11, "out");
        let mut second = observation(6, 11, "out");
        for record in [&mut first, &mut second] {
            if let Effect::Read(crate::ReadEffect::Permission(observation)) = &mut record.effect {
                observation.expectation = PermissionExpectation::ExistingWrite {
                    prestate: PathState::Absent,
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
                    access: AccessMode::Write,
                    credential: Hash::from(blake3::hash(b"c")),
                };
                observation.id.operation = ObligationKind::ExistingWrite;
                observation.id.lifetime = Some(LifetimeId::External {
                    dev: 8,
                    ino: 9,
                    first_sequence: 4,
                });
            }
        }
        // The second observation claims to be the first record of that inode: refused.
        if let Effect::Read(crate::ReadEffect::Permission(observation)) = &mut second.effect {
            observation.id.lifetime = Some(LifetimeId::External {
                dev: 8,
                ino: 9,
                first_sequence: 6,
            });
        }
        let existing = crate::FileWriteSemantic::ExistingWrite;
        let effects = vec![
            write_with(4, 11, "out", Some(false), existing),
            first.clone(),
            write_with(6, 11, "out", Some(false), existing),
            second.clone(),
        ];
        let reason = lifetime_consistency(&effects).unwrap_err();
        assert!(reason.contains("first observation"), "{reason}");
        if let Effect::Read(crate::ReadEffect::Permission(observation)) = &mut second.effect {
            observation.id.lifetime = Some(LifetimeId::External {
                dev: 8,
                ino: 9,
                first_sequence: 4,
            });
        }
        let effects = vec![
            write_with(4, 11, "out", Some(false), existing),
            first,
            write_with(6, 11, "out", Some(false), existing),
            second,
        ];
        assert!(lifetime_consistency(&effects).is_ok());
    }

    #[test]
    fn a_rename_continues_the_moved_lifetime() {
        let mut effects = vec![write(1, 11, "a")];
        effects.push(EffectRecord {
            sequence: 2,
            pid: 11,
            effect: Effect::Write(WriteEffect::File(FileWrite {
                path: PathBuf::from("a"),
                operation: crate::FileWriteKind::Delete,
                allows_create: None,
                semantic: crate::FileWriteSemantic::RenameSource,
            })),
        });
        effects.push(EffectRecord {
            sequence: 3,
            pid: 11,
            effect: Effect::Write(WriteEffect::File(FileWrite {
                path: PathBuf::from("b"),
                operation: crate::FileWriteKind::RenameDestination,
                allows_create: Some(true),
                semantic: crate::FileWriteSemantic::RenameDestination,
            })),
        });
        let required = derive_required(&effects);
        // The source was first touched by an `O_CREAT` write, so the stream can only establish
        // that it is the lifetime this execution created or continued; the destination must
        // inherit exactly that set rather than becoming a fresh external inode.
        assert!(required.lifetime_classes[&2].contains(LifetimeClass::Created));
        assert!(required.lifetime_classes[&3].contains(LifetimeClass::Created));
        assert_eq!(required.lifetime_classes[&2], required.lifetime_classes[&3]);
        assert!(required.operations[&2].contains(OperationClass::RenameSource));
        assert!(required.operations[&3].contains(OperationClass::RenameDestination));
    }

    #[test]
    fn a_metadata_change_is_its_own_operation_class() {
        let effects = vec![
            write(4, 11, "out"),
            write_with(
                5,
                11,
                "out",
                Some(false),
                crate::FileWriteSemantic::Metadata,
            ),
        ];
        let required = derive_required(&effects);
        // The captured semantic decides the class: a metadata write is exactly `Metadata`, and an
        // existing-file write is exactly `ExistingWrite`, even though both have the same ordinary
        // effect shape.
        assert_eq!(
            required.operations[&5].single(),
            Some(OperationClass::Metadata)
        );
        let existing = vec![
            write(4, 11, "out"),
            write_with(
                5,
                11,
                "out",
                Some(false),
                crate::FileWriteSemantic::ExistingWrite,
            ),
        ];
        assert_eq!(
            derive_required(&existing).operations[&5].single(),
            Some(OperationClass::ExistingWrite)
        );
    }

    /// The two classes the ordinary shape alone could not separate are separated by the captured
    /// semantic, so set A names exactly one class per anchor.
    #[test]
    fn a_captured_semantic_narrows_every_anchor_to_one_class() {
        let effects = vec![
            write(4, 11, "out"),
            write_with(
                5,
                11,
                "other",
                Some(false),
                crate::FileWriteSemantic::ExistingWrite,
            ),
            write_kind(
                6,
                11,
                "out",
                crate::FileWriteKind::Delete,
                None,
                crate::FileWriteSemantic::Delete,
            ),
        ];
        let required = derive_required(&effects);
        for (anchor, classes) in &required.operations {
            assert!(
                classes.single().is_some(),
                "anchor {anchor} still admits {classes:?}"
            );
        }
        assert_eq!(
            required.operations[&6].single(),
            Some(OperationClass::Delete)
        );
    }

    /// A record whose ordinary stream carries no semantic cannot distinguish the classes; the set
    /// is the old shape-derived union, which the completeness check refuses.
    #[test]
    fn an_unrecorded_semantic_leaves_an_indistinguishable_anchor() {
        let effects = vec![
            write(4, 11, "out"),
            write_with(
                5,
                11,
                "out",
                Some(false),
                crate::FileWriteSemantic::Unrecorded,
            ),
        ];
        let required = derive_required(&effects);
        assert_eq!(required.operations[&5].single(), None);
    }

    /// A captured creation cannot have continued an inherited inode, so its lifetime class is
    /// exactly `Created` rather than "either".
    #[test]
    fn a_captured_creation_admits_only_a_created_lifetime() {
        let effects = vec![write(4, 11, "out")];
        let required = derive_required(&effects);
        assert_eq!(
            required.lifetime_classes[&4],
            LifetimeClasses::one(LifetimeClass::Created)
        );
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
        assert_eq!(
            derive_required(&effects).occurrences,
            derive_observed(&effects).occurrences
        );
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
