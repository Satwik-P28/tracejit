mod cegar;
mod refinement;
mod registry;

pub use cegar::{
    attach_retest, classify_hole, minimize, refine, reject_if_unsafe_model, CounterexampleInput,
    DeploymentStatus, HoleKind, ObservedStep, ProposalAction, RefinementProposal,
};
pub use refinement::{
    directory_opened_refinement, getrusage_refinement_rejected, proposal_is_safe, run_cycle,
    Abstraction, Counterexample, MinimizedCounterexample, Observation, RefinementCycle,
    RefinementDecision, RetestResult,
};
pub use registry::{lookup_by_name, phase_e_registry, ModelStatus, SyscallRegistryEntry};

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::ffi::OsString;
use std::fmt::{Display, Formatter};
use std::path::{Path, PathBuf};
use std::str::FromStr;

#[derive(Clone, Copy, Debug, Eq, Hash, Ord, PartialEq, PartialOrd, Serialize, Deserialize)]
pub struct Hash([u8; 32]);

impl Hash {
    pub const fn new(bytes: [u8; 32]) -> Self {
        Self(bytes)
    }

    pub const fn as_bytes(&self) -> &[u8; 32] {
        &self.0
    }
}

impl Display for Hash {
    fn fmt(&self, f: &mut Formatter<'_>) -> std::fmt::Result {
        for byte in self.0 {
            write!(f, "{byte:02x}")?;
        }
        Ok(())
    }
}

#[derive(Debug, thiserror::Error)]
#[error("invalid BLAKE3 hash")]
pub struct ParseHashError;

impl FromStr for Hash {
    type Err = ParseHashError;

    fn from_str(value: &str) -> Result<Self, Self::Err> {
        if value.len() != 64 {
            return Err(ParseHashError);
        }
        let mut bytes = [0_u8; 32];
        for (index, byte) in bytes.iter_mut().enumerate() {
            *byte = u8::from_str_radix(&value[index * 2..index * 2 + 2], 16)
                .map_err(|_| ParseHashError)?;
        }
        Ok(Self(bytes))
    }
}

