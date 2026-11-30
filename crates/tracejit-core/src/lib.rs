mod admission_research;
mod certificate;

pub use admission_research::{
    compare_policies, expected_benefit, held_out_matrix, prefer_simpler, simulate, PolicyOutcome,
    ResearchPolicy, WorkloadStep, HIT_COST_FLOOR_NS as RESEARCH_HIT_COST_FLOOR_NS,
};
pub use certificate::{
    certificate_from_record, issue_certificate, parse_certificate, seal_certificate,
    verify_certificate, verify_certificate_strict, CertificateError, ClaimStrength,
    ReuseCertificate, VerificationMode, VerificationReport, REUSE_CERTIFICATE_SCHEMA,
};

use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::ffi::{OsStr, OsString};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Instant;
use tracejit_cache::{
    now_unix_ms, output_from_path, AdmissionCost, Cache, CacheDecision, CacheError, ContractTier,
    DecisionRecord, NegativeCache, NegativeReason, ObservationModel, OutputKind, StoredExecution,
    CONTRACT_VERSION,
};
use tracejit_effects::{
    classify, reconstruct_dependencies, DeterminismClass, Effect, EffectRecord, EnvironmentRead,
    ExecutionIdentity, FileWriteKind, Hash, InputDependency, ReadEffect, RuntimeIdentity, Trace,
    WriteEffect,
};
use tracejit_guards::{
    apply_inherited_stream_offsets, canonical_hash, compile_guards, current_runtime_identity,
    hash_file, inherited_descriptor_beyond_stdin, validate_all, verify_inherited_stream_offsets,
    GuardError, GuardMode, GuardReport,
};
use tracejit_sandbox::{capabilities, SandboxPolicy};
pub use tracejit_trace::Contract;
use tracejit_trace::{probe_ptrace, trace_command, TraceError, TraceOutcome, TraceRequest};

#[derive(Debug, thiserror::Error)]
pub enum CoreError {
    #[error(transparent)]
    Cache(#[from] CacheError),
    #[error(transparent)]
    Guard(#[from] GuardError),
    #[error(transparent)]
    Trace(#[from] TraceError),
    #[error("command is empty")]
    EmptyCommand,
    #[error("target binary not found: {0:?}")]
    TargetNotFound(OsString),
    #[error("output cannot be captured safely: {0}")]
    UnsafeOutput(PathBuf),
    #[error(transparent)]
    Io(#[from] std::io::Error),
    #[error("unsupported reuse request: {0}")]
    UnsupportedReuse(String),
}

/// What this invocation is allowed to *do*, separate from whether a hit is economically worth
/// pursuing (`Admission`).
///
/// Phase 7 left conditional reuse as the default, which meant an ordinary invocation silently
/// assumed the target's only observable nondeterminism was syscall-mediated. Phase 8 makes replay
/// an explicit choice: the default is `Native`, and every other mode names the contract it claims.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub enum ReuseMode {
    /// Run the command directly. No trace, no lookup, no record.
    #[default]
    Native,
    /// Trace and store, but never replay. This is the recording mode: it produces evidence for a
    /// contract review without authorizing reuse.
    Discover,
    /// Replay under the caller's declared, unverified assumption that observations are
    /// syscall-mediated. Requires explicit selection.
    Conditional,
    /// Replay only inside a reviewed workload contract (`--contract`).
    Audited,
    /// Replay only when the sandbox was actually installed (`--enforce`).
    Enforced,
    /// Research-only reuse: conditional mechanics, a distinct cache identity, and no certified
    /// claim in any output.
    Empirical,
}

impl ReuseMode {
    pub fn id(self) -> &'static str {
        match self {
            Self::Native => "native",
            Self::Discover => "discover",
            Self::Conditional => "conditional",
            Self::Audited => "audited",
            Self::Enforced => "enforced",
            Self::Empirical => "empirical",
        }
    }

    /// Whether this mode can serve a cached result at all. `Native` and `Discover` cannot.
    pub fn may_replay(self) -> bool {
        !matches!(self, Self::Native | Self::Discover)
    }

    /// The tier a record written under this mode claims.
    pub fn tier(self) -> ContractTier {
        match self {
            Self::Audited => ContractTier::Audited,
            Self::Enforced => ContractTier::Enforced,
            Self::Native | Self::Discover | Self::Conditional | Self::Empirical => {
                ContractTier::Conditional
            }
        }
    }

    pub fn describe(self) -> &'static str {
        match self {
            Self::Native => "native: no reuse was requested",
            Self::Discover => "discover: recorded, replay not authorized",
            Self::Conditional => "conditional: replay assumes syscall-mediated observations",
            Self::Audited => "audited: replay is limited to the named workload contract",
            Self::Enforced => "enforced: replay requires the sandbox to be installed",
            Self::Empirical => "empirical: research-only reuse, never certified",
        }
    }
}

#[derive(Clone, Debug)]
pub struct RunOptions {
    pub command: Vec<OsString>,
    pub guard_mode: GuardMode,
    pub enforce: bool,
    pub cache_root: PathBuf,
    /// `None` is native guarded execution. A contract deliberately fixes selected environmental
    /// nondeterminism and is part of the cache identity, so native and controlled entries never
    /// share a record.
    pub contract: Option<tracejit_trace::Contract>,
    pub admission: Admission,
    /// Which observation model this invocation requires. `SyscallMediated` is the default and the
    /// only model the engine can police. `Strict` requires a property the engine cannot establish,
    /// so it refuses reuse entirely rather than claiming more than it can prove.
    pub observation_model: ObservationModel,
    /// What this invocation may do. `Native` runs the command and nothing else; replay requires an
    /// explicit mode, so no ordinary invocation silently assumes a contract.
    pub reuse: ReuseMode,
    /// Digest of the project configuration file that selected this policy, if any. It joins the
    /// reuse identity so a changed configuration cannot reach records written under another one.
    pub policy_digest: Option<[u8; 32]>,
}

impl RunOptions {
    /// The strongest tier an invocation with these options can establish, before any execution.
    ///
    /// It follows the requested mode, not the presence of a flag: `--enforce` on a `conditional`
    /// invocation does not raise its ceiling, because the caller did not ask for enforced reuse.
    pub fn tier_ceiling(&self) -> ContractTier {
        match self.reuse {
            ReuseMode::Audited => ContractTier::Audited,
            ReuseMode::Enforced => ContractTier::Enforced,
            _ => ContractTier::Conditional,
        }
    }
}

/// When a command is worth tracing and caching at all.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq, Serialize, Deserialize)]
pub enum Admission {
    /// Trace and store every invocation, then reuse when the guards pass. Historical behaviour.
    #[default]
    Always,
    /// Measure before committing, then trace when one trace can plausibly repay itself and
    /// observed invalidations have not outnumbered the hits they replaced. The first invocation
    /// always runs directly.
    Auto,
    /// Phase 2H's policy: measure, then trace when `direct >= 2 x max(hit, 6 ms)`.
    AutoLegacy,
    /// Never trace or reuse; run the command directly.
    Never,
}

/// A hit costs process startup, identity, SQLite lookup, guards and restoration. A command whose
/// native runtime is below this is not worth caching even if it would always hit.
///
/// Public so the admission test can state the rule in the same units the policy uses instead of
/// hard-coding a millisecond value next to a wall-clock assumption about the host.
pub const HIT_COST_FLOOR_NS: u64 = 6_000_000;
/// Stale cost samples are discarded rather than trusted forever.
const ADMISSION_SAMPLE_TTL_MS: u128 = 30 * 24 * 60 * 60 * 1000;

/// Whether this invocation consults and populates the negative admission store.
///
/// `always` keeps its documented meaning (trace every invocation); `never` runs nothing but the
/// command. The economic policies are the ones that are allowed to skip discovery.
fn negative_admission_enabled(options: &RunOptions) -> bool {
    matches!(options.admission, Admission::Auto | Admission::AutoLegacy)
}

fn admission_is_profitable(cost: &AdmissionCost) -> bool {
    let hit = cost.hit_ns.max(HIT_COST_FLOOR_NS);
    cost.direct_ns >= hit.saturating_mul(2)
}

/// Whether continuing to trace this identity can repay itself.
///
/// Two measured quantities, both stored: a direct run must be at least twice the floor-or-observed
/// hit cost, so one hit can pay for a trace; and hits plus one must exceed invalidations, so an
/// identity whose inputs are edited before every run stops paying for traces it cannot reuse. The
/// Phase 2J ablation found the previous smoothed three-invocation model indistinguishable from the
/// Phase 2H threshold, so the extra arithmetic and horizon constant were removed.
fn admission_is_worth_tracing(cost: &AdmissionCost) -> bool {
    admission_is_profitable(cost) && cost.hits.saturating_add(1) > cost.deopts
}

/// Test-only TOCTOU injection for the validate→restore window.
///
/// When `TRACEJIT_TEST_PRE_RESTORE_MUTATE_PATH` is set to an absolute path, the hit path
/// overwrites that file immediately before the pre-restore guard pass. Production runs must leave
/// the variable unset. This exists so integration tests can prove the pass fails closed without
/// relying on a flaky external race.
mod toctou {
    use std::ffi::OsString;
    use std::fs;
    use std::path::Path;

    /// Test-only: mutate a dependency before the candidate's cached streams are loaded.
    ///
    /// This sits in the window the first validation pass used to cover, so it models the class
    /// Phase X newly accepts. With `TRACEJIT_TEST_PRE_LOAD_RESTORE_HEX` set, the mutated content
    /// is immediately put back, which models a change that is reverted before the surviving pass:
    /// that hit must be served, and its bytes must equal native execution.
    pub fn maybe_test_mutate_before_load() {
        mutate(
            std::env::var_os("TRACEJIT_TEST_PRE_LOAD_MUTATE_PATH"),
            "TRACEJIT_TEST_PRE_LOAD_RESTORE_HEX",
        );
    }

    /// Test-only: mutate a dependency immediately before the surviving guard pass.
    pub fn maybe_test_mutate_before_validation() {
        mutate(
            std::env::var_os("TRACEJIT_TEST_PRE_RESTORE_MUTATE_PATH"),
            "TRACEJIT_TEST_PRE_RESTORE_RESTORE_HEX",
        );
    }

    fn mutate(value: Option<OsString>, restore_variable: &str) {
        let Some(value) = value else {
            return;
        };
        let path = Path::new(&value);
        if !path.is_absolute() {
            return;
        }
        let _ = fs::write(path, b"TOCTOU-MUTATED\n");
        if let Some(hex) = std::env::var_os(restore_variable) {
            if let Some(bytes) = decode_hex(&hex.to_string_lossy()) {
                let _ = fs::write(path, bytes);
            }
        }
    }