impl From<blake3::Hash> for Hash {
    fn from(value: blake3::Hash) -> Self {
        Self(*value.as_bytes())
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum DeterminismClass {
    Proven,
    Guarded,
    EmpiricallyStable,
    Unknown,
    Nondeterministic,
}

impl DeterminismClass {
    pub const fn cache_eligible(self) -> bool {
        matches!(self, Self::Proven | Self::Guarded)
    }
}

impl Display for DeterminismClass {
    fn fmt(&self, f: &mut Formatter<'_>) -> std::fmt::Result {
        let value = match self {
            Self::Proven => "PROVEN",
            Self::Guarded => "GUARDED",
            Self::EmpiricallyStable => "EMPIRICALLY_STABLE",
            Self::Unknown => "UNKNOWN",
            Self::Nondeterministic => "NONDETERMINISTIC",
        };
        f.write_str(value)
    }
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum Effect {
    Read(ReadEffect),
    Write(WriteEffect),
    Control(ControlEffect),
    Unknown(UnknownEffect),
}

impl Effect {
    pub fn properties(&self) -> EffectProperties {
        match self {
            Self::Read(ReadEffect::File(_))
            | Self::Read(ReadEffect::FileMetadata(_))
            | Self::Read(ReadEffect::DirectoryOpened(_))
            | Self::Read(ReadEffect::OutputPrestate(_))
            | Self::Read(ReadEffect::DirectoryEnumerated(_))
            | Self::Read(ReadEffect::FilesystemStats(_))
            | Self::Read(ReadEffect::InheritedStream(_))
            | Self::Read(ReadEffect::SymlinkMetadata(_))
            | Self::Read(ReadEffect::Symlink(_))
            | Self::Read(ReadEffect::Access(_))
            | Self::Read(ReadEffect::FailedOpen(_))
            | Self::Read(ReadEffect::DescriptorFlags(_))
            | Self::Read(ReadEffect::Environment(_))
            | Self::Read(ReadEffect::WorkingDirectory)
            | Self::Read(ReadEffect::KernelState(KernelStateRead::Hostname))
            | Self::Read(ReadEffect::KernelState(KernelStateRead::Identity)) => EffectProperties {
                observable: true,
                reversible: true,
                guardable: true,
                cache_key_relevant: true,
            },
            Self::Read(ReadEffect::ControlledEntropy(_)) => EffectProperties {
                observable: false,
                reversible: true,
                guardable: true,
                cache_key_relevant: true,
            },
            Self::Read(ReadEffect::ControlledRuntime(_)) => EffectProperties {
                observable: false,
                reversible: true,
                guardable: true,
                cache_key_relevant: true,
            },
            Self::Read(ReadEffect::Clock(_))
            | Self::Read(ReadEffect::Random(_))
            | Self::Read(ReadEffect::Network(_))
            | Self::Read(ReadEffect::KernelState(KernelStateRead::SystemInfo { .. }))
            | Self::Read(ReadEffect::KernelState(KernelStateRead::ProcessIdentity { .. })) => {
                EffectProperties {
                    observable: true,
                    reversible: false,
                    guardable: false,
                    cache_key_relevant: true,
                }
            }
            Self::Read(ReadEffect::KernelState(KernelStateRead::Proc(_))) => EffectProperties {
                observable: true,
                reversible: true,
                guardable: true,
                cache_key_relevant: true,
            },
            // Internal pipe traffic is a function of inputs that are already guarded, so it is
            // not a cache-key input of its own. The tracer refuses the execution when the
            // observed transfer was packetisation dependent.
            Self::Read(ReadEffect::Ipc(_)) => EffectProperties {
                observable: false,
                reversible: true,
                guardable: true,
                cache_key_relevant: false,
            },
            Self::Write(WriteEffect::File(_)) => EffectProperties {
                observable: true,
                reversible: true,
                guardable: false,
                cache_key_relevant: false,
            },
            Self::Control(ControlEffect::Spawn(_))
            | Self::Control(ControlEffect::Exec(_))
            | Self::Control(ControlEffect::Chdir(_)) => EffectProperties {
                observable: true,
                reversible: true,
                guardable: true,
                cache_key_relevant: true,
            },
            Self::Write(WriteEffect::Network(_))
            | Self::Write(WriteEffect::Ipc(_))
            | Self::Control(ControlEffect::Signal(_))
            | Self::Unknown(_) => EffectProperties {
                observable: true,
                reversible: false,
                guardable: false,
                cache_key_relevant: true,
            },
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct EffectProperties {
    pub observable: bool,
    pub reversible: bool,
    pub guardable: bool,
    pub cache_key_relevant: bool,
}

/// The only controlled-execution contract this version implements.
pub const ALLOCATOR_ENTROPY_CONTRACT: &str = "tracejit.allocator-entropy.v1";

/// Bytes supplied for allocator-internal entropy under that contract.
///
/// The value is fixed so that a trace recorded under the contract can be reproduced exactly.
/// glibc uses `tcache_key` in exactly two roles: `tcache_put` stores it in the `key` field of a
/// chunk being freed into a thread cache, and `_int_free` compares it there to decide whether to
/// scan the tcache list for a double free. It does not feed safe-linking (links are masked with
/// the chunk's own address, which is ASLR-derived) and it selects no allocation, so a fixed value
/// moves no heap object and changes no address. What does change is the `key` word of a freed
/// chunk's user area, which `tcache_get_n` zeroes again on allocation; reading it before writing
/// it is undefined behaviour, which the contract excludes (`docs/PHASE_Z_CONTRACT.md` §3.1). The
/// tracer admits the call only when the destination is a private writable mapping of the shared
/// library that issued it.
pub const ALLOCATOR_ENTROPY_VALUE: u64 = 0x9e37_79b9_7f4a_7c15;

/// An audited runtime call site the allocator-entropy contract may answer.
///
/// A profile is not a pattern: it names one exact build and the exact offsets and instruction
/// bytes of its allocator probe. Any other library, build or call site is refused, even if its
/// memory layout looks similar.
#[derive(Clone, Copy, Debug)]
pub struct AllocatorEntropyProfile {
    /// GNU build ID of the runtime library, hex encoded (as `readelf -n` prints it).
    pub build_id: &'static str,
    /// Offset at which the tracer reports the syscall stop, relative to the library's load base.
    /// On x86-64 this is the byte after the two-byte `syscall` instruction.
    pub site_offset: u64,
    /// Offset of the runtime's `tcache_key` in its writable data, relative to the load base.
    pub destination_offset: u64,
    /// The audited bytes ending at `site_offset`, i.e. the `syscall` instruction and the
    /// instructions immediately after it.
    pub site_signature: &'static [u8],
}

/// The audited profiles. Only these builds are admitted.
///
/// Each entry names one exact build and the exact instructions its allocator probe uses. The
/// destination is `tcache_key`: the kernel writes the eight random bytes straight into it, and the
/// only other writer is the same function's clock-derived fallback for a short read.
///
/// Attribution is not by symbol name — internal statics are stripped. In both audited images the
/// destination has exactly three uses, which is what `malloc/malloc.c` says the key has: the
/// initializer writes it (kernel write, or two stores on the clock path), four inlined `tcache_put`
/// sites store it into freed chunks, and `_int_free` compares it once. Safe-linking uses that same
/// region's `next` word with an address mask and never reads this slot.
///
/// `2.39-0ubuntu8.9` (build `a4a7992a8e66555c8141ab2a08a8465ff6e0ea65`): `syscall` at
/// `libc+0xa9e87`, execution resumes at `libc+0xa9e89`.
///
/// `2.39-0ubuntu8.12` (build `8cebda42d140fc2b09639f8b13a5d5f2e617ef09`): the same function,
/// shifted down 32 bytes by unrelated patches that shrank an earlier function in the image, so
/// `syscall` is at `libc+0xa9e67` and execution resumes at `libc+0xa9e69`. The destination and the
/// audited bytes are unchanged. See `docs/PHASE_Z_GLIBC_DIFF.md`.
pub const ALLOCATOR_ENTROPY_PROFILES: &[AllocatorEntropyProfile] = &[
    AllocatorEntropyProfile {
        build_id: "a4a7992a8e66555c8141ab2a08a8465ff6e0ea65",
        site_offset: 0xa9e89,
        destination_offset: 0x20b178,
        site_signature: &[0x0f, 0x05, 0x48, 0x8d, 0x5d, 0xd0, 0x48, 0x83, 0xf8, 0x08],
    },
    AllocatorEntropyProfile {
        build_id: "8cebda42d140fc2b09639f8b13a5d5f2e617ef09",
        site_offset: 0xa9e69,
        destination_offset: 0x20b178,
        site_signature: &[0x0f, 0x05, 0x48, 0x8d, 0x5d, 0xd0, 0x48, 0x83, 0xf8, 0x08],
    },
];

pub fn allocator_entropy_profile(build_id: &str) -> Option<&'static AllocatorEntropyProfile> {
    ALLOCATOR_ENTROPY_PROFILES
        .iter()
        .find(|profile| profile.build_id == build_id)
}

/// The syscall circumstances an audit derives from a runtime library's own bytes.
///
/// A profile *asserts* a destination and a request shape; this structure is what the library
/// actually encodes. Callers compare the two, so a profile whose claim has drifted from the code
/// is refused instead of trusted.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct AuditedEntropySite {
    /// Offset of the buffer the syscall writes into, relative to the library's load base.
    pub buffer_offset: u64,
    /// Number of bytes the audited instruction sequence asks for.
    pub length: u32,
    /// `getrandom` flags the audited instruction sequence passes.
    pub flags: u32,
}

/// Bytes the audited sequence requests, and the only request shape the contract admits.
pub const ADMITTED_ENTROPY_LENGTH: u32 = 8;
/// Flags the audited sequence passes (`GRND_NONBLOCK`).
pub const ADMITTED_ENTROPY_FLAGS: u32 = 1;

/// `mov $318, %eax` — the `getrandom` syscall number, immediately before the `syscall`.
const MOV_EAX_GETRANDOM: [u8; 5] = [0xb8, 0x3e, 0x01, 0x00, 0x00];
/// `lea disp32(%rip), %rdi` — the syscall's buffer argument, loaded from a static.
const LEA_RDI_RIP: [u8; 3] = [0x48, 0x8d, 0x3d];
/// `mov $8, %esi` — the requested length.
const MOV_ESI_LENGTH: [u8; 5] = [0xbe, 0x08, 0x00, 0x00, 0x00];
/// `mov $1, %edx` — `GRND_NONBLOCK`.
const MOV_EDX_NONBLOCK: [u8; 5] = [0xba, 0x01, 0x00, 0x00, 0x00];
/// How far before the syscall number the buffer load may appear.
const BUFFER_LOAD_WINDOW: usize = 48;

/// Re-derives the admitted syscall circumstances from the library image.
///
/// This is the admission rule's content, not a symbol-name match: the syscall number, the request
/// length, the flags and the destination are read from the instructions that will issue the call,
/// and the destination is computed from the buffer load's own RIP-relative displacement instead of
/// being compared with a hard-coded number. Anything unexpected — a different instruction shape, a
/// displaced buffer, a second candidate load, an out-of-range displacement — returns `None`, which
/// every caller must treat as "not admitted".
pub fn audited_allocator_site(
    library: &[u8],
    profile: &AllocatorEntropyProfile,
) -> Option<AuditedEntropySite> {
    // The reported stop is two bytes past the `syscall`; the signature starts with it.
    let syscall = usize::try_from(profile.site_offset.checked_sub(2)?).ok()?;
    let signature_end = syscall.checked_add(profile.site_signature.len())?;
    if library.get(syscall..signature_end) != Some(profile.site_signature) {
        return None;
    }
    let number_load = syscall.checked_sub(MOV_EAX_GETRANDOM.len())?;
    if library.get(number_load..syscall) != Some(&MOV_EAX_GETRANDOM[..]) {
        return None;
    }
    // The nearest buffer load before the syscall number. A window holding more than one candidate
    // is ambiguous: refuse rather than choose.
    let window = number_load.saturating_sub(BUFFER_LOAD_WINDOW)..number_load;
    let mut loads =
        window.filter(|at| library.get(*at..at + LEA_RDI_RIP.len()) == Some(&LEA_RDI_RIP[..]));
    let load = loads.next()?;
    if loads.next().is_some() {
        return None;
    }
    let displacement_at = load + LEA_RDI_RIP.len();
    let displacement = i32::from_le_bytes(
        library
            .get(displacement_at..displacement_at + 4)?
            .try_into()
            .ok()?,
    );
    // Effective address of the buffer. A RIP-relative operand is relative to the address of the
    // *next* instruction, so the base is the load address plus its full seven bytes. This is the
    // coordinate space the tracer records.
    let buffer_offset = (load as i64)
        .checked_add((LEA_RDI_RIP.len() + 4) as i64)?
        .checked_add(i64::from(displacement))?;
    let buffer_offset = u64::try_from(buffer_offset).ok()?;
    if buffer_offset != profile.destination_offset {
        return None;
    }
    // The audited sequence orders the request as `mov $1,%edx; mov $8,%esi; lea ...; mov
    // $318,%eax`. Requiring that exact adjacency rejects a build that reorders or replaces the
    // request instead of inferring intent from constants elsewhere in the window.
    let flags_load = load.checked_sub(MOV_EDX_NONBLOCK.len() + MOV_ESI_LENGTH.len())?;
    let length_load = load.checked_sub(MOV_ESI_LENGTH.len())?;
    if library.get(flags_load..length_load) != Some(&MOV_EDX_NONBLOCK[..])
        || library.get(length_load..load) != Some(&MOV_ESI_LENGTH[..])
    {
        return None;
    }
    Some(AuditedEntropySite {
        buffer_offset,
        length: ADMITTED_ENTROPY_LENGTH,
        flags: ADMITTED_ENTROPY_FLAGS,
    })
}

/// The compiler-runtime contract.
///
/// It fixes two *incidental* observations the audited GCC 13.3.0 toolchain makes about itself:
/// the assembly step's own elapsed CPU time and the compiler's available-memory picture. Neither
/// is an input the toolchain is asked to act on: `as` reads its time for `--statistics`, and
/// `cc1` sizes its garbage-collection heuristics from memory. Fixing them changes what timing and
/// memory introspection report; it is not native equivalence.
pub const COMPILER_RUNTIME_CONTRACT: &str = "tracejit.compiler-runtime.v1";

/// The fixed memory picture supplied to `cc1` under the contract.
pub const COMPILER_RUNTIME_SYSINFO_TOTALRAM: u64 = 16 * 1024 * 1024 * 1024;
pub const COMPILER_RUNTIME_SYSINFO_FREERAM: u64 = 8 * 1024 * 1024 * 1024;

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum ControlledRuntimeObservation {
    /// `getrusage(RUSAGE_SELF, ...)`, which binutils `as` reads for its own timing.
    GetrusageSelf,
    /// `sysinfo(...)`, which `cc1` reads to size its garbage collector.
    SysinfoMemory,
    /// `clock_gettime(CLOCK_MONOTONIC)`, which the driver reads for elapsed-time reporting.
    ClockMonotonic,
    /// `clock_gettime(CLOCK_REALTIME)`/`gettimeofday`, which can feed `__DATE__`/`__TIME__`.
    ClockRealtime,
}

impl ControlledRuntimeObservation {
    /// The payload identifier the guard compares; the full payload is derived from it.
    pub const fn value(self) -> u64 {
        match self {
            Self::GetrusageSelf | Self::ClockMonotonic | Self::ClockRealtime => 0,
            Self::SysinfoMemory => COMPILER_RUNTIME_SYSINFO_TOTALRAM,
        }
    }

    /// Number of bytes the kernel would have written.
    pub const fn length(self) -> u32 {
        match self {
            Self::GetrusageSelf => 144,
            Self::SysinfoMemory => 112,
            Self::ClockMonotonic | Self::ClockRealtime => 16,
        }
    }

    pub const fn name(self) -> &'static str {
        match self {
            Self::GetrusageSelf => "getrusage-self",
            Self::SysinfoMemory => "sysinfo-memory",
            Self::ClockMonotonic => "clock-monotonic",
            Self::ClockRealtime => "clock-realtime",
        }
    }
}

/// One audited compiler binary and the incidental observations it is allowed to receive.
///
/// The profile is an exact path plus build ID, matched against `/proc/<pid>/exe`. A different
/// compiler build, a wrapper script or a renamed binary fails closed and its observation stays an
/// ordinary effect, which refuses the execution.
#[derive(Clone, Copy, Debug)]
pub struct CompilerRuntimeProfile {
    pub executable: &'static str,
    pub build_id: &'static str,
    pub getrusage: bool,
    pub sysinfo: bool,
    pub clocks: bool,
}

pub const COMPILER_RUNTIME_PROFILES: &[CompilerRuntimeProfile] = &[
    CompilerRuntimeProfile {
        executable: "/usr/bin/x86_64-linux-gnu-gcc-13",
        build_id: "9ac130c81c026cf6204ff71a70b526667a09122f",
        getrusage: false,
        sysinfo: false,
        clocks: true,
    },
    CompilerRuntimeProfile {
        executable: "/usr/libexec/gcc/x86_64-linux-gnu/13/cc1",
        build_id: "32e37dd731113376ea74086d0a292046e09c1e92",
        getrusage: false,
        sysinfo: true,
        clocks: true,
    },
    CompilerRuntimeProfile {
        executable: "/usr/bin/x86_64-linux-gnu-as",
        build_id: "7fc854c85861e94ccc8725eb40d0cddd3d61fab9",
        getrusage: true,
        sysinfo: false,
        clocks: false,
    },
];

pub fn compiler_runtime_profile(
    executable: &Path,
    build_id: &str,
) -> Option<&'static CompilerRuntimeProfile> {
    COMPILER_RUNTIME_PROFILES
        .iter()
        .find(|profile| profile.build_id == build_id && executable == Path::new(profile.executable))
}

impl CompilerRuntimeProfile {
    pub const fn allows(self, observation: ControlledRuntimeObservation) -> bool {
        match observation {
            ControlledRuntimeObservation::GetrusageSelf => self.getrusage,
            ControlledRuntimeObservation::SysinfoMemory => self.sysinfo,
            ControlledRuntimeObservation::ClockMonotonic
            | ControlledRuntimeObservation::ClockRealtime => self.clocks,
        }
    }
}

/// Reads the GNU build ID note of an ELF64 little-endian shared object.
///
/// The build ID is the identity a profile is keyed by. It is deliberately not derived from a
/// pathname or a mapping name: the same library can be mapped under many names, and a different
/// library can be mapped under the same one.
pub fn elf_build_id(path: &std::path::Path) -> Option<String> {
    let bytes = std::fs::read(path).ok()?;
    if bytes.len() < 64 || &bytes[..4] != b"\x7fELF" || bytes[4] != 2 || bytes[5] != 1 {
        return None;
    }
    let u16_at = |at: usize| {
        bytes
            .get(at..at + 2)
            .map(|slice| u16::from_le_bytes([slice[0], slice[1]]))
    };
    let u32_at = |at: usize| {
        bytes
            .get(at..at + 4)
            .map(|slice| u32::from_le_bytes([slice[0], slice[1], slice[2], slice[3]]))
    };
    let u64_at = |at: usize| -> Option<u64> {
        bytes.get(at..at + 8).map(|slice| {
            u64::from_le_bytes([
                slice[0], slice[1], slice[2], slice[3], slice[4], slice[5], slice[6], slice[7],
            ])
        })
    };
    let program_offset = u64_at(0x20)? as usize;
    let entry_size = u16_at(0x36)? as usize;
    let entry_count = u16_at(0x38)? as usize;
    for index in 0..entry_count {
        let at = program_offset.checked_add(index.checked_mul(entry_size)?)?;
        if u32_at(at)? != 4 {
            continue;
        }
        let offset = u64_at(at + 8)? as usize;
        let size = u64_at(at + 32)? as usize;
        let note = bytes.get(offset..offset.checked_add(size)?)?;
        let mut cursor = 0usize;
        while cursor + 12 <= note.len() {
            let word = |base: usize| -> Option<u32> {
                note.get(base..base + 4)
                    .map(|slice| u32::from_le_bytes([slice[0], slice[1], slice[2], slice[3]]))
            };
            let namesz = word(cursor)? as usize;
            let descsz = word(cursor + 4)? as usize;
            let kind = word(cursor + 8)?;
            let name_start = cursor + 12;
            let name_end = name_start.checked_add(namesz)?;
            let desc_start = name_end.checked_add((4 - namesz % 4) % 4)?;
            let desc_end = desc_start.checked_add(descsz)?;
            if kind == 3 && note.get(name_start..name_end)?.starts_with(b"GNU") {
                let mut hex = String::with_capacity(descsz * 2);
                for byte in note.get(desc_start..desc_end)? {
                    hex.push_str(&format!("{byte:02x}"));
                }
                return Some(hex);
            }
            cursor = desc_end.checked_add((4 - descsz % 4) % 4)?;
        }
    }
    None
}

/// One `getrandom` result the controlled-execution contract supplied instead of the kernel.
///
/// The record pins the runtime library by content hash and the call site by module offset, so a
/// changed libc invalidates the entry. `observable` is false in the strict sense: the bytes are
/// written into the runtime's own allocator state, not into a caller buffer.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct ControlledEntropyRead {
    pub library: PathBuf,
    pub library_hash: Hash,
    /// Audited runtime build this call site belongs to. Empty on records written before the
    /// call-site profile existed; those records are refused rather than reinterpreted.
    #[serde(default)]
    pub build_id: String,
    /// Offset of the `syscall` instruction, relative to the library's load base.
    #[serde(default)]
    pub site_offset: u64,
    /// Offset of the runtime's allocator key, relative to the library's load base.
    #[serde(default)]
    pub destination_offset: u64,
    #[serde(default)]
    pub module_offset: u64,
    pub length: u32,
    pub flags: i32,
    pub value: u64,
    pub contract: String,
}

/// One incidental runtime observation the compiler profile supplied instead of the kernel.
///
/// The record names the exact binary that made the call. Validation re-derives the audited
/// profile from the recorded path and build ID, checks the admitted shape, and requires the file
/// to be byte-identical, so a replaced compiler refuses the record instead of reusing it.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct ControlledRuntimeRead {
    pub observation: ControlledRuntimeObservation,
    pub executable: PathBuf,
    pub executable_hash: Hash,
    pub build_id: String,
    pub length: u32,
    pub value: u64,
    pub contract: String,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum ReadEffect {
    File(FileRead),
    FileMetadata(FileMetadataRead),
    DirectoryOpened(DirectoryOpen),
    OutputPrestate(OutputPrestateRead),
    DirectoryEnumerated(DirectoryEnumerationRead),
    FilesystemStats(FilesystemStatsRead),
    InheritedStream(InheritedStreamRead),
    SymlinkMetadata(FileMetadataRead),
    Symlink(SymlinkRead),
    Access(AccessCheck),
    FailedOpen(FailedOpenRead),
    DescriptorFlags(DescriptorFlagsRead),
    Ipc(IpcRead),
    Environment(EnvironmentRead),
    WorkingDirectory,
    Clock(ClockKind),
    Random(RandomSource),
    ControlledEntropy(ControlledEntropyRead),
    ControlledRuntime(ControlledRuntimeRead),
    Network(NetworkRead),
    KernelState(KernelStateRead),
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum WriteEffect {
    File(FileWrite),
    Network(NetworkWrite),
    Ipc(IpcWrite),
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum ControlEffect {
    Spawn(ProcessSpawn),
    Exec(ProcessExec),
    Chdir(PathBuf),
    Signal(SignalEffect),
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct FileFingerprint {
    pub device: u64,
    pub inode: u64,
    pub size: u64,
    pub blocks: u64,
    pub block_size: u64,
    pub accessed_ns: i128,
    pub modified_ns: i128,
    pub changed_ns: i128,
    pub mode: u32,
    pub link_count: u64,
    pub uid: u32,
    pub gid: u32,
    pub device_id: u64,
}

impl FileFingerprint {
    pub const fn absent() -> Self {
        Self {
            device: u64::MAX,
            inode: u64::MAX,
            size: u64::MAX,
            blocks: u64::MAX,
            block_size: u64::MAX,
            accessed_ns: i128::MIN,
            modified_ns: i128::MIN,
            changed_ns: i128::MIN,
            mode: u32::MAX,
            link_count: u64::MAX,
            uid: u32::MAX,
            gid: u32::MAX,
            device_id: u64::MAX,
        }
    }

    /// The fields that decide a discretionary permission answer for this object.
    ///
    /// A denial is a function of who the object belongs to, what its mode bits say and which
    /// object a path resolves to. Timestamps, size, block counts and link counts do not enter
    /// that answer, so comparing them would refuse a cache hit for a change that cannot alter the
    /// denial (a sibling file in the same directory, for instance, moves the directory's
    /// timestamps without changing whether this process may create an entry in it). The tuple is
    /// compared exactly, including the inode, so a path that now resolves to a different object
    /// is withdrawn rather than re-explained.
    pub const fn permission_identity(&self) -> (u64, u64, u32, u32, u32) {
        (self.device, self.inode, self.mode, self.uid, self.gid)
    }

    /// Identity for a *denial* obligation: the permission identity plus the inode change time.
    ///
    /// `(device, inode)` alone does not name an object. A directory that is removed and recreated
    /// in place is commonly handed the freed inode number back, and if the recreated object also
    /// has the recorded mode and ownership, the permission identity is indistinguishable from the
    /// original. That is not hypothetical: the Phase 6 audit observed a replaced directory reuse
    /// the denied record. The change time is fresh on any new inode and also moves on a chmod,
    /// chown, link-count change or write, so an object that was touched at all is refused. A
    /// same-second recreation is not excluded by this alone, which is why the contract states the
    /// residual assumption instead of claiming identity is proven.
    pub const fn denial_identity(&self) -> (u64, u64, u32, u32, u32, i128) {
        (
            self.device,
            self.inode,
            self.mode,
            self.uid,
            self.gid,
            self.changed_ns,
        )
    }

    pub const fn is_absent(&self) -> bool {
        self.device == u64::MAX
            && self.inode == u64::MAX
            && self.size == u64::MAX
            && self.blocks == u64::MAX
            && self.block_size == u64::MAX
            && self.accessed_ns == i128::MIN
            && self.modified_ns == i128::MIN
            && self.changed_ns == i128::MIN
            && self.mode == u32::MAX
            && self.link_count == u64::MAX
            && self.uid == u32::MAX
            && self.gid == u32::MAX
            && self.device_id == u64::MAX
    }
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct FileRead {
    pub path: PathBuf,
    pub hash: Option<Hash>,
    pub fingerprint: Option<FileFingerprint>,
    /// True when this observation was taken by the tracer immediately before it recorded a
    /// `delete`/`rename` *destination* replacement of the same path, not by the traced program.
    ///
    /// The distinction matters for dependency reconstruction: a snapshot of the pre-state the
    /// same execution replaces later in the run cannot reach any observable effect, while a
    /// snapshot of a path the execution removes for good describes bytes the run destroyed and
    /// stays a dependency. The source side of a rename is never marked: those exact bytes are
    /// moved to the destination, which is restored from the cache, so they are content the
    /// execution carries into its output. Records written before this field existed deserialize
    /// as `false` and keep the stricter behaviour.
    #[serde(default)]
    pub prestate_snapshot: bool,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct FileMetadataRead {
    pub path: PathBuf,
    pub fingerprint: Option<FileFingerprint>,
    /// See [`FileRead::prestate_snapshot`]. Set on the metadata half of a pre-`delete`/
    /// pre-`rename` snapshot.
    #[serde(default)]
    pub prestate_snapshot: bool,
    /// True when the observing process is one of the audited compiler-runtime binaries.
    ///
    /// The contract may reclassify this observation only for such a process. An un-audited
    /// program keeps the ordinary metadata guard, including its negative (absent) form, so a
    /// program that stats its own output path cannot be reused across a presence change.
    #[serde(default)]
    pub audited_toolchain: bool,
}

/// What a write target looked like before the command replaced it.
///
/// Only the property that decides whether a write can succeed is retained. An absent path and a
/// writable regular file are the same class, because the audited compiler's own output may be the
/// pre-state it observes on a later run, and its artifact does not depend on the old bytes. A
/// directory, symlink, read-only file or special file is `Other` and is never reused: those states
/// change the write's outcome (a symlink could be repointed, a directory fails with `EISDIR`).
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum OutputPrestateClass {
    AbsentOrWritableFile,
    Other,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct OutputPrestateRead {
    pub path: PathBuf,
    pub class: OutputPrestateClass,
}

/// A directory the process opened without observing its metadata or its entries.
///
/// This is the observation a name-resolution base makes: `gzip` opens the input's parent directory
/// and then opens the basename relative to that descriptor. What such an open depends on is that the
/// path still names the same directory, with the permissions that let the recorded process open it.
/// It cannot observe the directory's timestamps, size, block count or link count, so recording a
/// full [`FileFingerprint`] here turned every create or delete in the directory — including the
/// command's own output — into an invalidation of an otherwise reusable execution.
///
/// A program that genuinely inspects directory metadata issues `stat`/`fstat`/`newfstatat`, which
/// are recorded separately as [`FileMetadataRead`] and still compare timestamps. A program that
/// enumerates the directory is refused, because entry sets are not modelled.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct DirectoryOpen {
    pub path: PathBuf,
    pub fingerprint: FileFingerprint,
    /// The open flags the program used. Validation reproduces the same access mode instead of
    /// assuming read permission: an `O_PATH` open needs only search permission on the path.
    #[serde(default)]
    pub flags: i32,
    /// Digest of the process credential set that performed the open.
    #[serde(default)]
    pub credential: Option<Hash>,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct SymlinkRead {
    pub path: PathBuf,
    pub target: Option<PathBuf>,
}

/// The exact bytes one `getdents64` call returned, with the buffer size that was requested.
///
/// Replaying a directory enumeration means asking the kernel for the same number of bytes at
/// the same stream position and requiring the same bytes back. Recording only a sorted set of
/// names would discard the order, the per-call boundaries, `d_off` cookies, `d_type`, `d_ino`
/// and the point at which a short read returned, all of which the program can observe.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct DirectoryEnumerationRequest {
    pub requested: u64,
    pub returned: Vec<u8>,
}

/// A directory enumeration the program performed, as a replayable byte-stream contract.
///
/// The tracer refuses the execution when the directory descriptor was not positioned at zero
/// when enumeration began, when the directory was seeked or duplicated in a way this model does
/// not track, or when the recorded stream is too large to keep in a cache record.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct DirectoryEnumerationRead {
    pub path: PathBuf,
    pub requests: Vec<DirectoryEnumerationRequest>,
    pub fingerprint: Option<FileFingerprint>,
    #[serde(default)]
    pub credential: Option<Hash>,
    #[serde(default)]
    pub mount_namespace: Option<NamespaceIdentity>,
}

/// The exact result of a `statfs`/`fstatfs` query.
///
/// Every field is kept, including the capacity fields that move as the filesystem is used. A
/// program may read any of them; pretending `f_bfree` is uninteresting would be an assumption
/// about the program, not a guard.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct FilesystemStats {
    pub f_type: i64,
    pub f_bsize: i64,
    pub f_blocks: u64,
    pub f_bfree: u64,
    pub f_bavail: u64,
    pub f_files: u64,
    pub f_ffree: u64,
    pub f_fsid: [i32; 2],
    pub f_namelen: i64,
    pub f_frsize: i64,
    pub f_flags: i64,
    pub f_spare: [i64; 4],
}

/// Which syscall produced a [`FilesystemStats`] observation.
///
/// `statfs` names a path and `fstatfs` names a descriptor; replaying one as the other would
/// answer a slightly different question, so the guard reproduces the recorded call shape.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum FilesystemStatsSource {
    Path,
    Descriptor,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct FilesystemStatsRead {
    pub path: PathBuf,
    pub source: FilesystemStatsSource,
    /// `None` when the kernel refused the query; `errno` then holds what the program observed.
    pub stats: Option<FilesystemStats>,
    pub errno: Option<i32>,
    /// Identity of the object the path resolved to when the query ran.
    pub fingerprint: Option<FileFingerprint>,
    #[serde(default)]
    pub credential: Option<Hash>,
    #[serde(default)]
    pub mount_namespace: Option<NamespaceIdentity>,
}

/// Identity of a mount namespace, taken from `/proc/<pid>/ns/mnt`.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct NamespaceIdentity {
    pub device: u64,
    pub inode: u64,
}

/// A read from an inherited regular-file descriptor, with the offset contract it carries.
///
/// The bytes are the descriptor target's content, which is guarded like any other file. The
/// offsets are not content: a reuse that did not consume the same bytes would leave the shared
/// open file description at a different position than a direct execution, which the caller can
/// observe afterwards. Reuse therefore requires the recorded start offset and reproduces the
/// recorded end offset.
///
/// `end_offset` is the final position, not necessarily the sum of the bytes read: a successful
/// `lseek` with `SEEK_SET`, `SEEK_CUR` or `SEEK_END` repositions the description, and `pread`
/// leaves it unchanged. Only the final position is caller-visible after the process exits, so the
/// model records that rather than the seek history.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct InheritedStreamRead {
    pub path: PathBuf,
    pub hash: Option<Hash>,
    pub fingerprint: Option<FileFingerprint>,
    pub start_offset: u64,
    pub end_offset: u64,
    pub bytes_read: u64,
}

/// A recorded permission check, stored verbatim so it can be re-evaluated instead of
/// approximated.
///
/// `access(2)` reports only success or an `errno`, and that answer depends on the caller's real
/// or effective credentials, every directory traversed on the way, POSIX ACLs, and mount
/// options. No content or metadata fingerprint reproduces it exactly, so the call itself is
/// kept and replayed as a predicate: reuse is allowed only when the kernel gives the same
/// answer now. The call has no side effects (it does not update `atime`), which is what makes
/// re-evaluation a valid guard rather than a second execution.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct AccessCheck {
    pub path: PathBuf,
    pub mode: i32,
    /// `AT_EACCESS` and `AT_SYMLINK_NOFOLLOW` are semantically significant and are preserved.
    pub flags: i32,
    /// `None` when the check succeeded, otherwise the exact `errno` the program observed.
    pub errno: Option<i32>,
    /// Digest of the caller's security identity when the check ran.
    ///
    /// Re-evaluating the call answers a question about *those* credentials. Asking it as a
    /// different user, group set or capability set can return the recorded answer for the wrong
    /// reason: root bypasses discretionary checks, so a revoked ACL looks unchanged to a replayed
    /// check running as root while a fresh run of the dropped-privilege program would now be
    /// denied. The guard therefore requires the replaying process to hold the same identity, and
    /// refuses otherwise instead of trusting the coincidence.
    #[serde(default)]
    pub credential: Option<Hash>,
}

/// Why a failed `open` failed, expressed as a property of discretionary access control.
///
/// The record keeps the state that made the call fail rather than the `errno` alone. Admission
/// requires that the recorded mode bits are *sufficient* to deny the request, which makes the
/// denial monotone: a POSIX access ACL can only widen a mode bit, so the absence of one (checked
/// when the record is made and again at replay) leaves the mode bits as the whole discretionary
/// answer; a process with an empty effective capability set cannot override them; and every
/// other refusal mechanism (a read-only mount, an immutable inode, an LSM, a seccomp filter, a
/// Landlock ruleset) can only add failures. Nothing is re-executed to test the denial, so a
/// validation cannot create the file it is asking about.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum DenialBasis {
    /// The target was absent and its parent directory denies creating an entry in it.
    ParentDirectory,
    /// The target exists and denies the requested access itself.
    TargetObject,
}