    fn decode_hex(text: &str) -> Option<Vec<u8>> {
        let text = text.trim();
        if text.is_empty() || text.len() % 2 != 0 {
            return None;
        }
        (0..text.len())
            .step_by(2)
            .map(|at| u8::from_str_radix(text.get(at..at + 2)?, 16).ok())
            .collect()
    }
}

/// Typestate for the cache-hit path: cached bytes are not exposable until guards and artifacts
/// have both been admitted. The stages cannot be skipped or reordered at the call site.
mod reuse_hit {
    use tracejit_guards::GuardReport;

    pub struct GuardsPassed {
        guards: GuardReport,
    }

    pub struct ArtifactsVerified {
        guards: GuardReport,
        stdout: Vec<u8>,
        stderr: Vec<u8>,
    }

    /// Cached stdout/stderr/exit/files may be returned only through this token.
    pub struct ExposableHit {
        pub guards: GuardReport,
        pub stdout: Vec<u8>,
        pub stderr: Vec<u8>,
    }

    impl GuardsPassed {
        pub fn admit(guards: GuardReport) -> Result<Self, GuardReport> {
            if guards.failure.is_some() {
                Err(guards)
            } else {
                Ok(Self { guards })
            }
        }

        pub fn with_verified_streams(self, stdout: Vec<u8>, stderr: Vec<u8>) -> ArtifactsVerified {
            ArtifactsVerified {
                guards: self.guards,
                stdout,
                stderr,
            }
        }
    }

    impl ArtifactsVerified {
        /// Call only after `restore_outputs` succeeded and inherited-stream offsets applied.
        pub fn expose_after_restore(self) -> ExposableHit {
            ExposableHit {
                guards: self.guards,
                stdout: self.stdout,
                stderr: self.stderr,
            }
        }

        pub fn into_guards(self) -> GuardReport {
            self.guards
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub enum RunKind {
    Executed,
    Reused,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct EffectCounts {
    pub reads: usize,
    pub writes: usize,
    pub controls: usize,
    pub unknown: usize,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct RunReport {
    pub execution_id: String,
    pub kind: RunKind,
    pub cache_decision: Option<CacheDecision>,
    pub decision_reason: Option<String>,
    pub classification: DeterminismClass,
    pub eligible_for_reuse: bool,
    pub runtime_ns: u128,
    pub baseline_runtime_ns: u128,
    pub process_count: usize,
    pub effect_counts: EffectCounts,
    pub irreversible_effect_count: usize,
    pub dependency_count: usize,
    pub output_count: usize,
    pub guards: Option<GuardReport>,
    pub reasons: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub contract: Option<String>,
    /// What this report's result establishes. Always present, so a reader is never left to infer
    /// a guarantee from the absence of a label.
    pub contract_tier: ContractTier,
    pub observation_model: ObservationModel,
    #[serde(skip)]
    pub stdout: Vec<u8>,
    #[serde(skip)]
    pub stderr: Vec<u8>,
    pub exit_code: i32,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub phases: Option<PhaseTimings>,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct PhaseTimings {
    pub process_startup_ns: u64,
    pub cli_parse_ns: u64,
    pub identity_prepare_ns: u64,
    pub cache_prepare_ns: u64,
    pub sqlite_open_ns: u64,
    pub sqlite_schema_ns: u64,
    pub lookup_key_ns: u64,
    pub sqlite_query_ns: u64,
    pub record_decode_ns: u64,
    pub guard_validation_ns: u64,
    /// Time spent in any additional validation pass between the first candidate check and the
    /// restore. Zero when the run validates once.
    #[serde(default)]
    pub guard_recheck_ns: u64,
    pub cas_restore_ns: u64,
    pub stdio_replay_ns: u64,
    pub decision_persist_ns: u64,
    pub present_ns: u64,
    /// Opt-in per-guard cost profile (`TRACEJIT_GUARD_PROFILE=1`). Present only when the
    /// instrumentation was enabled for this run.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub guard_profile: Option<tracejit_guards::GuardProfile>,
}

pub fn phase_timing_enabled() -> bool {
    std::env::var_os("TRACEJIT_PHASE_TIMING").is_some_and(|value| value == "1")
}

pub fn start_ticks_from_stat(stat: &str) -> Option<u64> {
    let (_, rest) = stat.rsplit_once(')')?;
    rest.split_whitespace().nth(19)?.parse().ok()
}

pub fn process_startup_ns() -> u64 {
    #[cfg(target_os = "linux")]
    {
        let Ok(stat) = fs::read_to_string("/proc/self/stat") else {
            return 0;
        };
        let Some(start_ticks) = start_ticks_from_stat(&stat) else {
            return 0;
        };
        let ticks = unsafe { libc::sysconf(libc::_SC_CLK_TCK) };
        if ticks <= 0 {
            return 0;
        }
        let mut now = libc::timespec {
            tv_sec: 0,
            tv_nsec: 0,
        };
        if unsafe { libc::clock_gettime(libc::CLOCK_BOOTTIME, &mut now) } != 0 {
            return 0;
        }
        let now_ns = (now.tv_sec as u64)
            .saturating_mul(1_000_000_000)
            .saturating_add(now.tv_nsec as u64);
        let start_ns = start_ticks.saturating_mul(1_000_000_000) / ticks as u64;
        now_ns.saturating_sub(start_ns)
    }
    #[cfg(not(target_os = "linux"))]
    {
        0
    }
}

/// Run one request with a cache connection this call owns.
///
/// This is the ordinary entry point; it opens and closes the cache for a single request.
pub fn run(options: RunOptions) -> Result<RunReport, CoreError> {
    run_inner(options, None)
}

/// Run one request against a cache connection the caller already opened.
///
/// Only the connection is amortized. The request still performs its own identity hashing,
/// lookup, guard pass and restore, and no other state survives from one call to the next, so a
/// shared session cannot widen what a record is allowed to authorize.
pub fn run_in_session(options: RunOptions, cache: &mut Cache) -> Result<RunReport, CoreError> {
    run_inner(options, Some(cache))
}

fn run_inner(options: RunOptions, shared: Option<&mut Cache>) -> Result<RunReport, CoreError> {
    let timing = phase_timing_enabled();
    let mark = Instant::now();

    // Replay is opt-in. `Native` is the default and the command simply runs; a caller who wants
    // reuse names the contract it claims, and a mode whose precondition is absent fails loudly
    // rather than silently downgrading to something weaker.
    match options.reuse {
        ReuseMode::Native => {
            return run_native_bypass(&options, "native mode: no reuse requested");
        }
        ReuseMode::Audited if options.contract.is_none() => {
            return Err(CoreError::UnsupportedReuse(
                "audited reuse requires --contract <id>; no reviewed contract was named".into(),
            ));
        }
        ReuseMode::Enforced if !options.enforce => {
            return Err(CoreError::UnsupportedReuse(
                "enforced reuse requires --enforce; no sandbox would be installed".into(),
            ));
        }
        _ => {}
    }

    // Strict observation model: the engine has no mechanism that establishes "only
    // syscall-mediated observations were made", so it refuses to reuse anything. The command
    // still runs, natively and unobserved, rather than being blocked.
    if options.observation_model == ObservationModel::Strict {
        return run_native_bypass(
            &options,
            "strict observation model: reuse requires a property this engine cannot establish",
        );
    }

    // Negative admission is consulted before any identity hashing or SQLite work, so a bypass
    // costs process startup plus one small file read. It may only recommend native execution:
    // the bypass path below exposes no cached byte and runs no guard.
    //
    // It belongs to the *economic* policies. `always` is documented as "trace and store every
    // invocation" and keeps that meaning; changing it would silently drop the per-run diagnostic
    // reasons a user sees on an ineligible command.
    if negative_admission_enabled(&options) {
        let now_ms = u64::try_from(now_unix_ms()).unwrap_or(u64::MAX);
        if let Some(key) = advisory_identity(
            &options.command,
            options.contract,
            options.observation_model,
        ) {
            let negatives = NegativeCache::open(&options.cache_root);
            if let Some(entry) = negatives.lookup(&key, now_ms) {
                if entry.may_bypass(now_ms) {
                    let _ = negatives.note_bypass(&key, now_ms);
                    return run_native_bypass(&options, entry.reason.describe());
                }
            }
        }
    }

    let prepared = PreparedExecution::new(
        &options.command,
        options.contract,
        options.observation_model,
        options.tier_ceiling(),
        negative_admission_enabled(&options),
        options.reuse,
        options.policy_digest,
    )?;
    let identity_prepare_ns = phase_elapsed(timing, mark);
    // A session hands in an already-open cache. A cache that cannot be opened is a failure either
    // way; the borrowed and owned paths differ only in who closes the connection.
    let mut opened_cache;
    let cache: &mut Cache = match shared {
        Some(cache) => cache,
        None => {
            opened_cache = Cache::open(&options.cache_root)?;
            &mut opened_cache
        }
    };
    let open = cache.open_timings;
    let mark = Instant::now();
    let lookup_key = prepared.lookup_key()?;
    let lookup_key_ns = phase_elapsed(timing, mark);
    // Discover records what a trace observes and never replays it. The lookup is skipped here, by
    // construction, rather than by a later filter: a mode that cannot replay must not depend on
    // the hit path's candidate logic to keep it from replaying.
    if options.reuse == ReuseMode::Discover {
        return execute_and_store(
            prepared,
            cache,
            lookup_key,
            None,
            Some("discover mode: recorded, replay not authorized".into()),
            None,
        );
    }
    // The first scan runs before Cache::open so internal cache fds cannot pollute the answer.
    // Re-scan afterwards: if Cache::open (or anything else) left a non-CLOEXEC descriptor above
    // stderr, the child would inherit it even though the preflight said the table was clean.
    let inherited_descriptor = match prepared.inherited_descriptor {
        Some(fd) => Some(fd),
        None => match inherited_descriptor_beyond_stdin() {
            Ok(fd) => fd,
            Err(error) => {
                let reason = format!(
                    "inherited descriptor enumeration failed after cache open ({error}); reuse refused"
                );
                return run_direct(
                    &prepared,
                    cache,
                    lookup_key,
                    &reason,
                    options.contract,
                    Some(NegativeReason::UnsupportedSemantics),
                );
            }
        },
    };
    if let Some(fd) = inherited_descriptor {
        // The traced child would inherit this descriptor, but its open-description state and
        // offset are not part of the cache identity. Even if the recorded run observed EOF, a
        // later run could substitute a readable source at the same number. Refuse before lookup
        // so no existing record can be used and no new record is written.
        let reason =
            format!("inherited descriptor {fd} beyond stdin is not modelled; reuse refused");
        return run_direct(
            &prepared,
            cache,
            lookup_key,
            &reason,
            options.contract,
            Some(NegativeReason::UnsupportedSemantics),
        );
    }
    // A leftover restore-intent means a prior HIT apply was hard-killed mid-rename. Workspace
    // bytes may be mixed; refuse HIT and re-execute rather than exposing a partial restore as
    // success. Soft rollback clears the intent itself, so this path is for hard interruption.
    if cache.has_interrupted_restore() {
        let _ = cache.consume_interrupted_restore();
        let reason =
            "previous multi-output restore was interrupted; refusing HIT until a clean execution"
                .into();
        return execute_and_store(prepared, cache, lookup_key, None, Some(reason), None);
    }
    let candidates = cache.find_candidates(lookup_key)?;
    let query = cache.last_query();
    let started = Instant::now();
    let mut phases = PhaseTimings {
        identity_prepare_ns,
        cache_prepare_ns: open.prepare_ns,
        sqlite_open_ns: open.sqlite_open_ns,
        sqlite_schema_ns: open.schema_ns,
        lookup_key_ns,
        sqlite_query_ns: query.query_ns,
        record_decode_ns: query.decode_ns,
        ..PhaseTimings::default()
    };

    // Cost-aware admission. `Always` keeps the historical behaviour. `Auto` learns the direct
    // runtime before it pays for a trace, so a command that cannot repay a hit never pays for one.
    // Admission needs to inspect classifications. Keep the fast `always` path lazy: a stable
    // newest-first hit can stop after decoding one candidate, while `auto` pays for the complete
    // view it actually uses.
    let decoded_for_admission = if options.admission != Admission::Always {
        candidates
            .iter()
            .filter_map(|candidate| candidate.decode())
            .collect::<Vec<_>>()
    } else {
        Vec::new()
    };

    if options.admission != Admission::Always {
        let reusable = decoded_for_admission.iter().any(|candidate| {
            candidate.classification.cache_eligible()
                && candidate.contract.as_deref() == options.contract.map(|contract| contract.id())
        });
        let mut run_without_cache = options.admission == Admission::Never;
        let mut reason = "admission policy disabled caching for this run";
        // `None` means "do not write a negative entry": either caching is disabled entirely, or
        // the policy has not measured the command yet and must not pre-empt its own measurement.
        let mut negative_reason: Option<NegativeReason> = None;
        let measuring = matches!(options.admission, Admission::Auto | Admission::AutoLegacy);
        if measuring && !reusable {
            // A record that was classified ineligible has already answered the question: tracing
            // this identity again cannot produce a reusable entry, so pay for it once, not forever.
            if !decoded_for_admission.is_empty()
                && decoded_for_admission
                    .iter()
                    .all(|candidate| !candidate.classification.cache_eligible())
            {
                run_without_cache = true;
                reason = "admission policy: the recorded classification is not eligible for reuse";
                // The class is known here, so the entry is precise rather than economic.
                negative_reason =
                    decoded_for_admission.iter().find_map(|candidate| {
                        match candidate.classification {
                            DeterminismClass::Nondeterministic => {
                                Some(NegativeReason::KnownNondeterminism)
                            }
                            DeterminismClass::Unknown | DeterminismClass::EmpiricallyStable => {
                                Some(NegativeReason::UnsupportedSemantics)
                            }
                            DeterminismClass::Proven | DeterminismClass::Guarded => None,
                        }
                    });
            }
        }
        if measuring && !reusable && !run_without_cache {
            // A changed executable, environment or contract is a different identity, so it has its
            // own (usually absent) cost sample and is re-examined from scratch.
            let cost = cache.admission_cost(lookup_key)?.filter(|cost| {
                now_unix_ms().saturating_sub(cost.updated_ms) <= ADMISSION_SAMPLE_TTL_MS
            });
            match cost {
                None => {
                    run_without_cache = true;
                    reason = "admission policy is measuring this command before deciding whether to cache";
                }
                Some(cost) => {
                    let profitable = match options.admission {
                        Admission::AutoLegacy => admission_is_profitable(&cost),
                        _ => admission_is_worth_tracing(&cost),
                    };
                    if !profitable {
                        run_without_cache = true;
                        reason = "admission policy estimates that a trace cannot repay itself for this identity";
                        negative_reason = Some(NegativeReason::PoorExpectedReuse);
                    }
                }
            }
        }
        if run_without_cache {
            return run_direct(
                &prepared,
                cache,
                lookup_key,
                reason,
                options.contract,
                negative_reason,
            );
        }
    }

    let mut last_guard_report = None;
    let mut last_deopt_reason = None;
    let mut enforcement_candidate = None;

    for encoded in candidates {
        let mark = Instant::now();
        let Some(mut candidate) = encoded.decode() else {
            continue;
        };
        phases.record_decode_ns = phases
            .record_decode_ns
            .saturating_add(phase_elapsed(timing, mark));
        if candidate.contract.as_deref() != options.contract.map(|contract| contract.id()) {
            continue;
        }
        // Contract identity is checked again, independently of the lookup key. The key already
        // separates contract version, tier ceiling and observation model, but a hand-edited or
        // transplanted record must not be able to claim a tier the current invocation cannot
        // establish, or an observation model nobody established.
        if candidate.contract_version != CONTRACT_VERSION
            || candidate.contract_tier > prepared.tier_ceiling
            || !candidate
                .observation_model
                .satisfies(options.observation_model)
        {
            if last_deopt_reason.is_none() {
                last_deopt_reason = Some(format!(
                    "record {} was written under contract v{} {} ({}) and cannot be served under v{} {} ({})",
                    candidate.id,
                    candidate.contract_version,
                    candidate.contract_tier,
                    candidate.observation_model,
                    CONTRACT_VERSION,
                    prepared.tier_ceiling,
                    options.observation_model,
                ));
            }
            continue;
        }
        let can_reuse = candidate.classification.cache_eligible()
            && (!options.enforce || candidate.classification == DeterminismClass::Proven);
        if !can_reuse {
            if options.enforce
                && candidate.classification == DeterminismClass::Guarded
                && enforcement_candidate.is_none()
            {
                enforcement_candidate = Some(candidate);
            }
            continue;
        }

        // Test-only injection point in the window the removed first pass used to cover.
        toctou::maybe_test_mutate_before_load();

        // Load and verify both stream objects before restoring any output. A corrupt stdout
        // object used to be discovered after files had already been replaced, which forced a
        // retrace from a workspace the command did not start with. Nothing observable is exposed
        // here: the bytes are plain locals until the guard pass below admits this candidate.
        let mark = Instant::now();
        let loaded = cache.get_bytes(candidate.stdout).and_then(|stdout| {
            cache
                .get_bytes(candidate.stderr)
                .map(|stderr| (stdout, stderr))
        });
        phases.stdio_replay_ns = phase_elapsed(timing, mark);
        let (stdout, stderr) = match loaded {
            Ok(streams) => streams,
            Err(CacheError::CorruptObject { hash }) => {
                if last_deopt_reason.is_none() {
                    last_deopt_reason = Some(format!("cached object {hash} is corrupt; retracing"));
                }
                continue;
            }
            Err(error) => return Err(error.into()),
        };

        if let Err(error) = verify_inherited_stream_offsets(&candidate.guards) {
            if last_deopt_reason.is_none() {
                last_deopt_reason = Some(format!(
                    "inherited stream offset could not be reproduced ({error}); retracing"
                ));
            }
            continue;
        }

        // Exactly one guard pass per candidate, immediately before any workspace mutation.
        //
        // It used to run twice: once before the stream objects were loaded, and once here. The
        // first pass could only shorten a window the second pass already covered, while doubling
        // every `stat`, `open`, `read` and content hash on the hit path (Phase X measured about
        // 45 ms of a 130 ms warm hit). Dropping it does not weaken the contract: the surviving
        // pass observes the same inputs at the same point, adjacent to the restore, and the
        // typestate below still refuses to attach cached streams unless the pass succeeded. The
        // residual race during the restore itself stays the documented V1 limitation.
        toctou::maybe_test_mutate_before_validation();
        let mark = Instant::now();
        let guards = validate_all(&candidate.guards, options.guard_mode);
        phases.guard_validation_ns = phases
            .guard_validation_ns
            .saturating_add(phase_elapsed(timing, mark));
        let admitted = match reuse_hit::GuardsPassed::admit(guards) {
            Ok(admitted) => admitted,
            Err(failed) => {
                if last_guard_report.is_none() {
                    last_guard_report = Some(failed);
                }
                continue;
            }
        };
        let verified = admitted.with_verified_streams(stdout, stderr);

        // Outputs are staged and every object is verified before any destination is mutated, so a
        // corrupt object or precondition failure stops here without changing the workspace.
        let mark = Instant::now();
        let restore = cache.restore_outputs(&candidate.outputs);
        phases.cas_restore_ns = phase_elapsed(timing, mark);
        match restore {
            Ok(()) => {
                // A cached execution that read an inherited regular file advanced the caller's
                // shared open file description. The probe above established that this seek is
                // reproducible; reproduce it before reporting the hit.
                if let Err(error) = apply_inherited_stream_offsets(&candidate.guards) {
                    let guards = verified.into_guards();
                    candidate.last_decision = DecisionRecord {
                        decision: CacheDecision::Deoptimized,
                        reason: format!(
                            "inherited stream offset could not be reproduced ({error}); retracing"
                        ),
                        guard_failure: None,
                        decided_unix_ms: now_unix_ms(),
                    };
                    cache.put_execution(&candidate)?;
                    return execute_and_store(
                        prepared,
                        cache,
                        lookup_key,
                        Some(guards),
                        Some(
                            "inherited stream state could not be reproduced; the execution was retraced"
                                .into(),
                        ),
                        None,
                    );
                }
                // Typestate gate: streams become exposable only after restore + offset apply.
                let hit = verified.expose_after_restore();
                let runtime_ns = started.elapsed().as_nanos();
                // The cost history exists for the admission policy. `always` never consults it,
                // so writing a row on every one of its hits is pure warm path cost; `never` never
                // reaches a hit. Skip the read and upsert.
                if options.admission != Admission::Always {
                    cache.record_admission(
                        lookup_key,
                        u64::try_from(candidate.baseline_runtime_ns).unwrap_or(u64::MAX),
                        0,
                        Some(u64::try_from(runtime_ns).unwrap_or(u64::MAX)),
                        false,
                        false,
                    )?;
                }
                let persist_decision = candidate.last_decision.decision != CacheDecision::Reused;
                candidate.last_decision = DecisionRecord {
                    decision: CacheDecision::Reused,
                    reason: "all guards passed and cached outputs were restored".into(),
                    guard_failure: None,
                    decided_unix_ms: now_unix_ms(),
                };
                if persist_decision {
                    let mark = Instant::now();
                    cache.put_execution(&candidate)?;
                    phases.decision_persist_ns = phase_elapsed(timing, mark);
                }
                // Optional reuse certificate for independent structural verification. Emission
                // never strengthens the runtime claim beyond CheckedByVerifier.
                maybe_write_certificate(&candidate, Some(&hit.guards), CacheDecision::Reused);
                let mut report = report_from_record(
                    &candidate,
                    RunKind::Reused,
                    runtime_ns,
                    Some(hit.guards),
                    hit.stdout,
                    hit.stderr,
                );
                if timing {
                    report.phases = Some(phases);
                }
                return Ok(report);
            }
            Err(CacheError::CorruptObject { hash }) => {
                if last_deopt_reason.is_none() {
                    last_deopt_reason = Some(format!("cached object {hash} is corrupt; retracing"));
                }
                continue;
            }
            // A destination precondition can fail even though no dependency changed: a hard link
            // to an output, for example, is neither a recorded input nor an input mutation, so no
            // guard observes it. Refusing the cache entry is correct, but aborting the command is
            // not, because the identical command line succeeds when simply executed again.
            Err(error @ CacheError::OutputPrecondition { .. }) => {
                // A refused *deletion* stays fatal: re-running such a command would act on the
                // substituted path instead of restoring a recorded absence. A refused
                // *replacement* can be retraced because re-executing rewrites the output itself.
                let deletion = matches!(
                    &error,
                    CacheError::OutputPrecondition { path, .. }
                        if candidate
                            .outputs
                            .iter()
                            .any(|output| output.path == *path && output.content.is_none())
                );
                if deletion {
                    return Err(error.into());
                }
                if last_deopt_reason.is_none() {
                    last_deopt_reason = Some(format!("{error}; retracing"));
                }
                continue;
            }
            Err(error) => return Err(error.into()),
        }
    }

    if let Some(mut candidate) = enforcement_candidate {
        let guards = validate_all(&candidate.guards, options.guard_mode);
        if guards.failure.is_none() {
            let sandbox = policy_from_record(&candidate);
            let reason = if sandbox.is_some() {
                "executed under policy compiled from the guarded profile"
            } else {
                "enforcement unavailable for the recorded output policy; execution remains guarded"
            };
            return execute_and_store(
                prepared,
                cache,
                lookup_key,
                Some(guards),
                Some(reason.into()),
                sandbox,
            );
        }
        let failure = guards.failure.clone();
        candidate.last_decision = DecisionRecord {
            decision: CacheDecision::Deoptimized,
            reason: failure.as_ref().map_or_else(
                || "guard validation failed".into(),
                |value| value.reason.clone(),
            ),
            guard_failure: failure,
            decided_unix_ms: now_unix_ms(),
        };
        cache.put_execution(&candidate)?;
        return execute_and_store(
            prepared,
            cache,
            lookup_key,
            Some(guards),
            Some("cached execution deoptimized before enforcement".into()),
            None,
        );
    }

    if let Some(reason) = last_deopt_reason {
        return execute_and_store(prepared, cache, lookup_key, None, Some(reason), None);
    }

    if let Some(guards) = last_guard_report {
        return execute_and_store(
            prepared,
            cache,
            lookup_key,
            Some(guards),
            Some("cached execution deoptimized".into()),
            None,
        );
    }

    let reason = if options.enforce {
        let capability = capabilities();
        if capability.can_prove() {
            "no declared dependency profile exists; discovery run is not PROVEN".into()
        } else {
            capability
                .reason
                .unwrap_or_else(|| "sandbox unavailable; discovery run is not PROVEN".into())
        }
    } else {
        "no eligible cached execution matched the pre-execution identity".into()
    };
    execute_and_store(prepared, cache, lookup_key, None, Some(reason), None)
}

/// A persistent local execution session.
///
/// `Session::open` pays the SQLite connection and schema check once. Every `run` then spends its
/// cost on the request itself. The session is deliberately not a service: it holds one connection,
/// executes requests sequentially in the calling process, and exposes no network surface. Requests
/// keep their own working directory because execution stays sequential.
///
pub struct Session {
    cache_root: PathBuf,
    cache: Option<Cache>,
    open_timings: tracejit_cache::OpenTimings,
}

impl Session {
    /// Create a session rooted at `cache_root`.
    ///
    /// Nothing is created or opened here. A session that is only asked to run native requests
    /// never creates a cache directory, exactly like a single native `run`.
    pub fn open(cache_root: impl Into<PathBuf>) -> Result<Self, CoreError> {
        Ok(Self {
            cache_root: cache_root.into(),
            cache: None,
            open_timings: tracejit_cache::OpenTimings::default(),
        })
    }

    fn ensure_cache(&mut self) -> Result<&mut Cache, CoreError> {
        if self.cache.is_none() {
            let cache = Cache::open(&self.cache_root)?;
            self.open_timings = cache.open_timings;
            self.cache = Some(cache);
        }
        // `self.cache` was just populated when it was absent.
        Ok(self.cache.as_mut().expect("cache is open"))
    }

    /// Run one request. Every field of `options` still applies; nothing is inherited from the
    /// previous request except the connection.
    ///
    /// A request that cannot consult the cache (native mode, or the strict observation model)
    /// takes the ordinary path, so a session cannot make a native invocation touch the cache.
    pub fn run(&mut self, options: RunOptions) -> Result<RunReport, CoreError> {
        let consults_cache = options.reuse != ReuseMode::Native
            && options.observation_model != ObservationModel::Strict;
        if !consults_cache {
            return run(options);
        }
        let cache = match self.cache.is_some() {
            true => self.cache.as_mut().expect("cache is open"),
            false => self.ensure_cache()?,
        };
        run_in_session(options, cache)
    }

    pub fn cache_root(&self) -> &Path {
        &self.cache_root
    }

    pub fn cache(&self) -> Option<&Cache> {
        self.cache.as_ref()
    }

    /// Cost of the one-time open, so a caller can charge initialization rather than hide it.
    /// Zero until the first request that consults the cache.
    pub fn open_timings(&self) -> tracejit_cache::OpenTimings {
        self.open_timings
    }
}

pub fn analyze(command: Vec<OsString>) -> Result<RunReport, CoreError> {
    let prepared = PreparedExecution::new(
        &command,
        None,
        ObservationModel::SyscallMediated,
        ContractTier::Conditional,
        false,
        ReuseMode::Discover,
        None,
    )?;
    let outcome = trace_command(prepared.trace_request(None))?;
    let mut trace = outcome.trace;
    add_discovery_effects(&mut trace, &prepared.environment, &prepared.cwd);
    let classification = classify(&trace.effects);
    let dependencies = reconstruct_dependencies(&trace.effects);
    let output_count = output_paths(&trace.effects).len();
    Ok(RunReport {
        execution_id: "analysis-only".into(),
        kind: RunKind::Executed,
        cache_decision: None,
        decision_reason: Some("analyze always executes and never uses the cache".into()),
        classification: classification.class,
        eligible_for_reuse: classification.class.cache_eligible(),
        runtime_ns: trace.execution.runtime_ns,
        baseline_runtime_ns: trace.execution.runtime_ns,
        process_count: trace.processes.len(),
        effect_counts: count_effects(&trace.effects),
        irreversible_effect_count: count_irreversible_effects(&trace.effects),
        dependency_count: dependencies.len(),
        output_count,
        contract: None,
        contract_tier: ContractTier::of(classification.class, false),
        observation_model: ObservationModel::SyscallMediated,
        guards: None,
        reasons: classification.reasons,
        stdout: outcome.stdout,
        stderr: outcome.stderr,
        exit_code: trace.execution.exit_code,
        phases: None,
    })
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct DoctorReport {
    pub os: String,
    pub arch: String,
    pub supported: bool,
    pub ptrace: bool,
    pub seccomp: bool,
    pub landlock_abi: Option<i32>,
    pub proven: bool,
    /// Whether this host's C runtime is one of the audited allocator-entropy builds.
    ///
    /// The audit is per build ID, so a distribution update silently invalidates it. Reporting that
    /// here is the difference between "the contract refused this execution" and "the contract is
    /// unsupported on this host".
    pub runtime_contract: Option<String>,
    pub cache_path: PathBuf,
    pub cache_writable: bool,
    /// The cache directory is absent, and an existing parent can accept new files.
    pub cache_creatable: bool,
    pub problems: Vec<String>,
}

pub fn doctor() -> DoctorReport {
    let os = std::env::consts::OS.to_string();
    let arch = std::env::consts::ARCH.to_string();
    let supported = cfg!(all(target_os = "linux", target_arch = "x86_64"));
    let ptrace_result = probe_ptrace();
    let sandbox = capabilities();
    let runtime_contract = probe_runtime_contract();
    let cache_path = Cache::default_root();
    let cache_state = cache_path_state(&cache_path);
    let mut problems = Vec::new();
    if !supported {
        problems.push(format!(
            "This machine is {os} {arch}. TraceJIT V1 observes processes with ptrace and only runs on Linux x86_64, so tracing and reuse are unavailable here."
        ));
    } else {
        if let Err(detail) = &ptrace_result {
            problems.push(detail.clone());
            problems.push(
                "Without ptrace, TraceJIT cannot observe dependencies or reuse a command. A restrictive yama ptrace_scope, a container without SYS_PTRACE, or another sandbox can cause this. TraceJIT will not guess past it.".into(),
            );
        }
        if !sandbox.can_prove() {
            problems.extend(sandbox.reason.clone());
            problems.push(
                "GUARDED reuse does not require seccomp or Landlock. PROVEN does: both must actually be installed. An unenforced run stays GUARDED.".into(),
            );
        }
    }
    if cache_state == CachePathState::Unwritable {
        problems.push(format!(
            "cache path is not writable: {}",
            cache_path.display()
        ));
    }
    DoctorReport {
        os,
        arch,
        supported,
        runtime_contract,
        ptrace: ptrace_result.is_ok(),
        seccomp: sandbox.seccomp,
        landlock_abi: sandbox.landlock_abi,
        proven: supported && ptrace_result.is_ok() && sandbox.can_prove(),
        cache_path,
        cache_writable: cache_state == CachePathState::Writable,
        cache_creatable: cache_state == CachePathState::Creatable,
        problems,
    }
}

/// Reports whether this host's C runtime is an audited allocator-entropy build.
fn probe_runtime_contract() -> Option<String> {
    let maps = std::fs::read_to_string("/proc/self/maps").ok()?;
    let library = maps.lines().find_map(|line| {
        let path = line.split_whitespace().last()?;
        path.ends_with("/libc.so.6").then(|| PathBuf::from(path))
    })?;
    let build_id = tracejit_effects::elf_build_id(&library)?;
    Some(
        match tracejit_effects::allocator_entropy_profile(&build_id) {
            Some(_) => format!("allocator-entropy-v1 audited ({build_id})"),
            None => format!("allocator-entropy-v1 unavailable (unaudited libc {build_id})"),
        },
    )
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum CachePathState {
    Writable,
    Creatable,
    Unwritable,
}

fn cache_path_state(path: &Path) -> CachePathState {
    if path.is_dir() {
        return if directory_accepts_files(path) {
            CachePathState::Writable
        } else {
            CachePathState::Unwritable
        };
    }
    if path.exists() {
        return CachePathState::Unwritable;
    }
    let mut cursor = path;
    while let Some(parent) = cursor.parent() {
        if parent.as_os_str().is_empty() || parent == cursor {
            break;
        }
        if parent.exists() {
            return if parent.is_dir() && directory_accepts_files(parent) {
                CachePathState::Creatable
            } else {
                CachePathState::Unwritable
            };
        }
        cursor = parent;
    }
    CachePathState::Unwritable
}

fn directory_accepts_files(directory: &Path) -> bool {
    let probe = directory.join(format!(".tracejit-doctor-probe-{}", std::process::id()));
    match std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&probe)
    {
        Ok(_) => {
            let _ = std::fs::remove_file(probe);
            true
        }
        Err(_) => false,
    }
}

pub fn explain(
    cache_root: PathBuf,
    id: Option<&str>,
) -> Result<Option<StoredExecution>, CoreError> {
    let cache = Cache::open(cache_root)?;
    match id {
        Some(id) => Ok(cache.find_by_id(id)?),
        None => Ok(cache.latest()?),
    }
}

/// Runs the command without tracing, caching or restoring anything.
///
/// This is ordinary execution: the child inherits stdin, the prepared environment and working
/// directory, and its bytes and status are passed through. It exists so that the admission policy
/// never pays tracing cost for a command that cannot repay it.
/// Runs the command natively, touching no cached byte and running no guard.
///
/// This is the only thing a negative admission entry can cause. It has no cache lookup, no SQLite
/// open and no identity hashing, so it is the cheapest honest path the CLI has. Standard streams
/// are captured and replayed exactly as the direct and traced paths do, so `--json` still emits
/// one document rather than mixing the child's output into it.
fn run_native_bypass(options: &RunOptions, reason: &str) -> Result<RunReport, CoreError> {
    let program = options.command.first().ok_or(CoreError::EmptyCommand)?;
    let cwd = std::env::current_dir()?;
    let environment: BTreeMap<OsString, OsString> = std::env::vars_os()
        .filter(|(key, _)| !is_supervisor_instrumentation(key))
        .collect();
    let started = Instant::now();
    let output = std::process::Command::new(program)
        .args(options.command.iter().skip(1))
        .current_dir(cwd)
        .env_clear()
        .envs(environment)
        .stdin(std::process::Stdio::inherit())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .output()?;
    let runtime_ns = started.elapsed().as_nanos();
    Ok(RunReport {
        execution_id: "native-bypass".into(),
        kind: RunKind::Executed,
        cache_decision: Some(CacheDecision::Skipped),
        decision_reason: Some(reason.into()),
        classification: DeterminismClass::Unknown,
        eligible_for_reuse: false,
        runtime_ns,
        baseline_runtime_ns: runtime_ns,
        process_count: 1,
        effect_counts: EffectCounts::default(),
        irreversible_effect_count: 0,
        dependency_count: 0,
        output_count: 0,
        guards: None,
        reasons: vec![reason.into()],
        contract: options.contract.map(|contract| contract.id().to_string()),
        contract_tier: options.tier_ceiling(),
        observation_model: options.observation_model,
        stdout: output.stdout,
        stderr: output.stderr,
        exit_code: output.status.code().unwrap_or(-1),
        phases: None,
    })
}

fn run_direct(
    prepared: &PreparedExecution,
    cache: &mut Cache,
    lookup_key: Hash,
    reason: &str,
    contract: Option<tracejit_trace::Contract>,
    negative_reason: Option<NegativeReason>,
) -> Result<RunReport, CoreError> {
    let started = Instant::now();
    let output = std::process::Command::new(&prepared.executable)
        .args(prepared.command.iter().skip(1))
        .current_dir(&prepared.cwd)
        .env_clear()
        .envs(&prepared.environment)
        .stdin(std::process::Stdio::inherit())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .output()?;
    let runtime_ns = started.elapsed().as_nanos();
    cache.record_admission(
        lookup_key,
        u64::try_from(runtime_ns).unwrap_or(u64::MAX),
        0,
        None,
        true,
        false,
    )?;
    // Only a policy that has actually concluded "do not trace" writes a negative entry. The
    // first measuring run does not, so a slow command is still traced once its cost is known.
    if let (true, Some(key), Some(negative_reason)) = (
        prepared.record_negative,
        prepared.advisory_key,
        negative_reason,
    ) {
        let _ = NegativeCache::open(cache.root()).record(
            key,
            negative_reason,
            u64::try_from(now_unix_ms()).unwrap_or(u64::MAX),
        );
    }
    Ok(RunReport {
        execution_id: "direct".into(),
        kind: RunKind::Executed,
        cache_decision: Some(CacheDecision::Skipped),
        decision_reason: Some(reason.into()),
        classification: DeterminismClass::Unknown,
        eligible_for_reuse: false,
        runtime_ns,
        baseline_runtime_ns: runtime_ns,
        process_count: 1,
        effect_counts: EffectCounts::default(),
        irreversible_effect_count: 0,
        dependency_count: 0,
        output_count: 0,
        guards: None,
        reasons: vec![reason.into()],
        contract: contract.map(|contract| contract.id().to_string()),
        contract_tier: prepared.tier_ceiling,
        observation_model: prepared.observation_model,
        stdout: output.stdout,
        stderr: output.stderr,
        exit_code: output.status.code().unwrap_or(-1),
        phases: None,
    })
}

fn execute_and_store(
    prepared: PreparedExecution,
    cache: &mut Cache,
    lookup_key: Hash,
    guard_report: Option<GuardReport>,
    mut decision_reason: Option<String>,
    sandbox: Option<SandboxPolicy>,
) -> Result<RunReport, CoreError> {
    let outcome = match trace_command(prepared.trace_request(sandbox.clone())) {
        Ok(outcome) => outcome,
        Err(TraceError::Spawn(error)) if sandbox.is_some() => {
            decision_reason = Some(format!(
                "sandbox policy could not be applied; execution fell back to guarded discovery: {error}"
            ));
            trace_command(prepared.trace_request(None))?
        }
        Err(error) => return Err(error.into()),
    };
    store_outcome(
        prepared,
        cache,
        lookup_key,
        guard_report,
        decision_reason,
        outcome,
    )
}

fn store_outcome(
    prepared: PreparedExecution,
    cache: &mut Cache,
    lookup_key: Hash,
    guard_report: Option<GuardReport>,
    decision_reason: Option<String>,
    mut outcome: TraceOutcome,
) -> Result<RunReport, CoreError> {
    add_discovery_effects(&mut outcome.trace, &prepared.environment, &prepared.cwd);
    // The compiler contract reclassifies two observations, and only when the observing process is
    // the audited toolchain itself. Everything else, including an un-audited program's stat of its
    // own output path, keeps the ordinary guard, negative (absent) form included.
    let mut non_writable_output_prestate = None;
    if prepared.contract == Some(tracejit_trace::Contract::CompilerRuntimeV1) {
        let outputs = outcome
            .trace
            .effects
            .iter()
            .filter_map(|record| match &record.effect {
                Effect::Write(WriteEffect::File(write)) => Some(write.path.clone()),
                _ => None,
            })
            .collect::<BTreeSet<PathBuf>>();
        let mut rewritten = Vec::with_capacity(outcome.trace.effects.len());
        for mut record in std::mem::take(&mut outcome.trace.effects) {
            let replacement = match &record.effect {
                // The compiler's own write target. Its pre-state is classified rather than
                // compared field by field: an absent path and a writable regular file are one
                // class. Anything that changes whether the write can succeed is `Other` and is
                // made ineligible below.
                Effect::Read(tracejit_effects::ReadEffect::FileMetadata(read))
                | Effect::Read(tracejit_effects::ReadEffect::SymlinkMetadata(read))
                    if read.audited_toolchain && outputs.contains(&read.path) =>
                {
                    let class = output_prestate_class(read.fingerprint.as_ref());
                    if class == tracejit_effects::OutputPrestateClass::Other {
                        non_writable_output_prestate = Some(read.path.clone());
                    }
                    Some(Effect::Read(tracejit_effects::ReadEffect::OutputPrestate(
                        tracejit_effects::OutputPrestateRead {
                            path: read.path.clone(),
                            class,
                        },
                    )))
                }
                // A directory this execution mutates itself: the compilation creates and removes
                // temporary entries, so its timestamps are not reproducible inputs. Only the
                // audited toolchain gets this treatment, and only identity and permissions are
                // kept; a genuine `stat` by any other process keeps the full guard.
                Effect::Read(tracejit_effects::ReadEffect::FileMetadata(read))
                    if read.audited_toolchain
                        && read
                            .fingerprint
                            .as_ref()
                            .is_some_and(|fingerprint| fingerprint.mode & 0o170000 == 0o040000) =>
                {
                    read.fingerprint.as_ref().map(|fingerprint| {
                        Effect::Read(tracejit_effects::ReadEffect::DirectoryOpened(
                            tracejit_effects::DirectoryOpen {
                                path: read.path.clone(),
                                fingerprint: fingerprint.clone(),
                                flags: 0,
                                // The tracee inherits this process's credentials; recording them
                                // lets the guard refuse a replay under different credentials.
                                credential: tracejit_guards::credential_identity(
                                    std::process::id(),
                                ),
                            },
                        ))
                    })
                }
                _ => None,
            };
            if let Some(effect) = replacement {
                record.effect = effect;
            }
            rewritten.push(record);
        }
        outcome.trace.effects = rewritten;
    }
    let mut classification = classify(&outcome.trace.effects);
    if let Some(path) = non_writable_output_prestate {
        classification.class = DeterminismClass::Unknown;
        classification.reasons.push(format!(
            "output pre-state is not a writable regular file: {}",
            path.display()
        ));
    }
    if outcome.sandbox_enforced && classification.class == DeterminismClass::Guarded {
        classification.class = DeterminismClass::Proven;
        classification
            .reasons
            .push("seccomp and Landlock policy applied successfully".into());
    }
    let contract = prepared.contract.map(|contract| contract.id().to_string());
    // A record that contains contract effects is only meaningful inside its contract. If the
    // contract is not active the execution must not be eligible, even though the effect itself is
    // guardable under the contract.
    if contract.is_none()
        && outcome.trace.effects.iter().any(|record| {
            matches!(
                record.effect,
                Effect::Read(tracejit_effects::ReadEffect::ControlledEntropy(_))
                    | Effect::Read(tracejit_effects::ReadEffect::ControlledRuntime(_))
            )
        })
    {
        classification.class = DeterminismClass::Unknown;
        classification
            .reasons
            .push("a controlled observation was recorded without an active contract".into());
    }
    if let Some(contract) = contract.as_deref() {
        classification.reasons.push(format!(
            "executed under the {contract} contract; reuse is reproducible within that contract, not equivalent to native execution"
        ));
    }
    let dependencies = reconstruct_dependencies(&outcome.trace.effects);
    let identity = ExecutionIdentity {
        executable_hash: prepared.executable_hash,
        argv: prepared.command.clone(),
        cwd: prepared.cwd.clone(),
        environment: prepared.environment.clone(),
        input_dependencies: dependencies,
        runtime_identity: prepared.runtime_identity.clone(),
    };
    let guards = compile_guards(prepared.executable.clone(), &identity);
    let mut outputs = Vec::new();
    for (path, (kind, allows_create)) in output_paths(&outcome.trace.effects) {
        if has_symlink_ancestor(&path) || (path.exists() && !is_restorable_regular_file(&path)) {
            classification.class = DeterminismClass::Unknown;
            classification.reasons.push(format!(
                "non-file output cannot be restored: {}",
                path.display()
            ));
            continue;
        }
        outputs.push(output_from_path(
            cache,
            &path,
            matches!(kind, FileWriteKind::Delete),
            allows_create,
        )?);
    }
    let stdout_hash = cache.put_bytes(&outcome.stdout)?;
    let stderr_hash = cache.put_bytes(&outcome.stderr)?;
    let execution_material = (
        lookup_key,
        outcome.trace.execution.started_unix_ms,
        outcome.trace.execution.runtime_ns,
        &outcome.trace.effects,
    );
    let id = canonical_hash(&execution_material)?.to_string()[..16].to_owned();
    let eligible = classification.class.cache_eligible();
    // Negative admission: a structural refusal is recorded so the next invocation can skip
    // discovery. Only structural refusals are stored; an economic guess never gates a bypass.
    if prepared.record_negative {
        if let Some(key) = prepared.advisory_key {
            let negatives = NegativeCache::open(cache.root());
            let now_ms = u64::try_from(now_unix_ms()).unwrap_or(u64::MAX);
            if eligible {
                // A workload that became eligible must lose any stale refusal.
                let _ = negatives.forget(&key);
            } else {
                let reason = match classification.class {
                    DeterminismClass::Nondeterministic => Some(NegativeReason::KnownNondeterminism),
                    DeterminismClass::Unknown | DeterminismClass::EmpiricallyStable => {
                        Some(NegativeReason::UnsupportedSemantics)
                    }
                    DeterminismClass::Proven | DeterminismClass::Guarded => None,
                };
                if let Some(reason) = reason {
                    let _ = negatives.record(key, reason, now_ms);
                }
            }
        }
    }
    let decision = if guard_report
        .as_ref()
        .is_some_and(|report| report.failure.is_some())
    {
        CacheDecision::Deoptimized
    } else if eligible {
        CacheDecision::Executed
    } else {
        CacheDecision::Ineligible
    };
    let record = StoredExecution {
        id: id.clone(),
        lookup_key,
        command: prepared.command,
        executable: prepared.executable,
        identity,
        classification: classification.class,
        classification_reasons: classification.reasons.clone(),
        effects: outcome.trace.effects.clone(),
        contract,
        contract_version: CONTRACT_VERSION,
        contract_tier: ContractTier::of(classification.class, prepared.contract.is_some()),
        observation_model: prepared.observation_model,
        guards,
        outputs,
        stdout: stdout_hash,
        stderr: stderr_hash,
        exit_code: outcome.trace.execution.exit_code,
        baseline_runtime_ns: outcome.trace.execution.runtime_ns,
        process_count: outcome.trace.processes.len(),
        trace: outcome.trace,
        last_decision: DecisionRecord {
            decision,
            reason: decision_reason.unwrap_or_else(|| {
                if eligible {
                    "baseline execution recorded".into()
                } else {
                    "classification is not eligible for reuse".into()
                }
            }),
            guard_failure: guard_report
                .as_ref()
                .and_then(|report| report.failure.clone()),
            decided_unix_ms: now_unix_ms(),
        },
    };
    cache.put_execution(&record)?;
    cache.record_admission(
        lookup_key,
        u64::try_from(record.baseline_runtime_ns).unwrap_or(u64::MAX),
        0,
        None,
        false,
        record.last_decision.decision == CacheDecision::Deoptimized,
    )?;
    Ok(report_from_record(
        &record,
        RunKind::Executed,
        record.baseline_runtime_ns,
        guard_report,
        outcome.stdout,
        outcome.stderr,
    ))
}

/// Fault-injection knobs owned by the supervisor, never by the command under test.
///
/// These variables configure hooks in this process and in `tracejit-cache` (a restore pause, an
/// injected restore failure, a TOCTOU mutation, a CAS mutation, a named restore boundary). They
/// are consumed here and **removed from the environment**, so the traced command never receives
/// them: they are absent from the identity *and* absent from the child. That is the whole reason
/// excluding them is sound. A variable the child cannot read cannot change the child's output, so
/// two runs that differ only in these knobs really do have the same observable behaviour, and a
/// recorded output cannot be stale with respect to them.
///
/// Before this list existed, every variable whose name starts with `TRACEJIT_TEST_` was skipped
/// when hashing the environment but still handed to the child. An ordinary program that read such
/// a variable was therefore served a stale cached result after the value changed. The list is
/// closed on purpose: any other variable — including one that happens to start with
/// `TRACEJIT_TEST_` — is ordinary application-visible environment. It is hashed into the lookup
/// key, recorded as a discovered environment effect, and passed to the child unchanged.
const SUPERVISOR_INSTRUMENTATION: &[&str] = &[
    "TRACEJIT_TEST_RESTORE_FAIL_PATH",
    "TRACEJIT_TEST_RESTORE_PAUSE_PATH",
    "TRACEJIT_TEST_RESTORE_PAUSE_MARKER",
    "TRACEJIT_TEST_RESTORE_PAUSE_AT",
    "TRACEJIT_TEST_PRE_RESTORE_MUTATE_PATH",
    "TRACEJIT_TEST_PRE_RESTORE_RESTORE_HEX",
    "TRACEJIT_TEST_PRE_LOAD_MUTATE_PATH",
    "TRACEJIT_TEST_PRE_LOAD_RESTORE_HEX",
    "TRACEJIT_TEST_CAS_PATH",
    "TRACEJIT_TEST_CAS_ACTION",
    // Experiment knob for the exploration-policy ablation: it must not change the execution
    // identity, or the two arms would stop sharing the record they are meant to compare against.
    "TRACEJIT_NEGATIVE_EXPLORE",
];

/// Whether `key` is one of the supervisor's own instrumentation knobs (see
/// [`SUPERVISOR_INSTRUMENTATION`]). Matched by exact name, never by prefix.
fn is_supervisor_instrumentation(key: &OsStr) -> bool {
    SUPERVISOR_INSTRUMENTATION
        .iter()
        .any(|name| key == OsStr::new(name))
}

struct PreparedExecution {
    command: Vec<OsString>,
    executable: PathBuf,
    executable_hash: Hash,
    cwd: PathBuf,
    environment: BTreeMap<OsString, OsString>,
    runtime_identity: RuntimeIdentity,
    /// Canonical JSON bytes for `runtime_identity`, computed once for the lookup key.
    runtime_identity_bytes: Vec<u8>,
    inherited_descriptor: Option<i32>,
    contract: Option<tracejit_trace::Contract>,
    observation_model: ObservationModel,
    tier_ceiling: ContractTier,
    /// The cheap advisory identity a negative admission entry is stored under. Never used to
    /// authorize reuse.
    advisory_key: Option<[u8; 32]>,
    /// Whether this invocation may consult and populate the negative admission store.
    record_negative: bool,
    /// The requested reuse mode. It joins the lookup key so `empirical` and `conditional` records
    /// of the same command never authorize each other.
    reuse: ReuseMode,
    /// Digest of the project configuration that selected this policy, if any.
    policy_digest: Option<[u8; 32]>,
}

impl PreparedExecution {
    #[allow(clippy::too_many_arguments)]
    fn new(
        command: &[OsString],
        contract: Option<tracejit_trace::Contract>,
        observation_model: ObservationModel,
        tier_ceiling: ContractTier,
        record_negative: bool,
        reuse: ReuseMode,
        policy_digest: Option<[u8; 32]>,
    ) -> Result<Self, CoreError> {
        let program = command.first().ok_or(CoreError::EmptyCommand)?;
        let cwd =
            std::env::current_dir().map_err(|_| CoreError::TargetNotFound(program.clone()))?;
        // Supervisor-only knobs are dropped before anything else happens, so the environment this
        // execution hashes is exactly the environment the child receives. Nothing downstream needs
        // to know that instrumentation exists.
        let environment = std::env::vars_os()
            .filter(|(key, _)| !is_supervisor_instrumentation(key))
            .collect::<BTreeMap<_, _>>();
        let executable = resolve_executable(program, &cwd, &environment)
            .ok_or_else(|| CoreError::TargetNotFound(program.clone()))?;
        let executable_hash = hash_file(&executable)?;
        let runtime_identity = current_runtime_identity()?;
        let runtime_identity_bytes =
            serde_json::to_vec(&runtime_identity).map_err(GuardError::Serialization)?;
        let inherited_descriptor = inherited_descriptor_beyond_stdin()?;
        let advisory_key = advisory_key_from(
            &executable,
            command,
            &cwd,
            &environment,
            contract,
            observation_model,
        );
        Ok(Self {
            command: command.to_vec(),
            executable,
            executable_hash,
            cwd,
            environment,
            runtime_identity,
            runtime_identity_bytes,
            inherited_descriptor,
            contract,
            observation_model,
            tier_ceiling,
            advisory_key,
            record_negative,
            reuse,
            policy_digest,
        })
    }

    fn lookup_key(&self) -> Result<Hash, CoreError> {
        let mut hasher = blake3::Hasher::new();
        hash_component(&mut hasher, self.executable_hash.as_bytes());
        for argument in &self.command {
            hash_os_string(&mut hasher, argument);
        }
        hash_path(&mut hasher, &self.cwd);
        // `self.environment` is already filtered of the supervisor's own instrumentation knobs, so
        // every variable hashed here is one the child can actually read. Every one of them is
        // hashed: ordinary environment identity, with no name-based exceptions.
        for (key, value) in &self.environment {
            hash_os_string(&mut hasher, key);
            hash_os_string(&mut hasher, value);
        }
        hash_component(&mut hasher, &self.runtime_identity_bytes);
        hash_component(
            &mut hasher,
            self.contract
                .map_or("native", |contract| contract.id())
                .as_bytes(),
        );
        // Contract identity: a record is only a hit for the contract version and tier it was
        // written under. The ceiling (not the record's tier) is known before execution, so it is
        // the value that can be part of the lookup key.
        hash_component(&mut hasher, &CONTRACT_VERSION.to_le_bytes());
        hash_component(&mut hasher, self.tier_ceiling.id().as_bytes());
        hash_component(&mut hasher, self.observation_model.id().as_bytes());
        // The requested mode and the configuration that selected it are part of the identity: an
        // `empirical` record is a different artifact from a `conditional` one even though both
        // claim T1, and editing the project configuration must not reach records written before.
        hash_component(&mut hasher, self.reuse.id().as_bytes());
        match &self.policy_digest {
            Some(digest) => {
                hash_component(&mut hasher, b"policy");
                hash_component(&mut hasher, digest);
            }
            None => hash_component(&mut hasher, b"no-policy"),
        }
        Ok(Hash::from(hasher.finalize()))
    }

    fn trace_request(&self, sandbox: Option<SandboxPolicy>) -> TraceRequest {
        TraceRequest {
            executable: self.executable.clone(),
            argv: self.command.clone(),
            cwd: self.cwd.clone(),
            environment: self.environment.clone(),
            expected_executable_hash: Some(self.executable_hash),
            sandbox,
            contract: self.contract,
        }
    }
}

#[cfg(unix)]
fn hash_os_string(hasher: &mut blake3::Hasher, value: &OsStr) {
    use std::os::unix::ffi::OsStrExt;
    hash_component(hasher, value.as_bytes());
}

#[cfg(not(unix))]
fn hash_os_string(hasher: &mut blake3::Hasher, value: &OsStr) {
    hash_component(hasher, value.to_string_lossy().as_bytes());
}

fn hash_path(hasher: &mut blake3::Hasher, value: &Path) {
    hash_os_string(hasher, value.as_os_str());
}

fn hash_component(hasher: &mut blake3::Hasher, value: &[u8]) {
    hasher.update(&(value.len() as u64).to_le_bytes());
    hasher.update(value);
}

/// Cheap advisory identity for the negative admission store.
///
/// Deliberately *not* the exact cache identity: it uses the executable's stat identity (device,
/// inode, size, mtime, ctime, mode) instead of hashing its content, because the only thing this key
/// can cause is a bypass to native execution. A collision loses an acceleration opportunity or
/// costs one extra trace; it can never serve cached output.
fn advisory_identity(
    command: &[OsString],
    contract: Option<tracejit_trace::Contract>,
    observation_model: ObservationModel,
) -> Option<[u8; 32]> {
    let program = command.first()?;
    let cwd = std::env::current_dir().ok()?;
    let environment: BTreeMap<OsString, OsString> = std::env::vars_os()
        .filter(|(key, _)| !is_supervisor_instrumentation(key))
        .collect();
    let executable = resolve_executable(program, &cwd, &environment)?;
    advisory_key_from(
        &executable,
        command,
        &cwd,
        &environment,
        contract,
        observation_model,
    )
}

#[cfg(unix)]
fn advisory_key_from(
    executable: &Path,
    command: &[OsString],
    cwd: &Path,
    environment: &BTreeMap<OsString, OsString>,
    contract: Option<tracejit_trace::Contract>,
    observation_model: ObservationModel,
) -> Option<[u8; 32]> {
    use std::os::unix::fs::MetadataExt;
    let metadata = fs::metadata(executable).ok()?;
    let mut hasher = blake3::Hasher::new();
    hash_component(&mut hasher, b"negative-admission-v1");
    hash_component(&mut hasher, &CONTRACT_VERSION.to_le_bytes());
    hash_component(
        &mut hasher,
        contract
            .map_or("native", |contract| contract.id())
            .as_bytes(),
    );
    hash_component(&mut hasher, observation_model.id().as_bytes());
    // Stat-level executable identity. Not content: see the function comment.
    for value in [
        metadata.dev(),
        metadata.ino(),
        metadata.size(),
        metadata.mode().into(),
    ] {
        hash_component(&mut hasher, &value.to_le_bytes());
    }
    for value in [
        metadata.mtime(),
        metadata.mtime_nsec(),
        metadata.ctime(),
        metadata.ctime_nsec(),
    ] {
        hash_component(&mut hasher, &value.to_le_bytes());
    }
    for argument in command {
        hash_os_string(&mut hasher, argument);
    }
    hash_path(&mut hasher, cwd);
    for (key, value) in environment {
        hash_os_string(&mut hasher, key);
        hash_os_string(&mut hasher, value);
    }
    Some(*hasher.finalize().as_bytes())
}

#[cfg(not(unix))]
fn advisory_key_from(
    _executable: &Path,
    _command: &[OsString],
    _cwd: &Path,
    _environment: &BTreeMap<OsString, OsString>,
    _contract: Option<tracejit_trace::Contract>,
    _observation_model: ObservationModel,
) -> Option<[u8; 32]> {
    None
}

fn resolve_executable(
    program: &OsStr,
    cwd: &Path,
    environment: &BTreeMap<OsString, OsString>,
) -> Option<PathBuf> {
    let program_path = Path::new(program);
    if program_path.components().count() > 1 {
        let path = if program_path.is_absolute() {
            program_path.to_path_buf()
        } else {
            cwd.join(program_path)
        };
        return fs::canonicalize(path).ok().filter(|path| path.is_file());
    }
    let search = environment.get(OsStr::new("PATH"))?;
    std::env::split_paths(search)
        .map(|directory| directory.join(program_path))
        .find(|path| path.is_file())
        .and_then(|path| fs::canonicalize(path).ok())
}

fn add_discovery_effects(
    trace: &mut Trace,
    environment: &BTreeMap<OsString, OsString>,
    cwd: &Path,
) {
    let mut sequence = trace.effects.last().map_or(0, |record| record.sequence + 1);
    trace.effects.push(EffectRecord {
        sequence,
        pid: trace.processes.first().map_or(0, |process| process.pid),
        effect: Effect::Read(ReadEffect::WorkingDirectory),
    });
    sequence += 1;
    // `environment` is the same filtered map the child receives, so the discovered effects name
    // exactly the variables the process could have observed.
    for (key, value) in environment {
        trace.effects.push(EffectRecord {
            sequence,
            pid: trace.processes.first().map_or(0, |process| process.pid),
            effect: Effect::Read(ReadEffect::Environment(EnvironmentRead {
                key: key.clone(),
                value: Some(value.clone()),
            })),
        });
        sequence += 1;
    }
    trace.dependencies.push(tracejit_effects::DependencyEdge {
        from: "execution".into(),
        to: cwd.display().to_string(),
        kind: tracejit_effects::DependencyKind::DependsOn,
    });
}

fn output_prestate_class(
    fingerprint: Option<&tracejit_effects::FileFingerprint>,
) -> tracejit_effects::OutputPrestateClass {
    use std::os::unix::fs::MetadataExt;
    use tracejit_effects::OutputPrestateClass;
    let Some(fingerprint) = fingerprint else {
        return OutputPrestateClass::AbsentOrWritableFile;
    };
    if fingerprint.is_absent() {
        return OutputPrestateClass::AbsentOrWritableFile;
    }
    let uid = fs::metadata("/proc/self").map_or(u32::MAX, |metadata| metadata.uid());
    let regular = fingerprint.mode & 0o170000 == 0o100000;
    let writable_by_us =
        fingerprint.mode & 0o222 != 0 && (fingerprint.uid == uid || fingerprint.mode & 0o002 != 0);
    if regular && writable_by_us {
        OutputPrestateClass::AbsentOrWritableFile
    } else {
        OutputPrestateClass::Other
    }
}

fn output_paths(effects: &[EffectRecord]) -> BTreeMap<PathBuf, (FileWriteKind, bool)> {
    effects.iter().fold(BTreeMap::new(), |mut outputs, record| {
        if let Effect::Write(WriteEffect::File(write)) = &record.effect {
            let output = outputs
                .entry(write.path.clone())
                .or_insert((write.operation, false));
            output.0 = write.operation;
            if let Some(allows_create) = write.allows_create {
                output.1 |= allows_create;
            }
        }
        outputs
    })
}

fn is_restorable_regular_file(path: &Path) -> bool {
    let metadata = match fs::symlink_metadata(path) {
        Ok(metadata) => metadata,
        Err(_) => return false,
    };
    if !metadata.file_type().is_file() {
        return false;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        metadata.nlink() == 1
    }
    #[cfg(not(unix))]
    {
        true
    }
}

fn has_symlink_ancestor(path: &Path) -> bool {
    path.ancestors().skip(1).any(|ancestor| {
        fs::symlink_metadata(ancestor).is_ok_and(|value| value.file_type().is_symlink())
    })
}

fn policy_from_record(record: &StoredExecution) -> Option<SandboxPolicy> {
    if !capabilities().can_prove() {
        return None;
    }
    let mut readable = BTreeSet::from([record.executable.clone()]);
    // `execve` also executes the ELF interpreter named by PT_INTERP. The trace starts after the
    // initial `execve`, so that interpreter is not an observed file dependency and must be added
    // explicitly; otherwise Landlock denies the interpreter and the target never starts.
    if let Some(interpreter) = elf_interpreter(&record.executable) {
        if !interpreter.exists() {
            return None;
        }
        readable.insert(interpreter);
    }
    for dependency in &record.identity.input_dependencies {
        match dependency {
            // A path that must be opened, executed or traversed has to exist for the candidate's
            // guards to pass; if it disappeared, enforcement cannot be assembled.
            InputDependency::Executable { path, .. }
            | InputDependency::File { path, .. }
            | InputDependency::DirectoryOpened { path, .. }
            | InputDependency::DirectoryEnumerated { path, .. }
            | InputDependency::InheritedStream { path, .. }
            | InputDependency::Symlink { path, .. } => {
                if !path.exists() {
                    return None;
                }
                readable.insert(path.clone());
            }
            // A stat observation can be negative. `/etc/ld.so.preload` is normally absent, and
            // the dependency's guard is what proves it stayed absent; the sandbox does not need
            // read access to a path the child never opens. Treating that absence as a missing
            // input refused enforcement for every otherwise valid discovery record.
            InputDependency::Metadata { path, .. }
            | InputDependency::FilesystemStats { path, .. }
            | InputDependency::SymlinkMetadata { path, .. } => {
                if path.exists() {
                    readable.insert(path.clone());
                }
            }
            // An access check may legitimately refer to a path that is absent: the recorded
            // answer is then "denied", and the guard re-checks exactly that answer. The path is
            // only made readable when it exists, so an absent probe adds nothing to the policy.
            // A classified output pre-state names a path this command writes, so the sandbox
            // policy already makes it writable; it adds nothing readable.
            InputDependency::OutputPrestate { .. } => {}
            InputDependency::Access { path, .. } => {
                if path.exists() {
                    readable.insert(path.clone());
                }
            }
            // A denied `open` names a path the command failed to reach. The guard re-reads
            // metadata on it rather than opening it, so the policy only needs to admit the
            // traversal a `stat` performs; the parent directory is where that happens.
            InputDependency::FailedOpen { parent, .. } => {
                if parent.exists() {
                    readable.insert(parent.clone());
                }
            }
            // A descriptor-flag query names no path.
            InputDependency::DescriptorFlags { .. } => {}
            // Under the controlled contract the runtime library is read by the tracer, not by the
            // child, but a sandbox policy still has to let the child map it.
            InputDependency::ControlledEntropy { library, .. } => {
                readable.insert(library.clone());
            }
            // The audited compiler binary is executed by the caller, so the sandbox must let
            // the child map it; an absent binary cannot be guarded.
            InputDependency::ControlledRuntime { executable, .. } => {
                if !executable.exists() {
                    return None;
                }
                readable.insert(executable.clone());
            }
        }
    }
    let mut writable = BTreeSet::new();
    for output in &record.outputs {
        if output.kind == OutputKind::Deleted || !output.path.exists() {
            return None;
        }
        writable.insert(output.path.clone());
    }
    Some(SandboxPolicy {
        readable_paths: readable.into_iter().collect(),
        writable_paths: writable.into_iter().collect(),
        allow_network: false,
    })
}

/// Reads the ELF64 little-endian `PT_INTERP` path, if the executable is dynamically linked.
fn elf_interpreter(path: &Path) -> Option<PathBuf> {
    let bytes = fs::read(path).ok()?;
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
    if entry_size < 56 {
        return None;
    }
    for index in 0..entry_count {
        let at = program_offset.checked_add(index.checked_mul(entry_size)?)?;
        if u32_at(at)? != 3 {
            continue;
        }
        let offset = u64_at(at + 8)? as usize;
        let size = u64_at(at + 32)? as usize;
        let raw = bytes.get(offset..offset.checked_add(size)?)?;
        let end = raw.iter().position(|&byte| byte == 0).unwrap_or(raw.len());
        let path = PathBuf::from(String::from_utf8_lossy(&raw[..end]).into_owned());
        return path.is_absolute().then_some(path);
    }
    None
}

fn report_from_record(
    record: &StoredExecution,
    kind: RunKind,
    runtime_ns: u128,
    guards: Option<GuardReport>,
    stdout: Vec<u8>,
    stderr: Vec<u8>,
) -> RunReport {
    RunReport {
        execution_id: record.id.clone(),
        kind,
        cache_decision: Some(record.last_decision.decision.clone()),
        decision_reason: Some(record.last_decision.reason.clone()),
        classification: record.classification,
        eligible_for_reuse: record.classification.cache_eligible(),
        runtime_ns,
        baseline_runtime_ns: record.baseline_runtime_ns,
        process_count: if record.process_count > 0 {
            record.process_count
        } else {
            record.trace.processes.len()
        },
        effect_counts: count_effects(&record.effects),
        irreversible_effect_count: count_irreversible_effects(&record.effects),
        dependency_count: record.identity.input_dependencies.len(),
        output_count: record.outputs.len(),
        guards,
        reasons: record.classification_reasons.clone(),
        contract: record.contract.clone(),
        contract_tier: record.contract_tier,
        observation_model: record.observation_model,
        stdout,
        stderr,
        exit_code: record.exit_code,
        phases: None,
    }
}

fn phase_elapsed(enabled: bool, started: Instant) -> u64 {
    if enabled {
        u64::try_from(started.elapsed().as_nanos()).unwrap_or(u64::MAX)
    } else {
        0
    }
}

/// When `TRACEJIT_CERTIFICATE_PATH` is set, write a sealed reuse certificate JSON for inspection.
/// Failures to seal or write are reported on stderr and never convert a hit into a miss.
fn maybe_write_certificate(
    record: &StoredExecution,
    guards: Option<&GuardReport>,
    decision: CacheDecision,
) {
    let Some(path) = std::env::var_os("TRACEJIT_CERTIFICATE_PATH") else {
        return;
    };
    let issued = match issue_certificate(
        record,
        guards,
        decision,
        record.last_decision.reason.clone(),
    ) {
        Ok(certificate) => certificate,
        Err(error) => {
            eprintln!("tracejit: certificate issue failed: {error}");
            return;
        }
    };
    let sealed = match seal_certificate(issued) {
        Ok(certificate) => certificate,
        Err(error) => {
            eprintln!("tracejit: certificate seal failed: {error}");
            return;
        }
    };
    match serde_json::to_vec_pretty(&sealed) {
        Ok(bytes) => {
            if let Err(error) = fs::write(&path, bytes) {
                eprintln!(
                    "tracejit: could not write certificate to {}: {error}",
                    path.to_string_lossy()
                );
            }
        }
        Err(error) => eprintln!("tracejit: certificate encode failed: {error}"),
    }
}

fn count_effects(effects: &[EffectRecord]) -> EffectCounts {
    effects.iter().fold(
        EffectCounts {
            reads: 0,
            writes: 0,
            controls: 0,
            unknown: 0,
        },
        |mut counts, record| {
            match record.effect {
                Effect::Read(_) => counts.reads += 1,
                Effect::Write(_) => counts.writes += 1,
                Effect::Control(_) => counts.controls += 1,
                Effect::Unknown(_) => counts.unknown += 1,
            }
            counts
        },
    )
}

fn count_irreversible_effects(effects: &[EffectRecord]) -> usize {
    effects
        .iter()
        .filter(|record| !record.effect.properties().reversible)
        .count()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;
    use tracejit_effects::{FileRead, FileWrite};

    #[test]
    fn unsupported_platform_explains_why_reuse_is_unavailable() {
        let report = doctor();
        if cfg!(all(target_os = "linux", target_arch = "x86_64")) {
            assert!(report.supported);
        } else {
            assert!(!report.supported);
            assert!(!report.ptrace);
            let text = report.problems.join("\n");
            assert!(text.contains("Linux x86_64"));
            assert!(text.contains(&report.os));
            assert!(text.contains(&report.arch));
        }
    }

    #[test]
    fn read_before_write_remains_a_dependency() {
        let path = PathBuf::from("/input");
        let hash = Hash::from(blake3::hash(b"before"));
        let effects = vec![
            EffectRecord {
                sequence: 0,
                pid: 1,
                effect: Effect::Read(ReadEffect::File(FileRead {
                    prestate_snapshot: false,
                    path: path.clone(),
                    hash: Some(hash),
                    fingerprint: None,
                })),
            },
            EffectRecord {
                sequence: 1,
                pid: 1,
                effect: Effect::Write(WriteEffect::File(FileWrite {
                    path: path.clone(),
                    operation: FileWriteKind::CreateOrModify,
                    allows_create: Some(false),
                })),
            },
        ];
        assert!(matches!(
            reconstruct_dependencies(&effects).as_slice(),
            [InputDependency::File { expected_hash, .. }] if *expected_hash == hash
        ));
    }

    #[test]
    fn write_then_read_is_not_an_input_dependency() {
        let path = PathBuf::from("/output");
        let effects = vec![
            EffectRecord {
                sequence: 0,
                pid: 1,
                effect: Effect::Write(WriteEffect::File(FileWrite {
                    path: path.clone(),
                    operation: FileWriteKind::CreateOrModify,
                    allows_create: Some(false),
                })),
            },
            EffectRecord {
                sequence: 1,
                pid: 1,
                effect: Effect::Read(ReadEffect::File(tracejit_effects::FileRead {
                    prestate_snapshot: false,
                    path,
                    hash: Some(Hash::from(blake3::hash(b"output"))),
                    fingerprint: None,
                })),
            },
        ];
        assert!(reconstruct_dependencies(&effects).is_empty());
    }

    #[test]
    fn stat_start_ticks_skip_spaces_inside_comm() {
        let stat = "12 (trace jit) S 1 1 1 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 424242 0";
        assert_eq!(start_ticks_from_stat(stat), Some(424242));
    }

    #[test]
    fn simplified_admission_declines_cheap_and_frequently_invalidating_identities() {
        let cheap = AdmissionCost {
            direct_ns: 2_000_000,
            hit_ns: 1_000_000,
            cold_ns: 3_000_000,
            hits: 0,
            skips: 0,
            deopts: 0,
            updated_ms: 0,
        };
        assert!(!admission_is_worth_tracing(&cheap));

        let expensive = AdmissionCost {
            direct_ns: 300_000_000,
            hit_ns: 6_000_000,
            cold_ns: 312_000_000,
            hits: 0,
            skips: 0,
            deopts: 0,
            updated_ms: 0,
        };
        assert!(admission_is_worth_tracing(&expensive));

        let invalidating = AdmissionCost {
            direct_ns: 300_000_000,
            hit_ns: 6_000_000,
            cold_ns: 312_000_000,
            hits: 0,
            skips: 0,
            deopts: 100,
            updated_ms: 0,
        };
        assert!(!admission_is_worth_tracing(&invalidating));

        let stable = AdmissionCost {
            direct_ns: 300_000_000,
            hit_ns: 6_000_000,
            cold_ns: 312_000_000,
            hits: 20,
            skips: 0,
            deopts: 0,
            updated_ms: 0,
        };
        assert!(admission_is_worth_tracing(&stable));

        // One invalidation after a single hit is still allowed: the next run can recover it. Two
        // invalidations against one hit are not, which stops the edit-every-run loop.
        let balanced = AdmissionCost {
            hits: 1,
            deopts: 1,
            ..stable
        };
        assert!(admission_is_worth_tracing(&balanced));
        let losing = AdmissionCost {
            hits: 1,
            deopts: 2,
            ..stable
        };
        assert!(!admission_is_worth_tracing(&losing));
    }

    fn cache_status_scratch() -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "tracejit-cache-status-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .expect("clock")
                .as_nanos()
        ));
        std::fs::create_dir(&path).expect("scratch directory");
        path
    }

    #[test]
    fn missing_cache_directory_is_creatable_when_an_ancestor_is_writable() {
        let root = cache_status_scratch();
        let cache = root.join("missing").join("tracejit");
        assert_eq!(cache_path_state(&cache), CachePathState::Creatable);
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn existing_cache_directory_is_writable_without_being_created() {
        let root = cache_status_scratch();
        let cache = root.join("tracejit");
        std::fs::create_dir(&cache).unwrap();
        assert_eq!(cache_path_state(&cache), CachePathState::Writable);
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn cache_path_fails_closed_when_it_cannot_be_created() {
        let root = cache_status_scratch();
        let blocked = root.join("blocked");
        std::fs::write(&blocked, b"not a directory").unwrap();
        assert_eq!(
            cache_path_state(&blocked.join("tracejit")),
            CachePathState::Unwritable
        );

        let sealed = root.join("sealed");
        std::fs::create_dir(&sealed).unwrap();
        let original_mode = std::fs::metadata(&sealed).unwrap().permissions().mode();
        let mut sealed_permissions = std::fs::metadata(&sealed).unwrap().permissions();
        sealed_permissions.set_mode(0o555);
        std::fs::set_permissions(&sealed, sealed_permissions).unwrap();
        let sealed_state = cache_path_state(&sealed.join("tracejit"));
        let mut restore = std::fs::metadata(&sealed).unwrap().permissions();
        restore.set_mode(original_mode);
        std::fs::set_permissions(&sealed, restore).unwrap();
        assert_eq!(sealed_state, CachePathState::Unwritable);
        let _ = std::fs::remove_dir_all(root);
    }
}