/// A failed `open`/`openat` whose failure is explained by discretionary access control.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct FailedOpenRead {
    pub path: PathBuf,
    /// The directory that would have contained the target.
    pub parent: PathBuf,
    /// The flags the program requested.
    pub flags: i32,
    /// The `errno` the program observed.
    pub errno: i32,
    pub basis: DenialBasis,
    /// The parent directory's exact metadata when the denial was recorded.
    pub parent_fingerprint: FileFingerprint,
    /// The target's exact metadata, or `None` when the target was absent.
    pub target_fingerprint: Option<FileFingerprint>,
    /// Digest of the identity the denial belongs to.
    pub credential: Option<Hash>,
}

/// Where the descriptor state a `fcntl` query observed came from.
///
/// The command's three standard descriptors do not have the same origin, and that difference
/// decides whether the observed value is an input or a constant of the tracer.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum DescriptorOrigin {
    /// Descriptor 0, inherited from whoever started TraceJIT: the same open file description a
    /// direct run would receive, so the observed value is an input and is re-observed on
    /// descriptor 0 of the replaying process.
    InheritedStdin,
    /// Descriptors 1 and 2, which TraceJIT replaces with the capture pipe it reads the command's
    /// output from. Their descriptor flags and access mode are fixed by that construction.
    TracerCapturePipe,
}

/// A `fcntl` query about a descriptor whose flags were previously unmodelled.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct DescriptorFlagsRead {
    pub fd: i32,
    /// The `fcntl` command (`F_GETFD`, `F_GETFL`, …).
    pub command: i32,
    /// The value the kernel returned.
    pub value: i64,
    pub origin: DescriptorOrigin,
    pub credential: Option<Hash>,
}

/// Bytes read from a pipe whose producer is part of the same traced execution.
///
/// Such a read is not a dependency on external state: the bytes are a function of inputs that are
/// already guarded. It is recorded for diagnostics, and the pipe's packetisation assumptions are
/// checked separately by the tracer, which refuses the execution when the observed transfer
/// pattern was schedule dependent.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct IpcRead {
    pub pipe: u64,
    pub description: String,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct EnvironmentRead {
    pub key: OsString,
    pub value: Option<OsString>,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum ClockKind {
    Realtime,
    Monotonic,
    Other(i32),
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum RandomSource {
    GetRandom,
    Device(PathBuf),
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct NetworkRead {
    pub operation: String,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum KernelStateRead {
    Proc(PathBuf),
    Hostname,
    Identity,
    SystemInfo { syscall: String },
    ProcessIdentity { syscall: String },
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct FileWrite {
    pub path: PathBuf,
    pub operation: FileWriteKind,
    pub allows_create: Option<bool>,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum FileWriteKind {
    CreateOrModify,
    RenameDestination,
    Delete,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct NetworkWrite {
    pub operation: String,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct IpcWrite {
    pub operation: String,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct ProcessSpawn {
    pub child_pid: u32,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct ProcessExec {
    pub path: PathBuf,
    pub hash: Option<Hash>,
    pub fingerprint: Option<FileFingerprint>,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct SignalEffect {
    pub signal: i32,
    pub target_pid: i64,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct UnknownEffect {
    pub syscall: Option<i64>,
    pub detail: String,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct EffectRecord {
    pub sequence: u64,
    pub pid: u32,
    pub effect: Effect,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct ExecutionMetadata {
    pub command: Vec<OsString>,
    pub started_unix_ms: u128,
    pub runtime_ns: u128,
    pub exit_code: i32,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct ProcessNode {
    pub pid: u32,
    pub parent_pid: Option<u32>,
    pub executable: Option<PathBuf>,
    pub exit_code: Option<i32>,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum DependencyKind {
    Reads,
    Writes,
    SpawnedBy,
    ExecutedBy,
    DependsOn,
    Unknown,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct DependencyEdge {
    pub from: String,
    pub to: String,
    pub kind: DependencyKind,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct Trace {
    pub execution: ExecutionMetadata,
    pub processes: Vec<ProcessNode>,
    pub effects: Vec<EffectRecord>,
    pub dependencies: Vec<DependencyEdge>,
}

impl Default for Trace {
    fn default() -> Self {
        Self {
            execution: ExecutionMetadata {
                command: Vec::new(),
                started_unix_ms: 0,
                runtime_ns: 0,
                exit_code: 0,
            },
            processes: Vec::new(),
            effects: Vec::new(),
            dependencies: Vec::new(),
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum InputDependency {
    Executable {
        path: PathBuf,
        expected_hash: Hash,
        fingerprint: Option<FileFingerprint>,
    },
    File {
        path: PathBuf,
        expected_hash: Hash,
        fingerprint: Option<FileFingerprint>,
    },
    Metadata {
        path: PathBuf,
        fingerprint: FileFingerprint,
    },
    /// A directory that was opened, without any of its metadata being observed.
    DirectoryOpened {
        path: PathBuf,
        fingerprint: FileFingerprint,
        #[serde(default)]
        flags: i32,
        #[serde(default)]
        credential: Option<Hash>,
    },
    /// The pre-state class of a path the command itself writes, observed by an audited
    /// compiler binary. Timestamps, size, inode and content are not part of it.
    OutputPrestate {
        path: PathBuf,
        class: OutputPrestateClass,
    },
    /// A directory whose entries were read, as an exact replayable byte stream.
    DirectoryEnumerated {
        path: PathBuf,
        requests: Vec<DirectoryEnumerationRequest>,
        fingerprint: Option<FileFingerprint>,
        credential: Option<Hash>,
        mount_namespace: Option<NamespaceIdentity>,
    },
    /// A `statfs`/`fstatfs` observation, replayed as the same kernel query.
    FilesystemStats {
        path: PathBuf,
        source: FilesystemStatsSource,
        stats: Option<FilesystemStats>,
        errno: Option<i32>,
        fingerprint: Option<FileFingerprint>,
        credential: Option<Hash>,
        mount_namespace: Option<NamespaceIdentity>,
    },
    /// An inherited regular-file descriptor read, with its offset contract.
    InheritedStream {
        path: PathBuf,
        expected_hash: Option<Hash>,
        fingerprint: Option<FileFingerprint>,
        start_offset: u64,
        end_offset: u64,
        bytes_read: u64,
    },
    SymlinkMetadata {
        path: PathBuf,
        fingerprint: FileFingerprint,
    },
    Symlink {
        path: PathBuf,
        target: Option<PathBuf>,
    },
    Access {
        path: PathBuf,
        mode: i32,
        flags: i32,
        errno: Option<i32>,
        #[serde(default)]
        credential: Option<Hash>,
    },
    /// A denied `open` whose failure the recorded discretionary state explains.
    FailedOpen {
        path: PathBuf,
        parent: PathBuf,
        flags: i32,
        errno: i32,
        basis: DenialBasis,
        parent_fingerprint: FileFingerprint,
        target_fingerprint: Option<FileFingerprint>,
        credential: Option<Hash>,
    },
    /// A `fcntl` query about a standard descriptor, replayed on the same descriptor.
    DescriptorFlags {
        fd: i32,
        command: i32,
        value: i64,
        origin: DescriptorOrigin,
        credential: Option<Hash>,
    },
    /// An incidental runtime observation that the compiler-runtime contract fixed.
    ControlledRuntime {
        observation: ControlledRuntimeObservation,
        executable: PathBuf,
        executable_hash: Hash,
        build_id: String,
        length: u32,
        value: u64,
        contract: String,
    },
    /// Runtime-internal entropy that a controlled-execution contract fixed.
    ControlledEntropy {
        library: PathBuf,
        library_hash: Hash,
        #[serde(default)]
        build_id: String,
        #[serde(default)]
        site_offset: u64,
        #[serde(default)]
        destination_offset: u64,
        #[serde(default)]
        module_offset: u64,
        length: u32,
        flags: i32,
        value: u64,
        contract: String,
    },
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct FileDescriptorIdentity {
    pub target: PathBuf,
    pub fingerprint: Option<FileFingerprint>,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct RuntimeIdentity {
    pub os: String,
    pub architecture: String,
    pub kernel_release: String,
    pub kernel_version: String,
    pub hostname: String,
    pub domain_name: String,
    pub uid: u32,
    pub euid: u32,
    pub gid: u32,
    pub egid: u32,
    pub stack_limit_soft: u64,
    pub stack_limit_hard: u64,
    /// The other inherited limits the compiler contract lets an audited toolchain query. They
    /// are part of the identity so a different limit is a different cache entry.
    #[serde(default)]
    pub nofile_limit_soft: u64,
    #[serde(default)]
    pub nofile_limit_hard: u64,
    #[serde(default)]
    pub as_limit_soft: u64,
    #[serde(default)]
    pub as_limit_hard: u64,
    #[serde(default)]
    pub rss_limit_soft: u64,
    #[serde(default)]
    pub rss_limit_hard: u64,
    pub stdin: FileDescriptorIdentity,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct ExecutionIdentity {
    pub executable_hash: Hash,
    pub argv: Vec<OsString>,
    pub cwd: PathBuf,
    #[serde(with = "os_map")]
    pub environment: BTreeMap<OsString, OsString>,
    pub input_dependencies: Vec<InputDependency>,
    pub runtime_identity: RuntimeIdentity,
}

mod os_map {
    use serde::{Deserialize, Deserializer, Serialize, Serializer};
    use std::collections::BTreeMap;
    use std::ffi::OsString;

    pub fn serialize<S>(
        values: &BTreeMap<OsString, OsString>,
        serializer: S,
    ) -> Result<S::Ok, S::Error>
    where
        S: Serializer,
    {
        values.iter().collect::<Vec<_>>().serialize(serializer)
    }

    pub fn deserialize<'de, D>(deserializer: D) -> Result<BTreeMap<OsString, OsString>, D::Error>
    where
        D: Deserializer<'de>,
    {
        Vec::<(OsString, OsString)>::deserialize(deserializer)
            .map(|values| values.into_iter().collect())
    }
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct Classification {
    pub class: DeterminismClass,
    pub reasons: Vec<String>,
}

pub fn reconstruct_dependencies(effects: &[EffectRecord]) -> Vec<InputDependency> {
    let first_writes = effects
        .iter()
        .filter_map(|record| match &record.effect {
            Effect::Write(WriteEffect::File(write)) => Some((write.path.clone(), record.sequence)),
            _ => None,
        })
        .fold(
            BTreeMap::<PathBuf, u64>::new(),
            |mut values, (path, sequence)| {
                values
                    .entry(path)
                    .and_modify(|existing| *existing = (*existing).min(sequence))
                    .or_insert(sequence);
                values
            },
        );
    // Which operation is the *last* write to each path. A path that ends the execution absent
    // (`Delete` last) is destroyed by the run: the bytes that existed beforehand are part of what
    // the run removed, and a record for it stays tied to them. A path the execution deletes and
    // then re-creates ends in the state the creator produced, so the pre-delete bytes cannot
    // reach any observable effect and must not be a dependency: keeping them would pin the
    // record to a pre-state the next run provably cannot have (the run itself replaced it).
    let mut last_write = BTreeMap::<PathBuf, (u64, FileWriteKind)>::new();
    for record in effects {
        if let Effect::Write(WriteEffect::File(write)) = &record.effect {
            let entry = last_write
                .entry(write.path.clone())
                .or_insert((record.sequence, write.operation));
            if record.sequence >= entry.0 {
                *entry = (record.sequence, write.operation);
            }
        }
    }
    let terminal_deletes = last_write
        .iter()
        .filter(|(_, (_, operation))| *operation == FileWriteKind::Delete)
        .map(|(path, _)| path.clone())
        .collect::<std::collections::BTreeSet<_>>();
    let mut files = BTreeMap::new();
    let mut executables = BTreeMap::new();
    let mut metadata = BTreeMap::new();
    let mut directory_opens = BTreeMap::new();
    let mut output_prestates = BTreeMap::<PathBuf, OutputPrestateClass>::new();
    let mut directory_enumerations = Vec::<DirectoryEnumerationRead>::new();
    let mut filesystem_stats = Vec::<FilesystemStatsRead>::new();
    let mut inherited_streams = BTreeMap::<PathBuf, InheritedStreamRead>::new();
    let mut symlink_metadata = BTreeMap::new();
    let mut symlinks = BTreeMap::new();
    let mut access = BTreeMap::<(PathBuf, i32, i32), (Option<i32>, Option<Hash>)>::new();
    let mut failed_opens = BTreeMap::<PathBuf, FailedOpenRead>::new();
    let mut descriptor_flags = BTreeMap::<(i32, i32), DescriptorFlagsRead>::new();
    let mut controlled_entropy = Vec::<ControlledEntropyRead>::new();
    let mut controlled_runtime = Vec::<ControlledRuntimeRead>::new();
    for record in effects {
        match &record.effect {
            Effect::Read(ReadEffect::File(read))
                if precedes_first_write(&first_writes, &read.path, record.sequence) =>
            {
                if read.prestate_snapshot && !terminal_deletes.contains(&read.path) {
                    // A superseded pre-state: the execution re-creates this path later. Only
                    // `delete` and rename *destination* snapshots are marked this way. A rename
                    // source arrives as an ordinary read because its bytes are moved into an
                    // output, so eliding it would restore bytes the next run never relocated.
                } else if let Some(hash) = read.hash {
                    files
                        .entry(read.path.clone())
                        .or_insert((hash, read.fingerprint.clone()));
                }
            }
            Effect::Read(ReadEffect::FileMetadata(read))
                if precedes_first_write(&first_writes, &read.path, record.sequence) =>
            {
                if read.prestate_snapshot && !terminal_deletes.contains(&read.path) {
                    // Same argument as the content snapshot above.
                } else if let Some(fingerprint) = &read.fingerprint {
                    metadata
                        .entry(read.path.clone())
                        .or_insert(fingerprint.clone());
                }
            }
            Effect::Read(ReadEffect::OutputPrestate(read)) => {
                output_prestates
                    .entry(read.path.clone())
                    .or_insert(read.class);
            }
            Effect::Read(ReadEffect::DirectoryOpened(read))
                if precedes_first_write(&first_writes, &read.path, record.sequence) =>
            {
                directory_opens.entry(read.path.clone()).or_insert((
                    read.fingerprint.clone(),
                    read.flags,
                    read.credential,
                ));
            }
            Effect::Read(ReadEffect::DirectoryEnumerated(read))
                if precedes_first_write(&first_writes, &read.path, record.sequence) =>
            {
                // Each distinct stream is a separate observation. Two enumerations of the same
                // directory can legitimately start at different times, so keeping only the first
                // would leave the second unguarded.
                if !directory_enumerations.contains(read) {
                    directory_enumerations.push(read.clone());
                }
            }
            Effect::Read(ReadEffect::FilesystemStats(read))
                if precedes_first_write(&first_writes, &read.path, record.sequence) =>
            {
                // Two identical queries collapse into one guard; two *different* observations
                // of the same path both stay, because a replay has to reproduce each one.
                if !filesystem_stats.contains(read) {
                    filesystem_stats.push(read.clone());
                }
            }
            Effect::Read(ReadEffect::InheritedStream(read))
                if precedes_first_write(&first_writes, &read.path, record.sequence) =>
            {
                inherited_streams
                    .entry(read.path.clone())
                    .or_insert_with(|| read.clone());
            }
            Effect::Read(ReadEffect::SymlinkMetadata(read))
                if precedes_first_write(&first_writes, &read.path, record.sequence) =>
            {
                if let Some(fingerprint) = &read.fingerprint {
                    symlink_metadata
                        .entry(read.path.clone())
                        .or_insert(fingerprint.clone());
                }
            }
            Effect::Read(ReadEffect::Symlink(read))
                if precedes_first_write(&first_writes, &read.path, record.sequence) =>
            {
                symlinks
                    .entry(read.path.clone())
                    .or_insert(read.target.clone());
            }
            Effect::Read(ReadEffect::Access(check))
                if precedes_first_write(&first_writes, &check.path, record.sequence) =>
            {
                access
                    .entry((check.path.clone(), check.mode, check.flags))
                    .or_insert((check.errno, check.credential));
            }
            // A denial is about a path the execution did *not* write, so it is always an input.
            // Repeated attempts on the same path collapse into one obligation.
            Effect::Read(ReadEffect::FailedOpen(read)) => {
                failed_opens
                    .entry(read.path.clone())
                    .or_insert(read.clone());
            }
            // The same query on the same descriptor answers the same question; the last answer
            // is the one the final decision used, but a record where two answers differ is a
            // descriptor that changed under the program and is left to the guard to compare.
            Effect::Read(ReadEffect::DescriptorFlags(read)) => {
                descriptor_flags
                    .entry((read.fd, read.command))
                    .or_insert(read.clone());
            }
            Effect::Read(ReadEffect::ControlledRuntime(read)) => {
                if !controlled_runtime.contains(read) {
                    controlled_runtime.push(read.clone());
                }
            }
            Effect::Read(ReadEffect::ControlledEntropy(read)) => {
                // Each distinct call site is a separate observation; two calls from the same site
                // with the same shape collapse into one guard.
                if !controlled_entropy.contains(read) {
                    controlled_entropy.push(read.clone());
                }
            }
            Effect::Control(ControlEffect::Exec(exec)) => {
                if let Some(hash) = exec.hash {
                    executables
                        .entry(exec.path.clone())
                        .or_insert((hash, exec.fingerprint.clone()));
                }
            }
            _ => {}
        }
    }
    for path in executables.keys() {
        files.remove(path);
    }
    let mut dependencies = files
        .into_iter()
        .map(
            |(path, (expected_hash, fingerprint))| InputDependency::File {
                path,
                expected_hash,
                fingerprint,
            },
        )
        .collect::<Vec<_>>();
    dependencies.extend(
        executables
            .into_iter()
            .map(
                |(path, (expected_hash, fingerprint))| InputDependency::Executable {
                    path,
                    expected_hash,
                    fingerprint,
                },
            ),
    );
    dependencies.extend(
        metadata
            .into_iter()
            .map(|(path, fingerprint)| InputDependency::Metadata { path, fingerprint }),
    );
    dependencies.extend(
        output_prestates
            .into_iter()
            .map(|(path, class)| InputDependency::OutputPrestate { path, class }),
    );
    dependencies.extend(directory_opens.into_iter().map(
        |(path, (fingerprint, flags, credential))| InputDependency::DirectoryOpened {
            path,
            fingerprint,
            flags,
            credential,
        },
    ));
    dependencies.extend(directory_enumerations.into_iter().map(|read| {
        InputDependency::DirectoryEnumerated {
            path: read.path,
            requests: read.requests,
            fingerprint: read.fingerprint,
            credential: read.credential,
            mount_namespace: read.mount_namespace,
        }
    }));
    dependencies.extend(filesystem_stats.into_iter().map(|read| {
        InputDependency::FilesystemStats {
            path: read.path,
            source: read.source,
            stats: read.stats,
            errno: read.errno,
            fingerprint: read.fingerprint,
            credential: read.credential,
            mount_namespace: read.mount_namespace,
        }
    }));
    dependencies.extend(inherited_streams.into_iter().map(|(path, read)| {
        InputDependency::InheritedStream {
            path,
            expected_hash: read.hash,
            fingerprint: read.fingerprint,
            start_offset: read.start_offset,
            end_offset: read.end_offset,
            bytes_read: read.bytes_read,
        }
    }));
    dependencies.extend(
        symlink_metadata
            .into_iter()
            .map(|(path, fingerprint)| InputDependency::SymlinkMetadata { path, fingerprint }),
    );
    dependencies.extend(
        symlinks
            .into_iter()
            .map(|(path, target)| InputDependency::Symlink { path, target }),
    );
    dependencies.extend(
        access
            .into_iter()
            .map(
                |((path, mode, flags), (errno, credential))| InputDependency::Access {
                    path,
                    mode,
                    flags,
                    errno,
                    credential,
                },
            ),
    );
    dependencies.extend(
        failed_opens
            .into_iter()
            .map(|(path, read)| InputDependency::FailedOpen {
                path,
                parent: read.parent,
                flags: read.flags,
                errno: read.errno,
                basis: read.basis,
                parent_fingerprint: read.parent_fingerprint,
                target_fingerprint: read.target_fingerprint,
                credential: read.credential,
            }),
    );
    dependencies.extend(descriptor_flags.into_values().map(|read| {
        InputDependency::DescriptorFlags {
            fd: read.fd,
            command: read.command,
            value: read.value,
            origin: read.origin,
            credential: read.credential,
        }
    }));
    dependencies.extend(controlled_entropy.into_iter().map(|read| {
        InputDependency::ControlledEntropy {
            library: read.library,
            library_hash: read.library_hash,
            build_id: read.build_id,
            site_offset: read.site_offset,
            destination_offset: read.destination_offset,
            module_offset: read.module_offset,
            length: read.length,
            flags: read.flags,
            value: read.value,
            contract: read.contract,
        }
    }));
    dependencies.extend(controlled_runtime.into_iter().map(|read| {
        InputDependency::ControlledRuntime {
            observation: read.observation,
            executable: read.executable,
            executable_hash: read.executable_hash,
            build_id: read.build_id,
            length: read.length,
            value: read.value,
            contract: read.contract,
        }
    }));
    dependencies
}

fn push_unique(reasons: &mut Vec<String>, reason: String) {
    if !reasons.contains(&reason) {
        reasons.push(reason);
    }
}

fn clock_name(kind: ClockKind) -> String {
    match kind {
        ClockKind::Realtime => "realtime".into(),
        ClockKind::Monotonic => "monotonic".into(),
        ClockKind::Other(id) => format!("clock {id}"),
    }
}

/// The discretionary permission bits the kernel would apply to a caller for a file whose mode is
/// `mode` and whose owner is `uid:gid`: bit 4 is read, 2 is write, 1 is search or execute.
///
/// This is the POSIX owner/group/other selection, for a caller with no effective capabilities.
/// It is not a complete permission model — ACLs narrow or widen it, mount options add failures,
/// and capabilities bypass it — which is why every caller of it also checks those preconditions
/// separately and treats a satisfied precondition as a *sufficient* reason to fail.
pub fn dac_permission_bits(
    mode: u32,
    uid: u32,
    gid: u32,
    euid: u32,
    egid: u32,
    groups: &[u32],
) -> u32 {
    if euid == uid {
        (mode >> 6) & 7
    } else if egid == gid || groups.contains(&gid) {
        (mode >> 3) & 7
    } else {
        mode & 7
    }
}

/// Creating an entry in a directory needs write **and** search permission on the directory.
pub fn dac_denies_create(
    mode: u32,
    uid: u32,
    gid: u32,
    euid: u32,
    egid: u32,
    groups: &[u32],
) -> bool {
    dac_permission_bits(mode, uid, gid, euid, egid, groups) & 0o3 != 0o3
}

/// Reading a file needs read permission on it.
pub fn dac_denies_read(
    mode: u32,
    uid: u32,
    gid: u32,
    euid: u32,
    egid: u32,
    groups: &[u32],
) -> bool {
    dac_permission_bits(mode, uid, gid, euid, egid, groups) & 0o4 == 0
}

/// Writing a file needs write permission on it.
pub fn dac_denies_write(
    mode: u32,
    uid: u32,
    gid: u32,
    euid: u32,
    egid: u32,
    groups: &[u32],
) -> bool {
    dac_permission_bits(mode, uid, gid, euid, egid, groups) & 0o2 == 0
}

fn random_name(source: &RandomSource) -> String {
    match source {
        RandomSource::GetRandom => "getrandom".into(),
        RandomSource::Device(path) => path.display().to_string(),
    }
}

fn precedes_first_write(
    first_writes: &BTreeMap<PathBuf, u64>,
    path: &std::path::Path,
    read_sequence: u64,
) -> bool {
    match first_writes.get(path) {
        Some(write_sequence) => read_sequence < *write_sequence,
        None => true,
    }
}

pub fn classify(effects: &[EffectRecord]) -> Classification {
    let mut unknown = Vec::new();
    let mut nondeterministic = Vec::new();
    for record in effects {
        match &record.effect {
            Effect::Unknown(effect) => unknown.push(effect.detail.clone()),
            Effect::Read(ReadEffect::Clock(kind)) => {
                push_unique(
                    &mut nondeterministic,
                    format!("process read system clock: {}", clock_name(*kind)),
                );
            }
            Effect::Read(ReadEffect::Random(source)) => {
                push_unique(
                    &mut nondeterministic,
                    format!("process read randomness via {}", random_name(source)),
                );
            }
            Effect::Read(ReadEffect::Network(effect)) => {
                push_unique(
                    &mut nondeterministic,
                    format!("process read network: {}", effect.operation),
                );
            }
            Effect::Read(ReadEffect::KernelState(KernelStateRead::SystemInfo { syscall })) => {
                push_unique(
                    &mut nondeterministic,
                    format!("process read system information via {syscall}"),
                );
            }
            Effect::Read(ReadEffect::KernelState(KernelStateRead::ProcessIdentity { syscall })) => {
                push_unique(
                    &mut nondeterministic,
                    format!("process read process identity via {syscall}"),
                );
            }
            Effect::Write(WriteEffect::Network(effect)) => {
                push_unique(
                    &mut nondeterministic,
                    format!("process wrote network: {}", effect.operation),
                );
            }
            Effect::Write(WriteEffect::Ipc(effect)) => {
                push_unique(
                    &mut nondeterministic,
                    format!("process wrote IPC: {}", effect.operation),
                );
            }
            Effect::Control(ControlEffect::Signal(effect)) => {
                push_unique(
                    &mut nondeterministic,
                    format!("process sent signal {}", effect.signal),
                );
            }
            _ => {}
        }
    }
    if !unknown.is_empty() {
        return Classification {
            class: DeterminismClass::Unknown,
            reasons: unknown,
        };
    }
    if !nondeterministic.is_empty() {
        return Classification {
            class: DeterminismClass::Nondeterministic,
            reasons: nondeterministic,
        };
    }
    Classification {
        class: DeterminismClass::Guarded,
        reasons: vec!["all observed dependencies are guardable or captured outputs".into()],
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;

    #[test]
    fn hash_round_trip() {
        let hash = Hash::from(blake3::hash(b"tracejit"));
        assert_eq!(hash.to_string().parse::<Hash>().unwrap(), hash);
    }

    fn file_read(path: &str, snapshot: bool) -> EffectRecord {
        EffectRecord {
            sequence: 0,
            pid: 1,
            effect: Effect::Read(ReadEffect::File(FileRead {
                path: PathBuf::from(path),
                hash: Some(Hash::from(blake3::hash(b"before"))),
                fingerprint: None,
                prestate_snapshot: snapshot,
            })),
        }
    }

    fn file_write(path: &str, operation: FileWriteKind, sequence: u64) -> EffectRecord {
        EffectRecord {
            sequence,
            pid: 1,
            effect: Effect::Write(WriteEffect::File(FileWrite {
                path: PathBuf::from(path),
                operation,
                allows_create: None,
            })),
        }
    }

    fn file_dependency(dependencies: &[InputDependency], path: &str) -> Option<Hash> {
        dependencies.iter().find_map(|dependency| match dependency {
            InputDependency::File {
                path: dependency_path,
                expected_hash,
                ..
            } if dependency_path == Path::new(path) => Some(*expected_hash),
            _ => None,
        })
    }

    #[test]
    fn superseded_delete_snapshot_is_not_an_input_dependency() {
        // The tracer's own pre-`unlink` snapshot of a path the execution then recreates describes
        // bytes that cannot reach the final state. Keeping it pinned every record to the object it
        // replaced, which cost one extra deoptimisation after every source edit.
        let effects = vec![
            file_read("unit.o", true),
            file_write("unit.o", FileWriteKind::Delete, 1),
            file_write("unit.o", FileWriteKind::CreateOrModify, 2),
        ];
        let dependencies = reconstruct_dependencies(&effects);
        assert_eq!(file_dependency(&dependencies, "unit.o"), None);
    }

    #[test]
    fn terminal_delete_snapshot_remains_an_input_dependency() {
        // The execution ends with the path absent: the removed bytes are part of what it did.
        let effects = vec![
            file_read("victim", true),
            file_write("victim", FileWriteKind::Delete, 1),
        ];
        let dependencies = reconstruct_dependencies(&effects);
        assert_eq!(
            file_dependency(&dependencies, "victim"),
            Some(Hash::from(blake3::hash(b"before")))
        );
    }

    #[test]
    fn a_program_read_before_a_replaced_delete_stays_guarded() {
        // A read the *program* performed is a real observation even though the path is recreated
        // later; only the tracer's own snapshot is dropped.
        let effects = vec![
            file_read("unit.o", false),
            file_write("unit.o", FileWriteKind::Delete, 1),
            file_write("unit.o", FileWriteKind::CreateOrModify, 2),
        ];
        let dependencies = reconstruct_dependencies(&effects);
        assert_eq!(
            file_dependency(&dependencies, "unit.o"),
            Some(Hash::from(blake3::hash(b"before")))
        );
    }

    #[test]
    fn a_rename_destination_prestate_is_elided_while_its_source_stays() {
        // Exactly the encoding the tracer emits for `rename(a, b)`: the source observation is an
        // ordinary content read (its bytes now live at `b`), the destination observation is the
        // pre-state the rename replaces.
        let effects = vec![
            file_read("a", false),
            file_read("b", true),
            file_write("a", FileWriteKind::Delete, 1),
            file_write("b", FileWriteKind::RenameDestination, 2),
        ];
        let dependencies = reconstruct_dependencies(&effects);
        assert_eq!(
            file_dependency(&dependencies, "a"),
            Some(Hash::from(blake3::hash(b"before")))
        );
        assert_eq!(file_dependency(&dependencies, "b"), None);
    }

    #[test]
    fn records_written_before_the_marker_existed_stay_strict() {
        // Old cache records carry no provenance field. They must deserialize to the stricter
        // reading (a tracer snapshot is an ordinary dependency), so an upgrade can never turn a
        // previously validated record into an elided one.
        let current = FileRead {
            path: PathBuf::from("unit.o"),
            hash: Some(Hash::from(blake3::hash(b"before"))),
            fingerprint: None,
            prestate_snapshot: false,
        };
        let mut encoded = serde_json::to_value(current).unwrap();
        assert!(encoded
            .as_object_mut()
            .unwrap()
            .remove("prestate_snapshot")
            .is_some());
        let decoded: Effect = serde_json::from_value(serde_json::json!({
            "Read": { "File": encoded }
        }))
        .unwrap();
        let Effect::Read(ReadEffect::File(read)) = &decoded else {
            panic!("expected a file read");
        };
        assert!(!read.prestate_snapshot);
        let effects = vec![
            EffectRecord {
                sequence: 0,
                pid: 1,
                effect: decoded,
            },
            file_write("unit.o", FileWriteKind::Delete, 1),
            file_write("unit.o", FileWriteKind::CreateOrModify, 2),
        ];
        assert_eq!(
            file_dependency(&reconstruct_dependencies(&effects), "unit.o"),
            Some(Hash::from(blake3::hash(b"before")))
        );
    }

    #[test]
    fn refusal_reasons_name_the_observed_syscall() {
        let effects = vec![
            EffectRecord {
                sequence: 0,
                pid: 1,
                effect: Effect::Read(ReadEffect::KernelState(KernelStateRead::ProcessIdentity {
                    syscall: "getpid".into(),
                })),
            },
            EffectRecord {
                sequence: 1,
                pid: 1,
                effect: Effect::Read(ReadEffect::KernelState(KernelStateRead::ProcessIdentity {
                    syscall: "getpid".into(),
                })),
            },
            EffectRecord {
                sequence: 2,
                pid: 1,
                effect: Effect::Read(ReadEffect::Random(RandomSource::GetRandom)),
            },
        ];
        let classification = classify(&effects);
        assert_eq!(classification.class, DeterminismClass::Nondeterministic);
        assert_eq!(
            classification.reasons,
            vec![
                "process read process identity via getpid".to_string(),
                "process read randomness via getrandom".to_string(),
            ]
        );
    }

    #[test]
    fn unknown_takes_precedence_over_nondeterminism() {
        let effects = vec![
            EffectRecord {
                sequence: 0,
                pid: 1,
                effect: Effect::Read(ReadEffect::Random(RandomSource::GetRandom)),
            },
            EffectRecord {
                sequence: 1,
                pid: 1,
                effect: Effect::Unknown(UnknownEffect {
                    syscall: Some(16),
                    detail: "ioctl".into(),
                }),
            },
        ];
        assert_eq!(classify(&effects).class, DeterminismClass::Unknown);
    }

    #[test]
    fn serialization_round_trip() {
        let effect = Effect::Read(ReadEffect::WorkingDirectory);
        let encoded = serde_json::to_vec(&effect).unwrap();
        assert_eq!(serde_json::from_slice::<Effect>(&encoded).unwrap(), effect);
    }

    #[test]
    fn ineligible_classes_never_claim_cache_eligibility() {
        assert!(!DeterminismClass::Unknown.cache_eligible());
        assert!(!DeterminismClass::Nondeterministic.cache_eligible());
        assert!(!DeterminismClass::EmpiricallyStable.cache_eligible());
        assert!(DeterminismClass::Guarded.cache_eligible());
        assert!(DeterminismClass::Proven.cache_eligible());
    }

    #[test]
    fn unknown_effect_classification_is_never_cache_eligible() {
        let effects = vec![EffectRecord {
            sequence: 0,
            pid: 1,
            effect: Effect::Unknown(UnknownEffect {
                syscall: Some(16),
                detail: "ioctl".into(),
            }),
        }];
        let classification = classify(&effects);
        assert_eq!(classification.class, DeterminismClass::Unknown);
        assert!(!classification.class.cache_eligible());
    }

    proptest::proptest! {
        #[test]
        fn hash_hex_round_trip(bytes in prop::array::uniform32(any::<u8>())) {
            let hash = Hash::new(bytes);
            let parsed: Hash = hash.to_string().parse().unwrap();
            prop_assert_eq!(parsed, hash);
        }

        #[test]
        fn hash_rejects_wrong_length(s in "[0-9a-f]{0,63}|[0-9a-f]{65,80}") {
            prop_assert!(s.parse::<Hash>().is_err());
        }

        #[test]
        fn hash_rejects_non_hex(s in "[g-zG-Z]{64}") {
            prop_assert!(s.parse::<Hash>().is_err());
        }

        #[test]
        fn effect_json_round_trip(
            detail in "[a-z]{1,16}",
            syscall in prop::option::of(0i64..512)
        ) {
            let effect = Effect::Unknown(UnknownEffect {
                syscall,
                detail: detail.clone(),
            });
            let encoded = serde_json::to_vec(&effect).unwrap();
            let decoded: Effect = serde_json::from_slice(&encoded).unwrap();
            prop_assert_eq!(decoded, effect);
        }

        #[test]
        fn random_or_clock_is_nondeterministic_not_eligible(
            use_clock in any::<bool>()
        ) {
            let effect = if use_clock {
                Effect::Read(ReadEffect::Clock(ClockKind::Realtime))
            } else {
                Effect::Read(ReadEffect::Random(RandomSource::GetRandom))
            };
            let classification = classify(&[EffectRecord {
                sequence: 0,
                pid: 1,
                effect,
            }]);
            prop_assert_eq!(classification.class, DeterminismClass::Nondeterministic);
            prop_assert!(!classification.class.cache_eligible());
        }
    }

    #[test]
    fn execution_identity_environment_round_trips_as_ordered_entries() {
        let identity = ExecutionIdentity {
            executable_hash: Hash::from(blake3::hash(b"binary")),
            argv: vec![OsString::from("command")],
            cwd: PathBuf::from("/work"),
            environment: BTreeMap::from([
                (OsString::from("A"), OsString::from("1")),
                (OsString::from("B"), OsString::from("2")),
            ]),
            input_dependencies: Vec::new(),
            runtime_identity: RuntimeIdentity {
                os: "Linux".into(),
                architecture: "x86_64".into(),
                kernel_release: "test".into(),
                kernel_version: "test-version".into(),
                hostname: "test".into(),
                domain_name: "test-domain".into(),
                uid: 1000,
                euid: 1000,
                gid: 1000,
                egid: 1000,
                stack_limit_soft: 8 * 1024 * 1024,
                stack_limit_hard: u64::MAX,
                nofile_limit_soft: 1024,
                nofile_limit_hard: 4096,
                as_limit_soft: u64::MAX,
                as_limit_hard: u64::MAX,
                rss_limit_soft: u64::MAX,
                rss_limit_hard: u64::MAX,
                stdin: FileDescriptorIdentity {
                    target: PathBuf::from("/dev/null"),
                    fingerprint: None,
                },
            },
        };
        let encoded = serde_json::to_vec(&identity).unwrap();
        assert_eq!(
            serde_json::from_slice::<ExecutionIdentity>(&encoded).unwrap(),
            identity
        );
    }

    const SYNTHETIC_SIGNATURE: &[u8] =
        &[0x0f, 0x05, 0x48, 0x8d, 0x5d, 0xd0, 0x48, 0x83, 0xf8, 0x08];
    const LOAD_AT: usize = 0x40;
    const BUFFER_AT: usize = 0xa0;

    /// The audited instruction sequence, assembled by hand.
    ///
    /// The admission rule is a property of instructions, so it can be falsified without owning any
    /// particular runtime image. Each test below breaks exactly one instruction and expects the
    /// whole site to be refused.
    fn synthetic() -> (Vec<u8>, AllocatorEntropyProfile) {
        let mut image = vec![0x90u8; 0x100];
        // `mov $1,%edx; mov $8,%esi; lea disp32(%rip),%rdi` — the audited order.
        image[LOAD_AT - 10..LOAD_AT - 5].copy_from_slice(&MOV_EDX_NONBLOCK);
        image[LOAD_AT - 5..LOAD_AT].copy_from_slice(&MOV_ESI_LENGTH);
        let displacement_at = LOAD_AT + LEA_RDI_RIP.len();
        let displacement = (BUFFER_AT as i64 - (displacement_at as i64 + 4)) as i32;
        image[LOAD_AT..displacement_at].copy_from_slice(&LEA_RDI_RIP);
        image[displacement_at..displacement_at + 4].copy_from_slice(&displacement.to_le_bytes());
        let mut at = displacement_at + 4;
        image[at..at + 5].copy_from_slice(&MOV_EAX_GETRANDOM);
        at += 5;
        image[at..at + SYNTHETIC_SIGNATURE.len()].copy_from_slice(SYNTHETIC_SIGNATURE);
        let profile = AllocatorEntropyProfile {
            build_id: "synthetic",
            site_offset: (at + 2) as u64,
            destination_offset: BUFFER_AT as u64,
            site_signature: SYNTHETIC_SIGNATURE,
        };
        (image, profile)
    }

    #[test]
    fn the_audited_sequence_derives_its_destination_from_the_instruction() {
        let (image, profile) = synthetic();
        assert_eq!(
            audited_allocator_site(&image, &profile),
            Some(AuditedEntropySite {
                buffer_offset: BUFFER_AT as u64,
                length: ADMITTED_ENTROPY_LENGTH,
                flags: ADMITTED_ENTROPY_FLAGS,
            })
        );
    }

    #[test]
    fn the_admitted_shape_constants_are_the_bytes_they_name() {
        // The length and flag constants and the instruction patterns that encode them are declared
        // separately, so this test keeps them from drifting apart.
        assert_eq!(u32::from(MOV_ESI_LENGTH[1]), ADMITTED_ENTROPY_LENGTH);
        assert_eq!(u32::from(MOV_EDX_NONBLOCK[1]), ADMITTED_ENTROPY_FLAGS);
        assert_eq!(MOV_EAX_GETRANDOM[1], 318u16.to_le_bytes()[0]);
        assert_eq!(&MOV_EAX_GETRANDOM[2..], &318u32.to_le_bytes()[1..]);
    }

    #[test]
    fn a_buffer_load_that_displaces_the_destination_is_refused() {
        let (mut image, profile) = synthetic();
        let displacement_at = LOAD_AT + LEA_RDI_RIP.len();
        let wrong = (BUFFER_AT as i64 + 8 - (displacement_at as i64 + 4)) as i32;
        image[displacement_at..displacement_at + 4].copy_from_slice(&wrong.to_le_bytes());
        assert_eq!(audited_allocator_site(&image, &profile), None);
    }

    #[test]
    fn a_different_request_length_is_refused() {
        let (mut image, profile) = synthetic();
        image[LOAD_AT - 5 + 1] = 16;
        assert_eq!(audited_allocator_site(&image, &profile), None);
    }

    #[test]
    fn a_missing_nonblock_flag_is_refused() {
        let (mut image, profile) = synthetic();
        image[LOAD_AT - 10 + 1] = 0;
        assert_eq!(audited_allocator_site(&image, &profile), None);
    }

    #[test]
    fn a_reordered_request_is_refused() {
        // The same two immediates, swapped: the bytes are present in the window but not in the
        // audited order relative to the buffer load.
        let (mut image, profile) = synthetic();
        image.copy_within(LOAD_AT - 10..LOAD_AT - 5, LOAD_AT - 5);
        image.copy_within(LOAD_AT - 5..LOAD_AT, LOAD_AT - 10);
        assert_eq!(audited_allocator_site(&image, &profile), None);
    }

    #[test]
    fn a_different_syscall_number_is_refused() {
        let (mut image, profile) = synthetic();
        let at = profile.site_offset as usize - 2 - MOV_EAX_GETRANDOM.len() + 1;
        image[at] = 0x9d;
        assert_eq!(audited_allocator_site(&image, &profile), None);
    }

    #[test]
    fn a_changed_suffix_is_refused() {
        let (mut image, profile) = synthetic();
        let syscall = profile.site_offset as usize - 2;
        image[syscall + SYNTHETIC_SIGNATURE.len() - 1] = 0x09;
        assert_eq!(audited_allocator_site(&image, &profile), None);
    }

    #[test]
    fn an_ambiguous_buffer_load_window_is_refused() {
        let (mut image, profile) = synthetic();
        // A second `lea disp32(%rip), %rdi` between the audited one and the syscall number.
        let at = LOAD_AT + LEA_RDI_RIP.len() + 4 + 2;
        image[at..at + LEA_RDI_RIP.len()].copy_from_slice(&LEA_RDI_RIP);
        assert_eq!(audited_allocator_site(&image, &profile), None);
    }

    #[test]
    fn a_profile_that_asserts_the_wrong_destination_is_refused() {
        let (image, mut profile) = synthetic();
        profile.destination_offset = BUFFER_AT as u64 + 0x10;
        assert_eq!(audited_allocator_site(&image, &profile), None);
    }

    /// Manual check against a real runtime image.
    ///
    /// `TRACEJIT_AUDIT_LIBC=/path/to/libc.so.6 cargo test -p tracejit-effects -- --ignored
    /// audited_sites_match_a_reference_library --nocapture`
    #[test]
    #[ignore]
    fn audited_sites_match_a_reference_library() {
        let path = std::env::var("TRACEJIT_AUDIT_LIBC")
            .expect("set TRACEJIT_AUDIT_LIBC to the runtime library under audit");
        let image = std::fs::read(&path).unwrap();
        let build_id = elf_build_id(std::path::Path::new(&path)).expect("build id note");
        let profile = allocator_entropy_profile(&build_id).expect("an audited build");
        let site = audited_allocator_site(&image, profile).expect("the audited call site");
        eprintln!(
            "RESULT {path} build {build_id} buffer {:#x} length {} flags {}",
            site.buffer_offset, site.length, site.flags
        );
        assert_eq!(site.buffer_offset, profile.destination_offset);
    }
}
