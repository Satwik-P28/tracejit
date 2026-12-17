pub mod admission_adaptive;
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
    now_unix_ms, AdmissionBlock, AdmissionCost, Cache, CacheDecision, CacheError, DecisionRecord,
    OutputKind, RestorePolicy, StoredExecution,
};
use tracejit_effects::{
    classify, reconstruct_dependencies, DeterminismClass, Effect, EffectRecord, EnvironmentRead,
    ExecutionIdentity, FileWriteKind, Hash, InputDependency, ReadEffect, RuntimeIdentity, Trace,
    WriteEffect,
};
use tracejit_guards::{
    apply_inherited_stream_offsets, canonical_hash, compile_guards, current_runtime_identity,
    hash_file, inherited_descriptor_beyond_stdin, validate_all,
    validate_all_observing_destinations, verify_inherited_stream_offsets, Guard, GuardError,
    GuardMode, GuardReport,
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
    /// Opt-in (`--elide-identical-restore`): skip the restore of an output whose destination
    /// already holds the recorded post-state. `false` is the unmodified restore path.
    pub elide_identical_restore: bool,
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
    /// B2's measured cost model plus the observed reuse rate: trace only when one reuse repays
    /// the predicted trace premium with a 25 % margin. Opt-in; see
    /// [`admission_adaptive`].
    Adaptive,
    /// Never trace or reuse; run the command directly.
    Never,
}

/// A hit costs process startup, identity, SQLite lookup, guards and restoration. A command whose
/// native runtime is below this is not worth caching even if it would always hit.
///
/// Public so the admission test can state the rule in the same units the policy uses instead of
/// hard-coding a millisecond value next to a wall-clock assumption about the host.
pub const HIT_COST_FLOOR_NS: u64 = 6_000_000;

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

    /// Test-only: change a destination's mode after the permission guards accepted the execution
    /// and before the cache validates the destination. `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH`
    /// names an absolute path; its mode becomes 0600, with the inode, name and link count kept.
    pub fn maybe_test_mutate_after_guard_acceptance() {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let Some(value) = std::env::var_os("TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH") else {
                return;
            };
            let path = Path::new(&value);
            if !path.is_absolute() {
                return;
            }
            let _ = fs::set_permissions(path, fs::Permissions::from_mode(0o600));
        }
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
        if text.is_empty() || !text.len().is_multiple_of(2) {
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
    #[serde(skip)]
    pub stdout: Vec<u8>,
    #[serde(skip)]
    pub stderr: Vec<u8>,
    pub exit_code: i32,
    /// How the command stopped. Present for every run this version records; `None` only for a
    /// report reconstructed from a record written before termination was typed.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub termination: Option<tracejit_effects::Termination>,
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
    /// Outputs left in place because they already held the recorded post-state. Zero unless
    /// `--elide-identical-restore` is on. The comparison read happens inside `cas_restore_ns`.
    #[serde(default)]
    pub elided_outputs: u64,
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

pub fn run(options: RunOptions) -> Result<RunReport, CoreError> {
    let timing = phase_timing_enabled();
    let mark = Instant::now();
    let prepared = PreparedExecution::new(&options.command, options.contract)?;
    let identity_prepare_ns = phase_elapsed(timing, mark);
    // An ordinary invocation never reads a record, so it never opens a cache. `admission = never`
    // with no enforcement tier and no contract is native execution: opening SQLite, creating the
    // root and writing an admission row are costs paid for a decision the policy already made, and
    // a cache root that is missing, read-only, occupied by a regular file, corrupt or untrusted
    // could abort a run that was never going to consult it. Reuse is disabled on this path, so
    // cache integrity is irrelevant to its correctness and the native path needs no cache at all.
    if options.admission == Admission::Never && !options.enforce && options.contract.is_none() {
        return run_direct(
            &prepared,
            None,
            None,
            "admission policy disabled caching for this run",
            options.contract,
        );
    }
    let mut cache = Cache::open(&options.cache_root)?;
    let open = cache.open_timings;
    let mark = Instant::now();
    let lookup_key = prepared.lookup_key()?;
    // A miss with no candidate has no other visible cause, so a host that cannot reproduce a key
    // can be diagnosed from the run page. The variable is a supervisor knob and is filtered out of
    // the identity, so setting it cannot change the key it prints.
    if std::env::var_os("TRACEJIT_DEBUG_LOOKUP").is_some() {
        eprintln!("lookup key {lookup_key}");
        eprintln!(
            "lookup identity {}",
            String::from_utf8_lossy(&prepared.runtime_identity_bytes)
        );
    }
    let lookup_key_ns = phase_elapsed(timing, mark);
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
                    Some(&cache),
                    Some(lookup_key),
                    &reason,
                    options.contract,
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
            Some(&cache),
            Some(lookup_key),
            &reason,
            options.contract,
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
    if std::env::var_os("TRACEJIT_DEBUG_LOOKUP").is_some() {
        eprintln!("candidates {}", candidates.len());
        for candidate in &candidates {
            match candidate.decode() {
                Some(decoded) => eprintln!("candidate {} {}", decoded.id, decoded.classification),
                None => eprintln!("candidate <undecodable>"),
            }
        }
    }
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

    // Set when the adaptive rule admits or bootstraps this invocation, so the trace report can say
    // why it was traced. It explains a cost decision; it never changes what the child does.
    let mut admission_note: Option<String> = None;

    if options.admission != Admission::Always {
        let reusable = decoded_for_admission.iter().any(|candidate| {
            candidate.classification.cache_eligible()
                && candidate.contract.as_deref() == options.contract.map(|contract| contract.id())
        });
        let mut run_without_cache = options.admission == Admission::Never;
        let mut reason: String = "admission policy disabled caching for this run".into();
        // An identity whose record must never be reused is answered from durable state, before
        // any candidate is decoded or read. Two states block reuse. The abandonment stamp is
        // written by measured evidence: the record's measured hit was not cheaper than its run, so
        // neither a hit nor a second trace can pay. A pending evaluation is a claim that was
        // written before an adaptive hit and never cleared: the decision that authorises reuse was
        // never recorded, so the record cannot be judged durably. Both refuse the record for ever,
        // and both are durable, because `tracejit run` is one process per command and a refusal
        // held only in memory bounds nothing (review finding B19). Every measuring policy honours
        // them, because the state is a property of the record, not of the policy that wrote it
        // (review finding B24). `always` never reads this state: it does not consult measured cost
        // at all, which is what "trace and cache every invocation" means (review finding B28).
        if options.admission != Admission::Never {
            match cache.admission_block(lookup_key)? {
                Some(AdmissionBlock::Abandoned) => return run_direct(
                    &prepared,
                    Some(&cache),
                    Some(lookup_key),
                    "the admission policy abandoned this identity: its measured hit cost was not \
                     below its native runtime, so neither a hit nor a second trace can pay; \
                     running natively",
                    options.contract,
                ),
                Some(AdmissionBlock::PendingEvaluation) => {
                    return run_direct(
                        &prepared,
                        Some(&cache),
                        Some(lookup_key),
                        "a pending admission evaluation for this identity was never cleared: the \
                     decision that authorises reuse is not durable, so neither a hit nor a second \
                     trace can pay; running natively",
                        options.contract,
                    )
                }
                None => {}
            }
        }
        let measuring = matches!(
            options.admission,
            Admission::Auto | Admission::AutoLegacy | Admission::Adaptive
        );
        if measuring && !reusable {
            // A record that was classified ineligible has already answered the question: tracing
            // this identity again cannot produce a reusable entry, so pay for it once, not forever.
            if !decoded_for_admission.is_empty()
                && decoded_for_admission
                    .iter()
                    .all(|candidate| !candidate.classification.cache_eligible())
            {
                run_without_cache = true;
                reason = "admission policy: the recorded classification is not eligible for reuse"
                    .into();
            }
        }
        if measuring && !reusable && !run_without_cache {
            // A changed executable, environment or contract is a different identity, so it has its
            // own (usually absent) cost sample and is re-examined from scratch.
            let cost = cache.admission_cost(lookup_key)?.filter(|cost| {
                now_unix_ms().saturating_sub(cost.updated_ms)
                    <= admission_adaptive::ADMISSION_SAMPLE_TTL_MS
            });
            match cost {
                None => {
                    run_without_cache = true;
                    reason = if options.admission == Admission::Adaptive {
                        admission_adaptive::decide(None).reason()
                    } else {
                        "admission policy is measuring this command before deciding whether to cache".into()
                    };
                }
                Some(cost) => {
                    let (profitable, refusal) = match options.admission {
                        Admission::AutoLegacy => (admission_is_profitable(&cost), None),
                        Admission::Adaptive => {
                            let decision = admission_adaptive::decide(Some(&cost));
                            let mut admitted = decision.admit;
                            let mut refusal = decision.reason();
                            if !admitted && decision.bootstrap {
                                // One explicitly budgeted exploration trace per identity: the host
                                // ceilings cannot justify a trace for this identity, and one
                                // measured trace settles its cold and hit cost. The reservation is
                                // checked and charged in one statement, so the exploration spend
                                // of this cache stays bounded.
                                let charge =
                                    admission_adaptive::bootstrap_charge_ns(decision.direct_ns);
                                if cache.reserve_admission_bootstrap(
                                    charge,
                                    admission_adaptive::BOOTSTRAP_BUDGET_NS,
                                )? {
                                    admitted = true;
                                    admission_note = Some(decision.bootstrap_reason());
                                } else {
                                    refusal = format!(
                                        "{}; exploration budget exhausted",
                                        decision.reason()
                                    );
                                }
                            } else if admitted {
                                admission_note = Some(decision.reason());
                            }
                            (admitted, Some(refusal))
                        }
                        _ => (admission_is_worth_tracing(&cost), None),
                    };
                    if !profitable {
                        run_without_cache = true;
                        reason = refusal.unwrap_or_else(|| {
                            "admission policy estimates that a trace cannot repay itself for this identity".into()
                        });
                    }
                }
            }
        }
        if run_without_cache {
            return run_direct(
                &prepared,
                Some(&cache),
                Some(lookup_key),
                &reason,
                options.contract,
            );
        }
    }

    // A record whose standard input has no content identity cannot be matched safely: the bytes the
    // command would read are unknown, so reuse is refused instead of falling back to descriptor
    // metadata. The command still runs, and its own record carries the same refusal.
    if let tracejit_effects::StdinIdentity::Unfingerprintable { reason } =
        &prepared.runtime_identity.stdin
    {
        return run_direct(
            &prepared,
            Some(&cache),
            Some(lookup_key),
            &format!("standard input cannot be fingerprinted for reuse: {reason}"),
            options.contract,
        );
    }

    let mut last_guard_report = None;
    let mut last_deopt_reason: Option<String> = None;
    let mut refusal_reasons: Vec<String> = Vec::new();
    let mut guard_refusals: Vec<String> = Vec::new();
    let mut enforcement_candidate = None;

    for encoded in candidates {
        let mark = Instant::now();
        let Some(mut candidate) = encoded.decode() else {
            // A record that cannot be decoded used to be skipped without a word, so a corrupt
            // record and an empty cache looked identical in the report.
            record_refusal(
                &mut refusal_reasons,
                &mut last_deopt_reason,
                "a stored record could not be decoded; retracing".into(),
            );
            continue;
        };
        phases.record_decode_ns = phases
            .record_decode_ns
            .saturating_add(phase_elapsed(timing, mark));
        if candidate.contract.as_deref() != options.contract.map(|contract| contract.id()) {
            record_refusal(
                &mut refusal_reasons,
                &mut last_deopt_reason,
                format!(
                    "the record was written for contract {:?} and this run uses {:?}; retracing",
                    candidate.contract,
                    options.contract.map(|contract| contract.id())
                ),
            );
            continue;
        }
        // P0-F1 gate: the occurrence manifest, the independent ordinary-effect anchors and the
        // compiled guards must agree before any stream is loaded or destination touched. A record
        // with a current version but an omitted observation, guard or payload is refused here.
        if let Err(reason) = admit_permission_manifest(&candidate) {
            record_refusal(&mut refusal_reasons, &mut last_deopt_reason, reason);
            continue;
        }
        let can_reuse = candidate.classification.cache_eligible()
            && (!options.enforce || candidate.classification == DeterminismClass::Proven);
        // A record written before termination was typed stored a signal termination as
        // 128 + signal, indistinguishable from a real exit status in that range. Refuse it once:
        // the retrace writes a typed record, which is then reusable if nothing else refuses it.
        let signal_ambiguous =
            candidate.termination.is_none() && (128..=255).contains(&candidate.exit_code);
        let signal_terminated = matches!(
            candidate.termination,
            Some(tracejit_effects::Termination::Signaled { .. })
        );
        if can_reuse && (signal_ambiguous || signal_terminated) {
            record_refusal(
                &mut refusal_reasons,
                &mut last_deopt_reason,
                if signal_terminated {
                    "the recorded execution was terminated by a signal, which a replay cannot reproduce; retracing".into()
                } else {
                    "the record predates typed termination and its exit status is signal-ambiguous; retracing".into()
                },
            );
            continue;
        }
        if !can_reuse {
            // Say why, so a record that is present but not reusable is not reported as a plain
            // miss. An enforced run reuses only a `Proven` record; anything else is refused here.
            record_refusal(
                &mut refusal_reasons,
                &mut last_deopt_reason,
                if options.enforce && candidate.classification != DeterminismClass::Proven {
                    format!(
                        "the record is {:?} and an enforced run reuses only a Proven record; retracing",
                        candidate.classification
                    )
                } else {
                    format!(
                        "the record is {:?} and is not eligible for reuse; retracing",
                        candidate.classification
                    )
                },
            );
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
                record_refusal(
                    &mut refusal_reasons,
                    &mut last_deopt_reason,
                    format!("cached object {hash} is corrupt; retracing"),
                );
                continue;
            }
            Err(error) => return Err(error.into()),
        };

        if let Err(error) = verify_inherited_stream_offsets(&candidate.guards) {
            record_refusal(
                &mut refusal_reasons,
                &mut last_deopt_reason,
                format!("inherited stream offset could not be reproduced ({error}); retracing"),
            );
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
        // The permission guards decide reuse against the live destination. Their observations are
        // the authorization the restore must retain, so they are collected by the same pass that
        // makes the decision rather than read again afterwards.
        let (guards, observed_destinations) =
            validate_all_observing_destinations(&candidate.guards, options.guard_mode);
        phases.guard_validation_ns = phases
            .guard_validation_ns
            .saturating_add(phase_elapsed(timing, mark));
        let admitted = match reuse_hit::GuardsPassed::admit(guards) {
            Ok(admitted) => admitted,
            Err(failed) => {
                // A guard failure is not an ineligible record: the retrace records the failed
                // guards, so the new execution is reported as Deoptimized. Its reason is kept
                // apart from `last_deopt_reason` for that reason, and it is used only to explain a
                // run that takes the enforcement path instead.
                let reason = failed.failure.as_ref().map_or_else(
                    || "a recorded guard failed; retracing".to_owned(),
                    |failure| {
                        format!(
                            "{} (expected {}, observed {})",
                            failure.reason, failure.expected, failure.actual
                        )
                    },
                );
                if !guard_refusals.contains(&reason) {
                    guard_refusals.push(reason);
                }
                if last_guard_report.is_none() {
                    last_guard_report = Some(failed);
                }
                continue;
            }
        };
        let verified = admitted.with_verified_streams(stdout, stderr);

        // The states the permission guards observed are carried into the restore. Without this the
        // cache would authorize itself from a fresh read, and a destination changed after guard
        // acceptance would silently become the state reuse was never granted for.
        let authorized = match authorized_destinations(&candidate.outputs, &observed_destinations) {
            Ok(authorized) => authorized,
            Err(reason) => {
                record_refusal(&mut refusal_reasons, &mut last_deopt_reason, reason);
                continue;
            }
        };
        // Outputs are staged and every object is verified before any destination is mutated, so a
        // corrupt object or precondition failure stops here without changing the workspace.
        //
        // A `FileMetadata`, `SymlinkMetadata`, `DirectoryEnumerated`, `FilesystemStats` or
        // `InheritedStream` guard makes this record's own observation of a path part of the record.
        // That observation includes the inode number and `ctime`, which no hit of any kind
        // reproduces, so such a path is never elided. Only guards that carry a `FileFingerprint`
        // are named, because only those compare either field; the match is on the exact `PathBuf`
        // the guard recorded. Computed only for the opt-in tier: the default path allocates nothing
        // new.
        let observed_output_metadata: Vec<PathBuf> = if options.elide_identical_restore {
            candidate
                .guards
                .iter()
                .filter_map(|guard| match guard {
                    Guard::FileMetadata { path, .. }
                    | Guard::DirectoryOpened { path, .. }
                    | Guard::SymlinkMetadata { path, .. }
                    | Guard::DirectoryEnumerated { path, .. } => Some(path.clone()),
                    Guard::FilesystemStats {
                        path,
                        fingerprint: Some(_),
                        ..
                    }
                    | Guard::InheritedStream {
                        path,
                        fingerprint: Some(_),
                        ..
                    } => Some(path.clone()),
                    _ => None,
                })
                .collect()
        } else {
            Vec::new()
        };
        let mark = Instant::now();
        // Durable pre-use authorisation (review finding B19). Before an adaptive hit that needs a
        // measured decision restores anything, the claim is written to the cache, and it is
        // cleared only after that decision is durably recorded. If the claim cannot be written the
        // hit is not served and no adaptive decision is taken: the command runs natively.
        let pending_claimed = options.admission == Admission::Adaptive;
        if pending_claimed {
            if let Err(error) = cache.begin_admission_evaluation(lookup_key) {
                return run_direct(
                    &prepared,
                    Some(&cache),
                    Some(lookup_key),
                    &format!(
                        "adaptive admission could not record the pending evaluation that \
                         authorises a hit ({error}); running natively instead of serving a record \
                         that cannot be judged durably"
                    ),
                    options.contract,
                );
            }
        }
        // Test hook: changes a destination after the permission guards accepted the execution and
        // before the cache validates it. Unset in production.
        toctou::maybe_test_mutate_after_guard_acceptance();
        let restore = cache.restore_outputs_authorized(
            &candidate.outputs,
            &authorized,
            RestorePolicy {
                elide_identical: options.elide_identical_restore,
                observed_metadata_paths: &observed_output_metadata,
            },
        );
        phases.cas_restore_ns = phase_elapsed(timing, mark);
        match restore {
            Ok(outcome) => {
                phases.elided_outputs = outcome.elided;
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
                    let mut reason =
                        "inherited stream state could not be reproduced; the execution was retraced"
                            .to_owned();
                    // The workspace already holds the restored output. A refused record write is
                    // bookkeeping and must not replace the retraced result (review finding B29).
                    if let Err(error) = cache.put_execution(&candidate) {
                        reason.push_str(&format!(
                            "; the deoptimised record was not persisted: {error}"
                        ));
                    }
                    if pending_claimed {
                        if let Some(note) = release_pending_evaluation(&cache, lookup_key) {
                            reason.push_str(&format!("; {note}"));
                        }
                    }
                    return execute_and_store(
                        prepared,
                        cache,
                        lookup_key,
                        Some(guards),
                        Some(reason),
                        None,
                    );
                }
                // Typestate gate: streams become exposable only after restore + offset apply.
                let hit = verified.expose_after_restore();
                let runtime_ns = started.elapsed().as_nanos();
                // The cost history exists for the admission policy. `always` never consults it,
                // so writing a row on every one of its hits is pure warm path cost; `never` never
                // reaches a hit. Skip the read and upsert. This is bookkeeping after the hit has
                // already been produced: a failure is recorded on the report, never raised.
                let mut bookkeeping_errors: Vec<String> = Vec::new();
                let mut cost_history_recorded = true;
                if options.admission != Admission::Always {
                    if let Err(error) =
                        cache.record_hit(lookup_key, u64::try_from(runtime_ns).unwrap_or(u64::MAX))
                    {
                        cost_history_recorded = false;
                        bookkeeping_errors
                            .push(format!("admission cost history was not recorded: {error}"));
                    }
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
                    // Bookkeeping on the record, after the hit has been restored. A refusal here
                    // used to replace a completed hit with exit 1, no output and no report, even
                    // though the workspace already held the canonical bytes (review finding B22).
                    // The hit is the user's result; the record write is not part of it.
                    if let Err(error) = cache.put_execution(&candidate) {
                        bookkeeping_errors
                            .push(format!("the execution record was not persisted: {error}"));
                    }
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
                // Bounded reconsideration. The hit is served and its measured cost is now in the
                // history, so the record can be judged on measurement instead of an estimate. The
                // decision is taken under the durable claim written above, and the claim is
                // cleared only after that decision is committed. An abandoned record is never
                // served again, and neither is a record whose claim could not be cleared (review
                // finding B19): the decision cannot repeat or oscillate across invocations.
                if options.admission == Admission::Adaptive {
                    let mut abandonment_recorded = true;
                    match cache.admission_cost(lookup_key) {
                        Ok(Some(cost)) => {
                            if let Some(reason) =
                                admission_adaptive::abandonment(&cost, now_unix_ms())
                            {
                                match cache.abandon_admission(lookup_key) {
                                    Ok(()) => report.reasons.push(format!(
                                        "adaptive admission abandons this record for later \
                                         invocations: {reason}"
                                    )),
                                    Err(error) => {
                                        abandonment_recorded = false;
                                        report.reasons.push(format!(
                                            "adaptive admission could not abandon this record: \
                                             {error}; the pending evaluation stays recorded, so \
                                             this record will not be reused"
                                        ));
                                    }
                                }
                            }
                        }
                        Ok(None) => {}
                        Err(error) => {
                            abandonment_recorded = false;
                            report.reasons.push(format!(
                                "adaptive admission could not read this record's cost \
                                 history: {error}; the pending evaluation stays recorded, so \
                                 this record will not be reused"
                            ));
                        }
                    }
                    if cost_history_recorded && abandonment_recorded {
                        if let Some(note) = release_pending_evaluation(&cache, lookup_key) {
                            bookkeeping_errors.push(note);
                        }
                    }
                }
                report.reasons.extend(bookkeeping_errors);
                return Ok(report);
            }
            Err(CacheError::CorruptObject { hash }) => {
                if pending_claimed {
                    if let Some(note) = release_pending_evaluation(&cache, lookup_key) {
                        refusal_reasons.push(note);
                    }
                }
                record_refusal(
                    &mut refusal_reasons,
                    &mut last_deopt_reason,
                    format!("cached object {hash} is corrupt; retracing"),
                );
                continue;
            }
            // A destination precondition can fail even though no dependency changed: a hard link
            // to an output, for example, is neither a recorded input nor an input mutation, so no
            // guard observes it. Refusing the cache entry is correct, but aborting the command is
            // not, because the identical command line succeeds when simply executed again.
            Err(error @ CacheError::OutputPrecondition { .. }) => {
                if pending_claimed {
                    if let Some(note) = release_pending_evaluation(&cache, lookup_key) {
                        refusal_reasons.push(note);
                    }
                }
                if refused_restore_must_abort(&candidate.outputs, &error) {
                    return Err(error.into());
                }
                record_refusal(
                    &mut refusal_reasons,
                    &mut last_deopt_reason,
                    format!("{error}; retracing"),
                );
                continue;
            }
            Err(error) => {
                if pending_claimed {
                    if let Some(note) = release_pending_evaluation(&cache, lookup_key) {
                        refusal_reasons.push(note);
                    }
                }
                return Err(error.into());
            }
        }
    }

    if let Some(mut candidate) = enforcement_candidate {
        let guards = validate_all(&candidate.guards, options.guard_mode);
        if guards.failure.is_none() {
            let sandbox = policy_from_record(&candidate);
            let mut reason = if sandbox.is_some() {
                "executed under policy compiled from the guarded profile".to_owned()
            } else {
                "enforcement unavailable for the recorded output policy; execution remains guarded"
                    .to_owned()
            };
            // The newest candidate was refused before this record was chosen, and that refusal is
            // the one that decided this run. Keep it, so an enforced re-execution of a newer record
            // is not reported as a policy choice.
            if let Some(refusal) = last_deopt_reason.take() {
                reason = format!("{refusal}; {reason}");
            }
            if !guard_refusals.is_empty() {
                reason = format!("{}; {reason}", guard_refusals.join("; "));
            }
            return execute_and_store(
                prepared,
                cache,
                lookup_key,
                Some(guards),
                Some(reason),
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
        let mut reason = "cached execution deoptimized before enforcement".to_owned();
        // The command has not started yet, and the record write is bookkeeping: a refusal is
        // stated on the report instead of aborting the run (review finding B29).
        if let Err(error) = cache.put_execution(&candidate) {
            reason.push_str(&format!(
                "; the deoptimised record was not persisted: {error}"
            ));
        }
        return execute_and_store(
            prepared,
            cache,
            lookup_key,
            Some(guards),
            Some(reason),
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
    let reason = match admission_note {
        Some(note) => format!("{note}; {reason}"),
        None => reason,
    };
    execute_and_store(prepared, cache, lookup_key, None, Some(reason), None)
}

pub fn analyze(command: Vec<OsString>) -> Result<RunReport, CoreError> {
    let prepared = PreparedExecution::new(&command, None)?;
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
        guards: None,
        reasons: classification.reasons,
        stdout: outcome.stdout,
        stderr: outcome.stderr,
        exit_code: trace.execution.exit_code,
        termination: trace.execution.termination,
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
fn run_direct(
    prepared: &PreparedExecution,
    cache: Option<&Cache>,
    lookup_key: Option<Hash>,
    reason: &str,
    contract: Option<tracejit_trace::Contract>,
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
    // `ExitStatus::code` returns `None` when the child died by a signal. Reporting that as -1 and
    // letting the CLI clamp it into 0..=255 turned a killed command into shell success. The typed
    // termination keeps the distinction, and the shell-visible status follows the Bash convention
    // (128 + signal). This returns a numeric status; the wrapper itself is not signal-killed, and
    // nothing here claims process-level signal equivalence.
    #[cfg(unix)]
    let termination = {
        use std::os::unix::process::ExitStatusExt;
        match output.status.code() {
            Some(code) => Some(tracejit_effects::Termination::Exited { code }),
            None => output
                .status
                .signal()
                .map(|signal| tracejit_effects::Termination::Signaled {
                    signal,
                    core_dumped: output.status.core_dumped(),
                }),
        }
    };
    #[cfg(not(unix))]
    let termination = output
        .status
        .code()
        .map(|code| tracejit_effects::Termination::Exited { code });
    let exit_code = termination.map_or(1, tracejit_effects::Termination::shell_status);
    // The result is assembled before any bookkeeping is attempted. The admission cost history is
    // bookkeeping: when it cannot be written, the completed native run keeps its bytes, its status
    // and its report, and the failure is recorded on the report. Revision 2 propagated the error,
    // so a refused admission write turned a finished native run into exit 1 with no output.
    let mut report = RunReport {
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
        stdout: output.stdout,
        stderr: output.stderr,
        exit_code,
        termination,
        phases: None,
    };
    if let (Some(cache), Some(lookup_key)) = (cache, lookup_key) {
        if let Err(error) =
            cache.record_native_direct(lookup_key, u64::try_from(runtime_ns).unwrap_or(u64::MAX))
        {
            let note = format!("admission cost history was not recorded: {error}");
            report.reasons.push(note.clone());
            report.decision_reason = Some(format!("{reason}; {note}"));
        }
    }
    Ok(report)
}

/// Whether a refused restoration must abort the command instead of retracing.
///
/// A refused *deletion* stays fatal: re-running such a command would act on the substituted path
/// instead of restoring a recorded absence. A refused *replacement* can be retraced because
/// re-executing rewrites the output itself. The cache names the destination it refused, so the
/// decision is made from the record, not from the error text: a refusal for a path this record
/// only replaces is never treated as a refused deletion.
fn refused_restore_must_abort(
    outputs: &[tracejit_cache::OutputArtifact],
    error: &CacheError,
) -> bool {
    match error {
        CacheError::OutputPrecondition { path, .. } => outputs
            .iter()
            .any(|output| output.path == *path && output.content.is_none()),
        _ => false,
    }
}

/// Remembers why a stored record was refused, and keeps the joined list in `last`.
///
/// A miss can have several candidates, and the decisive one is not always the first: an enforced
/// run refuses a `Guarded` record before it reaches the `Proven` record that the same key holds.
/// Keeping every distinct reason is what makes such a run explainable.
/// Releases the durable pending evaluation that authorised a hit.
///
/// Called after the hit's decision is committed, and on every path where the hit was not served.
/// A failed clear is reported and never raised: the record stays refused for ever, which is the
/// fail-closed outcome, and a bookkeeping failure must not replace a result (review finding B19).
fn release_pending_evaluation(cache: &Cache, lookup_key: Hash) -> Option<String> {
    cache
        .clear_admission_evaluation(lookup_key)
        .err()
        .map(|error| {
            format!(
            "the pending admission evaluation could not be cleared: {error}; this record will not \
             be reused"
        )
        })
}

fn record_refusal(reasons: &mut Vec<String>, last: &mut Option<String>, reason: String) {
    if !reasons.contains(&reason) {
        reasons.push(reason);
    }
    *last = Some(reasons.join("; "));
}

fn execute_and_store(
    prepared: PreparedExecution,
    mut cache: Cache,
    lookup_key: Hash,
    guard_report: Option<GuardReport>,
    mut decision_reason: Option<String>,
    sandbox: Option<SandboxPolicy>,
) -> Result<RunReport, CoreError> {
    let cold_started = Instant::now();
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
    let cold_started_ns = cold_started.elapsed().as_nanos();
    let report = store_outcome(
        prepared,
        &mut cache,
        lookup_key,
        guard_report,
        decision_reason,
        outcome,
    )?;
    // The only place the traced invocation's own cost is known. The sample is the traced child's
    // measured runtime, the same unit as the direct and hit samples the rule reads, so a premium
    // `C - D` is a difference of like quantities. If the trace did not report a runtime, the wall
    // cost of the traced invocation is the conservative stand-in. It is a cost sample, not an
    // observation of the program, so it can never influence reuse.
    let cold_ns = if report.runtime_ns == 0 {
        u64::try_from(cold_started_ns).unwrap_or(u64::MAX)
    } else {
        u64::try_from(report.runtime_ns).unwrap_or(u64::MAX)
    };
    // Bookkeeping after the traced run has completed. The record and the output are already
    // stored; a cost-history failure is recorded on the report and never replaces the result.
    let deoptimized = report.cache_decision == Some(CacheDecision::Deoptimized);
    let mut report = report;
    if let Err(error) = cache.record_cold(lookup_key, cold_ns, deoptimized) {
        report
            .reasons
            .push(format!("admission cost history was not recorded: {error}"));
    }
    Ok(report)
}

/// The authorized destination snapshot, taken from the states the permission guards observed.
///
/// Every output must have been observed: an output whose destination the guards did not decide
/// against has no authorization to bind, so the restore is refused instead of guessing. The state
/// is the observed pre-state, never the artifact's final metadata, because a creation, a write
/// pre-state and a metadata transition legitimately authorize different pre-states.
///
/// Every observation of one destination contributes to its authorization, and different guards
/// inspect the same path under different predicates: an existing-write guard requires permission
/// equality, while a metadata guard compares identity without the mode. Taking the last
/// observation would let a later, weaker check replace an earlier, stricter one. All observations
/// of a destination must therefore agree exactly, link count included; a disagreement is a refusal
/// rather than a choice between them.
fn authorized_destinations(
    outputs: &[tracejit_cache::OutputArtifact],
    observed: &[(PathBuf, tracejit_effects::PathState)],
) -> Result<Vec<tracejit_cache::AuthorizedDestination>, String> {
    use tracejit_effects::PathState;
    let mut authorized = Vec::with_capacity(outputs.len());
    for output in outputs {
        let mut states = observed
            .iter()
            .filter(|(path, _)| path == &output.path)
            .map(|(_, state)| *state);
        let Some(first) = states.next() else {
            return Err(format!(
                "the permission guards observed no destination state for {}; retracing",
                output.path.display()
            ));
        };
        for other in states {
            if !same_observation(&first, &other) {
                return Err(format!(
                    "the permission guards observed conflicting destination states for {} ({first:?} then {other:?}); retracing",
                    output.path.display()
                ));
            }
        }
        match first {
            PathState::Regular {
                dev,
                ino,
                mode,
                uid,
                gid,
                nlink,
            } => authorized.push(tracejit_cache::AuthorizedDestination::observed(
                output.path.clone(),
                dev,
                ino,
                mode,
                uid,
                gid,
                nlink,
            )),
            PathState::Absent => authorized.push(tracejit_cache::AuthorizedDestination::absent(
                output.path.clone(),
            )),
            other => {
                return Err(format!(
                    "the permission guards observed an unsupported destination state for {} ({other:?}); retracing",
                    output.path.display()
                ))
            }
        }
    }
    Ok(authorized)
}

/// Exact agreement between two observations of one destination, link count included.
fn same_observation(
    left: &tracejit_effects::PathState,
    right: &tracejit_effects::PathState,
) -> bool {
    use tracejit_effects::PathState;
    match (left, right) {
        (PathState::Absent, PathState::Absent) => true,
        (
            PathState::Regular {
                dev: ld,
                ino: li,
                mode: lm,
                uid: lu,
                gid: lg,
                nlink: ln,
            },
            PathState::Regular {
                dev: rd,
                ino: ri,
                mode: rm,
                uid: ru,
                gid: rg,
                nlink: rn,
            },
        ) => (ld, li, lm, lu, lg, ln) == (rd, ri, rm, ru, rg, rn),
        (
            PathState::Directory {
                dev: ld,
                ino: li,
                mode: lm,
                uid: lu,
                gid: lg,
            },
            PathState::Directory {
                dev: rd,
                ino: ri,
                mode: rm,
                uid: ru,
                gid: rg,
            },
        ) => (ld, li, lm, lu, lg) == (rd, ri, rm, ru, rg),
        _ => false,
    }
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
    // A signal termination is part of the observable result and a replay cannot reproduce it: it
    // would have to kill itself, and the recorder would have to know that it should. The record is
    // kept (so the refusal is visible and the cost is known) but it is never eligible for reuse.
    if let Some(
        termination @ tracejit_effects::Termination::Signaled {
            signal,
            core_dumped,
        },
    ) = outcome.trace.execution.termination
    {
        classification.class = DeterminismClass::Unknown;
        classification.reasons.push(format!(
            "termination: the root process died by signal {signal}{}, which a replay cannot reproduce; reuse refused",
            if core_dumped { " (core dumped)" } else { "" }
        ));
        let _ = termination;
    }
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
    // P0-F1: capture the filesystem/mount identity of every output filesystem. An unsupported
    // or unreadable filesystem refuses reuse rather than being approximated.
    let output_map = output_paths(&outcome.trace.effects);
    let mut next_sequence = outcome
        .trace
        .effects
        .last()
        .map_or(0, |record| record.sequence + 1);
    for path in output_map.keys() {
        // One obligation per output path, so the recorded context set and the output set are the
        // same set. `filesystem_identity` probes the path itself when it exists and its parent only
        // for a confirmed absence, so a bind mount or an id-mapped mount over the output is
        // observed rather than hidden behind the parent.
        match tracejit_guards::filesystem_identity(path) {
            Ok(identity)
                if tracejit_guards::supported_filesystem(&identity)
                    && identity.idmap == tracejit_effects::MountIdMapping::Absent =>
            {
                let process = tracejit_effects::ProcessIdentity {
                    pid: std::process::id(),
                    start_time: 0,
                };
                outcome.trace.effects.push(tracejit_effects::EffectRecord {
                    sequence: next_sequence,
                    pid: std::process::id(),
                    effect: Effect::Read(tracejit_effects::ReadEffect::Permission(
                        tracejit_effects::PermissionObservation::new(
                            next_sequence,
                            process,
                            None,
                            path.clone(),
                            tracejit_effects::PermissionExpectation::FilesystemContext { identity },
                        ),
                    )),
                });
                next_sequence += 1;
            }
            Ok(identity) if identity.idmap != tracejit_effects::MountIdMapping::Absent => {
                classification.class = DeterminismClass::Unknown;
                classification.reasons.push(format!(
                    "output mount is not a verified un-mapped mount ({:?})",
                    identity.idmap
                ));
            }
            Ok(identity) => {
                classification.class = DeterminismClass::Unknown;
                classification.reasons.push(format!(
                    "output filesystem type {:#x} is outside the supported allowlist",
                    identity.f_type
                ));
            }
            Err(detail) => {
                classification.class = DeterminismClass::Unknown;
                classification.reasons.push(format!(
                    "output filesystem identity is unresolved for {}: {detail}",
                    path.display()
                ));
            }
        }
    }
    let finals = tracejit_effects::final_observations(&outcome.trace.effects);
    let mut outputs = Vec::new();
    for (path, (kind, allows_create)) in &output_map {
        if has_symlink_ancestor(path) || (path.exists() && !is_restorable_regular_file(path)) {
            classification.class = DeterminismClass::Unknown;
            classification.reasons.push(format!(
                "non-file output cannot be restored: {}",
                path.display()
            ));
            continue;
        }
        let permission = match finals.get(path) {
            Some(observation) => {
                observation
                    .id
                    .lifetime
                    .map(|lifetime| tracejit_effects::PermissionArtifact {
                        final_lifetime: lifetime,
                        origin: observation.id.clone(),
                    })
            }
            None => None,
        };
        if permission.is_none() {
            classification.class = DeterminismClass::Unknown;
            classification.reasons.push(format!(
                "output has no permission obligation: {}",
                path.display()
            ));
        }
        // A capture refusal (an output that cannot be read back, such as a mode with no
        // owner-read bit) is not a failure of the command: the record becomes ineligible, so it
        // can never be served, and the next invocation simply runs again.
        match tracejit_cache::output_from_path_with_permission(
            cache,
            path,
            matches!(kind, FileWriteKind::Delete),
            *allows_create,
            permission,
        ) {
            Ok(artifact) => outputs.push(artifact),
            Err(CacheError::OutputPrecondition { reason, .. }) => {
                classification.class = DeterminismClass::Unknown;
                classification.reasons.push(reason);
            }
            Err(error) => return Err(error.into()),
        }
    }
    // A created output's final metadata is connected to what its creation actually produced by the
    // observations the trace recorded, not by rewriting the creation's own state. The
    // descriptor-observed creation state stays as captured; a later state is admitted only through
    // a recorded transition, and anything else is refused rather than given the artifact's mode.
    if let Some(reason) = establish_creation_transitions(&mut outcome.trace.effects, &outputs) {
        classification.class = DeterminismClass::Unknown;
        classification.reasons.push(reason);
    }
    // A created output whose metadata a repeat truncation cannot establish is not equivalent to
    // the recorded execution: an unprivileged `O_TRUNC` clears set-user-ID/set-group-ID bits, so
    // the second run would leave a different mode than the artifact publishes. Refuse the record
    // at capture instead of admitting one the guard must reject at every reuse.
    for observation in tracejit_effects::observations(&outcome.trace.effects) {
        let tracejit_effects::PermissionExpectation::Creation {
            produced,
            transition,
            ..
        } = &observation.expectation
        else {
            continue;
        };
        let effective = transition
            .as_ref()
            .map_or(produced, |transition| &transition.final_state);
        if let tracejit_effects::PathState::Regular { mode, .. }
        | tracejit_effects::PathState::Directory { mode, .. } = effective
        {
            if mode & 0o6000 != 0 {
                classification.class = DeterminismClass::Unknown;
                classification.reasons.push(format!(
                    "created output {} carries set-user-ID/set-group-ID bits, which a repeat truncation cannot establish",
                    observation.path.display()
                ));
            }
        }
    }
    let manifest = build_permission_manifest(&outcome.trace.effects);
    let output_paths: BTreeSet<PathBuf> = output_map.keys().cloned().collect();
    if let Some(reason) = permission_completeness(&outcome.trace.effects, &manifest, &output_paths)
    {
        classification.class = DeterminismClass::Unknown;
        classification.reasons.push(reason);
    }
    let mut guards = compile_guards(prepared.executable.clone(), &identity);
    guards.extend(tracejit_guards::compile_permission_guards(&manifest));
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
        guards,
        permission_obligations: manifest,
        outputs,
        stdout: stdout_hash,
        stderr: stderr_hash,
        exit_code: outcome.trace.execution.exit_code,
        termination: outcome.trace.execution.termination,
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
    // The result is assembled before the record is written, for the same reason `run_direct`
    // builds its report first: a record that cannot be stored must not replace the result of a run
    // that already happened (review finding B22). The traced path wrote the record with `?` until
    // revision 4.
    let mut report = report_from_record(
        &record,
        RunKind::Executed,
        record.baseline_runtime_ns,
        guard_report,
        outcome.stdout,
        outcome.stderr,
    );
    if let Err(error) = cache.put_execution(&record) {
        report
            .reasons
            .push(format!("the execution record was not persisted: {error}"));
    }
    Ok(report)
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
    "TRACEJIT_TEST_RECORD_FAIL",
    "TRACEJIT_TEST_PENDING_FAIL",
    "TRACEJIT_TEST_RESTORE_PAUSE_MARKER",
    "TRACEJIT_TEST_RESTORE_PAUSE_AT",
    "TRACEJIT_TEST_PRE_RESTORE_MUTATE_PATH",
    "TRACEJIT_TEST_PRE_RESTORE_RESTORE_HEX",
    "TRACEJIT_TEST_PRE_LOAD_MUTATE_PATH",
    "TRACEJIT_TEST_PRE_LOAD_RESTORE_HEX",
    "TRACEJIT_TEST_CAS_PATH",
    "TRACEJIT_TEST_CAS_ACTION",
    // Mutates a destination after the permission guards accepted the execution. Unfiltered, it
    // would change the recorded environment and the hit would never be looked up.
    "TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH",
    // A bookkeeping fault: the admission table refuses every write. It proves that a cache write
    // failure cannot replace a completed execution's result.
    "TRACEJIT_TEST_ADMISSION_FAIL",
    // A diagnostic that names the key a run looked up. It must not change the key it prints,
    // which is exactly what an unfiltered name in the environment would do.
    "TRACEJIT_DEBUG_LOOKUP",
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
}

impl PreparedExecution {
    fn new(
        command: &[OsString],
        contract: Option<tracejit_trace::Contract>,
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
        stdout,
        stderr,
        exit_code: record.exit_code,
        termination: record.termination,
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

    fn refusal_artifact(path: &str, deleted: bool) -> tracejit_cache::OutputArtifact {
        tracejit_cache::OutputArtifact {
            path: PathBuf::from(path),
            kind: if deleted {
                OutputKind::Deleted
            } else {
                OutputKind::File
            },
            content: if deleted {
                None
            } else {
                Some(Hash::from(blake3::hash(b"bytes")))
            },
            unix_mode: Some(0o644),
            unix_file_type: Some(0o100000),
            permission: None,
            unix_uid: None,
            unix_gid: None,
            unix_accessed_ns: None,
            unix_modified_ns: None,
            artifact_version: tracejit_cache::OUTPUT_ARTIFACT_VERSION,
            allows_create: true,
        }
    }

    fn precondition_at(path: &str) -> CacheError {
        CacheError::OutputPrecondition {
            path: PathBuf::from(path),
            reason: "the destination was replaced or removed before its backup link was created"
                .into(),
        }
    }

    /// A refused replacement reaches the retrace fallback: re-executing rewrites the output.
    #[test]
    fn a_refused_replacement_reaches_the_retrace_fallback() {
        let outputs = vec![refusal_artifact("/work/out.txt", false)];
        let error = precondition_at("/work/out.txt");
        assert!(
            !refused_restore_must_abort(&outputs, &error),
            "a refused replacement must be retraced, not aborted"
        );
    }

    /// A refused deletion stays fatal: re-running would delete the substituted path.
    #[test]
    fn a_refused_deletion_stays_fatal() {
        let outputs = vec![refusal_artifact("/work/gone.txt", true)];
        let error = precondition_at("/work/gone.txt");
        assert!(
            refused_restore_must_abort(&outputs, &error),
            "a refused deletion must abort the command"
        );
    }

    /// The decision follows the refused path: a deletion recorded elsewhere cannot make a
    /// replacement fatal.
    #[test]
    fn a_deletion_at_another_path_does_not_make_a_replacement_fatal() {
        let outputs = vec![
            refusal_artifact("/work/kept.txt", true),
            refusal_artifact("/work/out.txt", false),
        ];
        let error = precondition_at("/work/out.txt");
        assert!(!refused_restore_must_abort(&outputs, &error));
    }

    /// Only a precondition is a refusal; an operational error is never retraced here.
    #[test]
    fn an_operational_error_is_never_a_refusal() {
        let outputs = vec![refusal_artifact("/work/out.txt", false)];
        let error = CacheError::Io {
            path: PathBuf::from("/work/.tracejit-restore-backup.1.0.d/0"),
            source: std::io::Error::new(std::io::ErrorKind::PermissionDenied, "injected"),
        };
        assert!(!refused_restore_must_abort(&outputs, &error));
    }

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
                    semantic: tracejit_effects::FileWriteSemantic::ExistingWrite,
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
                    semantic: tracejit_effects::FileWriteSemantic::ExistingWrite,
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
// ---------------------------------------------------------------------------
// P0-F1 completeness: occurrence manifests, set A/B/C reconciliation and admission
// ---------------------------------------------------------------------------

fn build_permission_manifest(
    effects: &[tracejit_effects::EffectRecord],
) -> tracejit_effects::ObligationManifest {
    let entries = tracejit_effects::observations(effects)
        .into_iter()
        .map(|observation| tracejit_effects::ManifestEntry {
            id: observation.id.clone(),
            expectation: observation.expectation.clone(),
        })
        .collect();
    tracejit_effects::ObligationManifest::new(entries)
}

/// Establish each created output's later final state from the trace's own observations.
///
/// Revision 4 replaced a creation's descriptor-observed state (`produced`) with the artifact's final
/// metadata, so the record lost the independent creation observation and the artifact could no
/// longer be compared with what the syscall actually produced. The two states are kept apart now:
/// `produced` is never written, and the artifact's state is recorded as a `transition` only when the
/// effect stream contains a chain of succeeded metadata observations that starts at `produced` and
/// reaches it. A creation whose output carries metadata no recorded transition reaches is a
/// conservative refusal, not an assumption.
fn establish_creation_transitions(
    effects: &mut [tracejit_effects::EffectRecord],
    outputs: &[tracejit_cache::OutputArtifact],
) -> Option<String> {
    use tracejit_effects::{Effect, PathState, PermissionExpectation, ReadEffect};

    // The whole-history reconstruction is the same one admission uses. Building it from the
    // observations alone, and refusing rather than skipping a failed, uninspected, renamed or
    // recreated occurrence, keeps construction and admission on one set of semantics (round-6
    // review, R6-B2).
    let recorded = tracejit_effects::ObligationManifest::new(
        tracejit_effects::observations(effects)
            .into_iter()
            .map(|observation| tracejit_effects::ManifestEntry {
                id: observation.id.clone(),
                expectation: observation.expectation.clone(),
            })
            .collect(),
    );

    for record in effects.iter_mut() {
        let Effect::Read(ReadEffect::Permission(observation)) = &mut record.effect else {
            continue;
        };
        let PermissionExpectation::Creation {
            produced,
            transition,
            ..
        } = &mut observation.expectation
        else {
            continue;
        };
        let path = observation.id.path.clone();
        let lifetime = observation.id.lifetime;
        let Some(output) = outputs
            .iter()
            .find(|output| output.path == path && output.kind == OutputKind::File)
        else {
            continue;
        };
        let Some(permission) = &output.permission else {
            continue;
        };
        if lifetime != Some(permission.final_lifetime) {
            continue;
        }
        let (Some(mode), Some(uid), Some(gid)) =
            (output.unix_mode, output.unix_uid, output.unix_gid)
        else {
            return Some(format!(
                "output artifact has no final permission state: {}; retracing",
                path.display()
            ));
        };
        let final_state = PathState::Regular {
            dev: 0,
            ino: 0,
            mode,
            uid,
            gid,
            nlink: 1,
        };
        // The whole relevant history is walked, in execution order, from the state the creation's
        // own descriptor showed. A step that does not start from the preceding state is an
        // unexplained discontinuity: the record would be describing a mutation whose input it never
        // observed. Walking stops only at the end of the history; selecting the steps that happen
        // to match, or stopping at the first state that equals the artifact, would let a record
        // choose which mutations count. The terminal state is the artifact's, never the artifact's
        // state written back into the history.
        let steps = match relevant_metadata_history(
            &recorded.entries,
            &path,
            permission.final_lifetime,
            observation.id.effect_sequence,
        ) {
            Ok(steps) => steps,
            Err(reason) => return Some(format!("{reason}; retracing")),
        };
        if let Err(reason) = walk_metadata_history(&steps, &path, produced, &final_state) {
            return Some(format!(
                "the created output {} carries metadata that its descriptor-observed creation state and the recorded transitions do not establish ({reason}); retracing",
                path.display()
            ));
        }
        let chain: Vec<u64> = steps.iter().map(|step| step.sequence).collect();
        let terminal = steps.last().map_or(*produced, |step| step.observed);
        *transition = if chain.is_empty() {
            None
        } else {
            Some(tracejit_effects::CreationTransition {
                sequence: chain,
                final_state: terminal,
            })
        };
    }
    None
}

fn occurrence_summary(occurrences: &BTreeMap<u64, (u32, PathBuf)>) -> (usize, String) {
    let detail = occurrences
        .iter()
        .take(4)
        .map(|(sequence, (pid, path))| format!("{sequence}/{pid}:{}", path.display()))
        .collect::<Vec<_>>()
        .join(", ");
    (occurrences.len(), detail)
}

/// The artifact's final permission state, as the correspondence check compares it.
fn artifact_final_state(
    output: &tracejit_cache::OutputArtifact,
) -> Option<tracejit_effects::PathState> {
    let (mode, uid, gid) = (output.unix_mode?, output.unix_uid?, output.unix_gid?);
    Some(tracejit_effects::PathState::Regular {
        dev: 0,
        ino: 0,
        mode,
        uid,
        gid,
        nlink: 1,
    })
}

/// Reconciles set **A** (ordinary effects), **B** (permission observations) and **C** (compiled
/// guards). The three are derived independently, so dropping an observation and its guard together
/// still leaves A longer.
fn permission_completeness(
    effects: &[tracejit_effects::EffectRecord],
    manifest: &tracejit_effects::ObligationManifest,
    output_paths: &BTreeSet<PathBuf>,
) -> Option<String> {
    let required = tracejit_effects::derive_required(effects);
    let observed = tracejit_effects::derive_observed(effects);
    let enforced = tracejit_effects::derive_enforced(manifest);
    if required.occurrences != observed.occurrences {
        let (required_count, required_detail) = occurrence_summary(&required.occurrences);
        let (observed_count, observed_detail) = occurrence_summary(&observed.occurrences);
        return Some(format!(
            "permission completeness: {required_count} ordinary write occurrences ({required_detail}) but {observed_count} permission observations ({observed_detail})"
        ));
    }
    if observed.occurrences != enforced.occurrences {
        let (observed_count, _) = occurrence_summary(&observed.occurrences);
        let (enforced_count, _) = occurrence_summary(&enforced.occurrences);
        return Some(format!(
            "permission completeness: {observed_count} observed obligations but {enforced_count} compiled guard obligations"
        ));
    }
    if required.umask_changes != observed.umask_changes {
        return Some(format!(
            "permission completeness: {} umask calls in the syscall journal but {} umask obligations (anchors {:?} vs {:?})",
            required.umask_changes.len(), observed.umask_changes.len(),
            required.umask_changes, observed.umask_changes
        ));
    }
    if observed.umask_changes != enforced.umask_changes {
        return Some(format!(
            "permission completeness: {} observed umask calls but {} enforced (anchors {:?} vs {:?})",
            observed.umask_changes.len(), enforced.umask_changes.len(),
            observed.umask_changes, enforced.umask_changes
        ));
    }
    // Initial-umask obligations are reconciled in both directions: every process that performs a
    // permission decision owes one (A ⊆ B), and the record may not carry one the observations do
    // not name (B == C). A per-process set derived only from the occurrence map let a record drop
    // an initial-umask observation together with its entry and guard.
    if let Some(pid) = required
        .initial_umask_processes
        .iter()
        .find(|pid| !observed.initial_umask_processes.contains(pid))
    {
        return Some(format!(
            "permission completeness: process {pid} has no initial-umask obligation"
        ));
    }
    if observed.initial_umask_processes != enforced.initial_umask_processes {
        return Some(format!(
            "permission completeness: {} observed initial-umask processes but {} enforced",
            observed.initial_umask_processes.len(),
            enforced.initial_umask_processes.len()
        ));
    }
    // The credential-domain obligation belongs to the trace root, exactly once, in all three
    // derivations. A boolean let a record drop it entirely or attach it to a child.
    if required.credential_domain.is_none()
        || required.credential_domain != observed.credential_domain
        || observed.credential_domain != enforced.credential_domain
    {
        return Some(format!(
            "permission completeness: credential-domain obligation is {:?} in the effect stream, {:?} in the observations and {:?} in the manifest",
            required.credential_domain, observed.credential_domain, enforced.credential_domain
        ));
    }
    // Operation identities are reconciled per anchor, exactly. The ordinary effect carries the
    // semantic the syscall established, so an anchor that is still admissible as more than one
    // class is a record whose operation identity cannot be re-derived, and an observation that
    // names a different class from the ordinary effect is a contradiction. Both are refused; an
    // admitted anchor has one class in A, B and C.
    for (anchor, admissible) in &required.operations {
        let Some(class) = admissible.single() else {
            return Some(format!(
                "permission completeness: the ordinary effect at sequence {anchor} does not identify one operation class"
            ));
        };
        let Some(observed_classes) = observed.operations.get(anchor) else {
            return Some(format!(
                "permission completeness: operation at sequence {anchor} has no permission observation"
            ));
        };
        if *observed_classes != tracejit_effects::OperationClasses::one(class) {
            return Some(format!(
                "permission completeness: operation at sequence {anchor} is recorded as {observed_classes:?} but the ordinary effect establishes {class:?}"
            ));
        }
    }
    if required.operations != observed.operations || observed.operations != enforced.operations {
        return Some(
            "permission completeness: the manifest does not carry exactly the recorded operation identities"
                .into(),
        );
    }
    // Logical inode lifetimes are reconciled per anchor, and every file occurrence must carry one.
    for observation in tracejit_effects::observations(effects) {
        if observation.id.operation.is_file_occurrence() && observation.id.lifetime.is_none() {
            return Some(format!(
                "permission completeness: obligation at sequence {} carries no logical inode lifetime",
                observation.id.effect_sequence
            ));
        }
    }
    for (anchor, observed_classes) in &observed.lifetime_classes {
        let Some(admissible) = required.lifetime_classes.get(anchor) else {
            return Some(format!(
                "permission completeness: lifetime at sequence {anchor} has no ordinary effect"
            ));
        };
        if observed_classes.contains(tracejit_effects::LifetimeClass::Created)
            && !admissible.contains(tracejit_effects::LifetimeClass::Created)
        {
            return Some(format!(
                "permission completeness: sequence {anchor} carries a created lifetime but the ordinary effect cannot create"
            ));
        }
        if observed_classes.contains(tracejit_effects::LifetimeClass::External)
            && !admissible.contains(tracejit_effects::LifetimeClass::External)
        {
            return Some(format!(
                "permission completeness: sequence {anchor} carries an external lifetime but the ordinary effect can only create"
            ));
        }
    }
    if observed.lifetime_classes != enforced.lifetime_classes {
        return Some(
            "permission completeness: the manifest does not carry exactly the recorded lifetimes"
                .into(),
        );
    }
    if let Err(reason) = tracejit_effects::lifetime_consistency(effects) {
        return Some(format!("permission completeness: {reason}"));
    }
    for observation in tracejit_effects::observations(effects) {
        if let tracejit_effects::PermissionExpectation::Metadata {
            outcome, observed, ..
        } = &observation.expectation
        {
            if !outcome.succeeded() {
                return Some(format!(
                    "permission completeness: metadata obligation at sequence {} has no captured success ({outcome:?})",
                    observation.id.effect_sequence
                ));
            }
            if !matches!(
                observed,
                tracejit_effects::PathState::Regular { .. }
                    | tracejit_effects::PathState::Directory { .. }
            ) {
                return Some(format!(
                    "permission completeness: metadata obligation at sequence {} has no observed post-operation state ({observed:?})",
                    observation.id.effect_sequence
                ));
            }
        }
    }
    // Anchors alone are not enough: the entry for each anchor must carry exactly the expectation
    // the observation recorded, and neither side may contain a duplicate.
    let mut observed_payload = BTreeMap::new();
    for observation in tracejit_effects::observations(effects) {
        if observed_payload
            .insert(observation.id.clone(), observation.expectation.clone())
            .is_some()
        {
            return Some("permission completeness: duplicate permission observation anchor".into());
        }
    }
    let mut manifest_payload = BTreeMap::new();
    for entry in &manifest.entries {
        if manifest_payload
            .insert(entry.id.clone(), entry.expectation.clone())
            .is_some()
        {
            return Some("permission completeness: duplicate manifest anchor".into());
        }
    }
    if observed_payload != manifest_payload {
        return Some(
            "permission completeness: the manifest does not carry the recorded observations exactly"
                .into(),
        );
    }
    if &observed.filesystem_paths != output_paths {
        return Some(format!(
            "permission completeness: output paths {output_paths:?} but recorded filesystem obligations {:?}",
            observed.filesystem_paths
        ));
    }
    if &enforced.filesystem_paths != output_paths {
        return Some(format!(
            "permission completeness: output paths {output_paths:?} but enforced filesystem obligations {:?}",
            enforced.filesystem_paths
        ));
    }
    None
}

/// Admission-time gate. It rebuilds A, B and C from the candidate's own effects, timelines,
/// guards and outputs and compares them; the stored ids are compared, never trusted.
fn admit_permission_manifest(candidate: &tracejit_cache::StoredExecution) -> Result<(), String> {
    let manifest = &candidate.permission_obligations;
    if !manifest.is_current() {
        return Err(format!(
            "permission obligation schema {} is not current (2); retracing",
            manifest.schema
        ));
    }
    if !tracejit_guards::unique_ids(manifest) {
        return Err("permission obligation manifest contains duplicate ids; retracing".into());
    }
    let output_paths: BTreeSet<PathBuf> = candidate
        .outputs
        .iter()
        .map(|output| output.path.clone())
        .collect();
    if let Some(reason) = permission_completeness(&candidate.effects, manifest, &output_paths) {
        return Err(reason);
    }
    // Set C, exactly: the stored permission guards must be the guards this manifest compiles to,
    // in order, including the process-level `ProcessUmask`, `CredentialDomain` and
    // `FilesystemContext` guards. Checking only the file-occurrence guards let a record omit a
    // process guard and still be admitted.
    permission_guard_correspondence(manifest, &candidate.guards)?;
    // Every creation transition a compiled permission guard consumes is re-established here, from
    // the manifest's own occurrences, before any artifact anchoring is consulted. Artifact
    // correspondence alone let a transition be checked only while an artifact happened to name its
    // creation occurrence, so a record that anchored the artifact to a later metadata occurrence
    // never reached the verifier (round-6 review, R6-B1).
    guard_creation_transitions_are_established(manifest)?;
    artifact_correspondence(manifest, &candidate.outputs)
}

/// Re-establish every creation transition that a compiled permission guard consumes.
///
/// The guard admits `transition.final_state` as a destination class, so the transition is part of
/// the enforcement payload, not only of the artifact metadata claim. The verifier therefore walks
/// the compiled permission guards, not the artifact list: a transition is checked whether or not an
/// output anchors it, and a payload that does not match the manifest's own history is refused.
fn guard_creation_transitions_are_established(
    manifest: &tracejit_effects::ObligationManifest,
) -> Result<(), String> {
    use tracejit_effects::PermissionExpectation;
    for guard in tracejit_guards::compile_permission_guards(manifest) {
        let tracejit_guards::Guard::Permission { id, expected } = &guard else {
            continue;
        };
        let PermissionExpectation::Creation {
            transition: Some(transition),
            ..
        } = expected
        else {
            continue;
        };
        let Some(origin) = manifest.entries.iter().find(|entry| &entry.id == id) else {
            return Err(format!(
                "a creation guard names an occurrence the manifest does not carry: {id:?}; retracing"
            ));
        };
        if let Err(reason) = creation_transition_is_established(origin, transition, manifest) {
            return Err(format!("{reason}; retracing"));
        }
    }
    Ok(())
}

/// Set C: the permission guards a record stores must be exactly the guards its manifest compiles
/// to, in order. A record that drops a guard, adds one, reorders them or changes one payload is
/// refused.
fn permission_guard_correspondence(
    manifest: &tracejit_effects::ObligationManifest,
    guards: &[tracejit_guards::Guard],
) -> Result<(), String> {
    let expected = tracejit_guards::compile_permission_guards(manifest);
    let stored: Vec<&tracejit_guards::Guard> = guards
        .iter()
        .filter(|guard| {
            matches!(
                guard,
                tracejit_guards::Guard::Permission { .. }
                    | tracejit_guards::Guard::ProcessUmask { .. }
                    | tracejit_guards::Guard::CredentialDomain { .. }
                    | tracejit_guards::Guard::FilesystemContext { .. }
            )
        })
        .collect();
    if stored.len() != expected.len()
        || stored
            .iter()
            .zip(&expected)
            .any(|(stored, expected)| *stored != expected)
    {
        return Err(format!(
            "permission completeness: {} compiled permission guards expected but {} recorded; retracing",
            expected.len(),
            stored.len()
        ));
    }
    Ok(())
}

/// One metadata occurrence in the reconstructed history of an anchored inode lifetime.
struct MetadataHistoryStep {
    sequence: u64,
    target: tracejit_effects::PathState,
    observed: tracejit_effects::PathState,
}

/// Reconstruct the complete, ordered metadata history of one anchored inode lifetime.
///
/// The history is derived from the obligation records alone, never from the transition payload that
/// is being checked, so a record cannot choose which occurrences count. Every metadata occurrence of
/// this lifetime at this pathname is part of the history. An occurrence after the creation that
/// claims another lifetime, or a creation or rename of this pathname inside the lifetime, is a
/// pathname or lifetime transition the model does not support, and it is refused rather than
/// skipped. A failed metadata operation establishes no state and is refused as well.
fn relevant_metadata_history(
    entries: &[tracejit_effects::ManifestEntry],
    path: &Path,
    lifetime: tracejit_effects::LifetimeId,
    creation_sequence: u64,
) -> Result<Vec<MetadataHistoryStep>, String> {
    use tracejit_effects::{ObligationKind, PermissionExpectation};
    let mut steps: Vec<MetadataHistoryStep> = Vec::new();
    let mut occurrences: BTreeSet<u64> = BTreeSet::new();
    for entry in entries {
        // Only occurrences after the creation can extend its history, and only file occurrences can
        // do so at all: a filesystem-context record names an output pathname without touching its
        // inode.
        if entry.id.effect_sequence <= creation_sequence || !entry.id.operation.is_file_occurrence()
        {
            continue;
        }
        let same_lifetime = entry.id.lifetime == Some(lifetime);
        let same_path = entry.id.path == path;
        // An occurrence of an unrelated inode at another pathname is not part of this history.
        if !same_lifetime && !same_path {
            continue;
        }
        // One occurrence may appear once. The manifest identity check rejects an exact duplicate
        // id; this rejects a second record that claims the same execution step under another id.
        if !occurrences.insert(entry.id.effect_sequence) {
            return Err(format!(
                "occurrence {} is recorded more than once in the manifest; an occurrence that is recorded twice is not a history",
                entry.id.effect_sequence
            ));
        }
        match entry.id.operation {
            ObligationKind::Metadata => {
                if !same_lifetime {
                    return Err(format!(
                        "metadata occurrence {} at {} names the recorded inode lifetime of {} through another lifetime; a lifetime transition is not supported",
                        entry.id.effect_sequence,
                        path.display(),
                        entry.id.path.display()
                    ));
                }
                if !same_path {
                    return Err(format!(
                        "metadata occurrence {} at {} belongs to the recorded inode lifetime of {}; a pathname transition is not supported",
                        entry.id.effect_sequence,
                        entry.id.path.display(),
                        path.display()
                    ));
                }
                let PermissionExpectation::Metadata {
                    outcome,
                    target,
                    observed,
                    ..
                } = &entry.expectation
                else {
                    return Err(format!(
                        "occurrence {} at {} is recorded as a metadata operation but carries another expectation",
                        entry.id.effect_sequence,
                        path.display()
                    ));
                };
                if !outcome.succeeded() {
                    return Err(format!(
                        "metadata occurrence {} at {} has no captured success ({outcome:?})",
                        entry.id.effect_sequence,
                        path.display()
                    ));
                }
                if *target == tracejit_effects::PathState::Other
                    || *observed == tracejit_effects::PathState::Other
                {
                    return Err(format!(
                        "metadata occurrence {} at {} has no inspected state",
                        entry.id.effect_sequence,
                        path.display()
                    ));
                }
                steps.push(MetadataHistoryStep {
                    sequence: entry.id.effect_sequence,
                    target: *target,
                    observed: *observed,
                });
            }
            ObligationKind::Create
            | ObligationKind::RenameSource
            | ObligationKind::RenameDestination
            | ObligationKind::Delete => {
                // A creation replaces the entry, a rename moves or replaces it, and a deletion
                // removes it. Each one ends or moves the anchored lifetime, so no history that
                // continues after it describes one inode. The restricted model refuses them all
                // instead of reconstructing the lifetime across pathname transitions.
                return Err(if same_lifetime && same_path {
                    format!(
                        "occurrence {} at {} {} the recorded inode lifetime; a change inside the lifetime is not supported",
                        entry.id.effect_sequence,
                        path.display(),
                        match entry.id.operation {
                            ObligationKind::Delete => "removes",
                            _ => "replaces",
                        }
                    )
                } else if same_lifetime {
                    format!(
                        "occurrence {} moves the recorded inode lifetime of {} to {}; a pathname transition is not supported",
                        entry.id.effect_sequence,
                        path.display(),
                        entry.id.path.display()
                    )
                } else {
                    format!(
                        "occurrence {} gives the pathname {} another inode lifetime; a lifetime transition is not supported",
                        entry.id.effect_sequence,
                        path.display()
                    )
                });
            }
            _ => {}
        }
    }
    steps.sort_by_key(|step| step.sequence);
    for pair in steps.windows(2) {
        if pair[0].sequence == pair[1].sequence {
            return Err(format!(
                "metadata occurrence {} at {} is recorded twice",
                pair[1].sequence,
                path.display()
            ));
        }
    }
    Ok(steps)
}

/// Walk a reconstructed history from the creation state to its terminal state.
///
/// A step whose input state is not the preceding output state is an unexplained discontinuity: the
/// record claims a mutation whose input was never observed, so the chain does not connect. The
/// terminal state has to be the state the artifact publishes; a history that ends anywhere else is a
/// rejection, not a reason to stop earlier.
fn walk_metadata_history(
    steps: &[MetadataHistoryStep],
    path: &Path,
    produced: &tracejit_effects::PathState,
    final_state: &tracejit_effects::PathState,
) -> Result<(), String> {
    let mut current = *produced;
    for step in steps {
        if !step.target.same_permissions(&current) {
            return Err(format!(
                "metadata occurrence {} at {} starts from a state the recorded history does not explain",
                step.sequence,
                path.display()
            ));
        }
        current = step.observed;
    }
    if !current.same_permissions(final_state) {
        return Err(format!(
            "the recorded metadata history for {} ends at a state the artifact does not publish",
            path.display()
        ));
    }
    Ok(())
}

/// Exact artifact-to-obligation correspondence: every output's anchor must name an entry for the
/// same path whose expectation establishes the metadata the artifact restores.
/// Re-walk a recorded creation transition against the history the manifest carries.
///
/// The manifest and the observation set are reconciled separately, but both are derived from the
/// same effect records, so a transition payload that names a reversed, duplicated, incomplete or
/// unexplained occurrence set has to be rejected here, from the obligation chain itself, instead of
/// being trusted because the artifact happens to agree with it. The checked history is rebuilt from
/// the manifest's own occurrences; the payload is only compared with it.
fn creation_transition_is_established(
    origin: &tracejit_effects::ManifestEntry,
    transition: &tracejit_effects::CreationTransition,
    manifest: &tracejit_effects::ObligationManifest,
) -> Result<(), String> {
    use tracejit_effects::PermissionExpectation;
    let PermissionExpectation::Creation { produced, .. } = &origin.expectation else {
        return Err("a creation transition hangs off a non-creation obligation".into());
    };
    if transition.sequence.is_empty() {
        return Err("a creation transition names no metadata occurrence".into());
    }
    let Some(lifetime) = origin.id.lifetime else {
        return Err("a creation obligation carries no lifetime".into());
    };
    // Strict transition chronology: every named occurrence is after the creation and after the
    // occurrence before it in the chain. A reversed chain reverses the execution order the record
    // claims, and no state transition can be attributed to an occurrence that has not happened yet.
    let mut previous = origin.id.effect_sequence;
    for sequence in &transition.sequence {
        if *sequence <= previous {
            return Err(format!(
                "a creation transition names occurrence {sequence} after occurrence {previous}; metadata occurrences must follow the creation and each other strictly"
            ));
        }
        previous = *sequence;
    }
    // Occurrence uniqueness and completeness: the payload has to name exactly the lifetime's
    // history. A duplicate, an omitted later mutation or an occurrence of another lifetime is a
    // different history from the one the record carries and is refused.
    let steps = relevant_metadata_history(
        &manifest.entries,
        &origin.id.path,
        lifetime,
        origin.id.effect_sequence,
    )?;
    let expected: Vec<u64> = steps.iter().map(|step| step.sequence).collect();
    if transition.sequence != expected {
        return Err(format!(
            "a creation transition names occurrences {:?} but the lifetime's metadata history is {expected:?}; an omitted, duplicated or unrecognised occurrence is refused",
            transition.sequence
        ));
    }
    walk_metadata_history(&steps, &origin.id.path, produced, &transition.final_state)
}

fn artifact_correspondence(
    manifest: &tracejit_effects::ObligationManifest,
    outputs: &[tracejit_cache::OutputArtifact],
) -> Result<(), String> {
    use tracejit_effects::PermissionExpectation;
    for output in outputs {
        let Some(permission) = &output.permission else {
            return Err(format!(
                "output has no permission artifact anchor: {}; retracing",
                output.path.display()
            ));
        };
        if !tracejit_guards::anchor_present(manifest, &permission.origin) {
            return Err(format!(
                "output permission anchor names an absent occurrence: {}; retracing",
                output.path.display()
            ));
        }
        if !tracejit_guards::lifetime_anchored(&permission.final_lifetime, manifest) {
            return Err(format!(
                "output permission lifetime is not anchored to a recorded occurrence: {}; retracing",
                output.path.display()
            ));
        }
        let entry = manifest
            .entries
            .iter()
            .find(|entry| entry.id == permission.origin)
            .ok_or_else(|| "permission anchor disappeared; retracing".to_owned())?;
        if entry.id.path != output.path {
            return Err(format!(
                "output permission anchor names a different path: {}; retracing",
                output.path.display()
            ));
        }
        // Exact origin-lifetime correspondence: the artifact's final lifetime must be the
        // lifetime of the occurrence that anchors it, not merely some anchored lifetime.
        if entry.id.lifetime != Some(permission.final_lifetime) {
            return Err(format!(
                "output permission anchor lifetime {:?} does not match the artifact lifetime {:?}: {}; retracing",
                entry.id.lifetime,
                permission.final_lifetime,
                output.path.display()
            ));
        }
        // Exact artifact-to-obligation correspondence: the occurrence's expectation must establish
        // the metadata the artifact restores. A mismatch means the record's guard and its restore
        // describe different outcomes.
        let final_state = artifact_final_state(output);
        match (&entry.expectation, output.kind) {
            (PermissionExpectation::Delete { .. }, OutputKind::Deleted) => {}
            (PermissionExpectation::Rename { .. }, OutputKind::Deleted) => {}
            (
                PermissionExpectation::Creation {
                    produced,
                    transition,
                    ..
                },
                OutputKind::File,
            ) => {
                let Some(final_state) = final_state else {
                    return Err(format!(
                        "output artifact has no final permission state: {}; retracing",
                        output.path.display()
                    ));
                };
                match transition {
                    // The artifact publishes exactly the state the creation's own descriptor showed.
                    // That is admissible only while the lifetime records no later metadata
                    // mutation. A history the artifact ignores is an omitted transition, not an
                    // absent one, so the record is refused rather than accepted on the equality.
                    None if produced.same_permissions(&final_state) => {
                        let steps = relevant_metadata_history(
                            &manifest.entries,
                            &output.path,
                            permission.final_lifetime,
                            entry.id.effect_sequence,
                        )?;
                        if !steps.is_empty() {
                            return Err(format!(
                                "file artifact metadata ignores {} recorded metadata occurrence(s) of its lifetime: {}; retracing",
                                steps.len(),
                                output.path.display()
                            ));
                        }
                    }
                    None => {
                        return Err(format!(
                            "file artifact metadata disagrees with the creation observation: {}; retracing",
                            output.path.display()
                        ))
                    }
                    Some(transition) => {
                        if !transition.final_state.same_permissions(&final_state) {
                            return Err(format!(
                                "file artifact metadata disagrees with the recorded creation transition: {}; retracing",
                                output.path.display()
                            ));
                        }
                        if let Err(reason) =
                            creation_transition_is_established(entry, transition, manifest)
                        {
                            return Err(format!(
                                "{reason}: {}; retracing",
                                output.path.display()
                            ));
                        }
                    }
                }
            }
            (PermissionExpectation::ExistingWrite { prestate, .. }, OutputKind::File) => {
                let Some(final_state) = final_state else {
                    return Err(format!(
                        "output artifact has no final permission state: {}; retracing",
                        output.path.display()
                    ));
                };
                if !prestate.same_permissions(&final_state) {
                    return Err(format!(
                        "file artifact metadata disagrees with the write pre-state: {}; retracing",
                        output.path.display()
                    ));
                }
            }
            (PermissionExpectation::Rename { source, .. }, OutputKind::File) => {
                let Some(final_state) = final_state else {
                    return Err(format!(
                        "output artifact has no final permission state: {}; retracing",
                        output.path.display()
                    ));
                };
                if !source.same_permissions(&final_state) {
                    return Err(format!(
                        "file artifact metadata disagrees with the rename source: {}; retracing",
                        output.path.display()
                    ));
                }
            }
            (
                PermissionExpectation::Metadata {
                    requested,
                    outcome,
                    observed,
                    ..
                },
                OutputKind::File,
            ) => {
                // A captured success says the syscall returned zero; it does not say which
                // permission state the operation produced. The kernel can clear requested bits, so
                // the artifact is compared against the state read back after the operation.
                if !outcome.succeeded() {
                    return Err(format!(
                        "output metadata obligation has no captured success ({outcome:?}): {}; retracing",
                        output.path.display()
                    ));
                }
                let Some(final_state) = final_state else {
                    return Err(format!(
                        "output artifact has no final permission state: {}; retracing",
                        output.path.display()
                    ));
                };
                if !observed.same_permissions(&final_state) {
                    return Err(format!(
                        "file artifact metadata disagrees with the observed state after the request {requested:#o} ({observed:?}): {}; retracing",
                        output.path.display()
                    ));
                }
                // Terminal correspondence, independent of the anchor type. The artifact restores the
                // state the execution ended at, so an occurrence that a later recorded mutation
                // supersedes cannot establish it. Comparing the artifact with the named occurrence
                // alone let an intermediate anchor stand for the final state: the occurrence
                // matched the artifact, a later one changed it, and both the guard check and this
                // correspondence passed.
                let anchor_sequence = match &permission.final_lifetime {
                    tracejit_effects::LifetimeId::Created { sequence } => *sequence,
                    tracejit_effects::LifetimeId::External { first_sequence, .. } => {
                        *first_sequence
                    }
                };
                let steps = relevant_metadata_history(
                    &manifest.entries,
                    &output.path,
                    permission.final_lifetime,
                    anchor_sequence,
                )?;
                // The terminal state is the last metadata occurrence the lifetime records. The
                // anchor's own state is used only when the reconstructed list is empty: that is
                // an external lifetime whose first occurrence is the anchor and no later metadata
                // occurrence exists. A final metadata anchor is in the list, with the earlier
                // occurrences, so its own observed state is the terminal state through the list.
                let terminal = steps
                    .iter()
                    .max_by_key(|step| step.sequence)
                    .map_or(observed, |step| &step.observed);
                if !observed.same_permissions(terminal) {
                    return Err(format!(
                        "file artifact metadata is anchored to an intermediate metadata state that a later recorded occurrence supersedes: {}; retracing",
                        output.path.display()
                    ));
                }
            }
            (expectation, kind) => {
                return Err(format!(
                    "output artifact kind {kind:?} does not match its {} obligation: {}; retracing",
                    expectation.kind().name(),
                    output.path.display()
                ))
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod authorized_destination_tests {
    use super::*;
    use tracejit_cache::{OutputArtifact, OutputKind};
    use tracejit_effects::PathState;

    fn output(path: &str, kind: OutputKind) -> OutputArtifact {
        OutputArtifact {
            path: PathBuf::from(path),
            kind,
            content: None,
            unix_mode: None,
            unix_file_type: Some(0o100000),
            permission: None,
            unix_uid: None,
            unix_gid: None,
            unix_accessed_ns: None,
            unix_modified_ns: None,
            artifact_version: 3,
            allows_create: true,
        }
    }

    fn regular(mode: u32, nlink: u64) -> PathState {
        PathState::Regular {
            dev: 1,
            ino: 2,
            mode,
            uid: 3,
            gid: 4,
            nlink,
        }
    }

    /// PR87-R9-B1: one destination can be inspected by several guards under different predicates.
    /// A later observation must not replace an earlier one, so disagreement is a refusal.
    #[test]
    fn conflicting_observations_of_one_destination_are_refused() {
        let outputs = [output("out.bin", OutputKind::File)];
        let observed = [
            (PathBuf::from("out.bin"), regular(0o644, 1)),
            (PathBuf::from("out.bin"), regular(0o600, 1)),
        ];
        let reason = authorized_destinations(&outputs, &observed)
            .expect_err("two different observations of one destination must be refused");
        assert!(reason.contains("conflicting"), "{reason}");
    }

    #[test]
    fn repeated_identical_observations_authorize_the_destination() {
        let outputs = [output("out.bin", OutputKind::File)];
        let observed = [
            (PathBuf::from("out.bin"), regular(0o644, 1)),
            (PathBuf::from("out.bin"), regular(0o644, 1)),
        ];
        let authorized = authorized_destinations(&outputs, &observed)
            .expect("identical observations agree and authorize the destination");
        assert_eq!(authorized.len(), 1);
    }

    /// The observed link count is part of the state, not an extra the conversion may drop.
    #[test]
    fn observations_that_differ_only_in_link_count_are_refused() {
        let outputs = [output("out.bin", OutputKind::File)];
        let observed = [
            (PathBuf::from("out.bin"), regular(0o644, 1)),
            (PathBuf::from("out.bin"), regular(0o644, 2)),
        ];
        let reason = authorized_destinations(&outputs, &observed)
            .expect_err("a link-count difference is a disagreement");
        assert!(reason.contains("conflicting"), "{reason}");
    }

    /// A rename source that becomes a deleted output is authorized by the source observation the
    /// rename guard recorded, and an output with no observation at all is still refused.
    #[test]
    fn a_deleted_output_is_authorized_by_the_observation_for_its_path() {
        let outputs = [output("gone.bin", OutputKind::Deleted)];
        let observed = [(PathBuf::from("gone.bin"), regular(0o644, 1))];
        assert!(authorized_destinations(&outputs, &observed).is_ok());

        let reason = authorized_destinations(&outputs, &[])
            .expect_err("an output with no guard observation must be refused");
        assert!(reason.contains("observed no destination state"), "{reason}");
    }
}

#[cfg(test)]
mod permission_admission_tests {
    use super::*;
    use tracejit_cache::{CacheDecision, DecisionRecord, OutputArtifact, StoredExecution};
    use tracejit_effects::{
        AccessMode, Hash, ManifestEntry, ObligationId, ObligationKind, ObligationManifest,
        ParentContext, PathState, PermissionExpectation, ProcessIdentity,
    };

    fn parent() -> ParentContext {
        ParentContext {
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
        }
    }

    fn creation(path: &str, sequence: u64) -> ManifestEntry {
        ManifestEntry {
            id: ObligationId {
                effect_sequence: sequence,
                process: ProcessIdentity {
                    pid: 11,
                    start_time: 7,
                },
                lifetime: Some(tracejit_effects::LifetimeId::Created { sequence }),
                operation: ObligationKind::Create,
                path: PathBuf::from(path),
            },
            expectation: PermissionExpectation::Creation {
                umask: 0o022,
                requested_mode: 0o666,
                flags: libc::O_CREAT | libc::O_TRUNC | libc::O_WRONLY,
                parent: parent(),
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
                credential: Hash::from(blake3::hash(b"credential")),
            },
        }
    }

    fn stream_manifest() -> ObligationManifest {
        ObligationManifest::new(vec![
            ManifestEntry {
                id: ObligationId {
                    effect_sequence: 1,
                    process: ProcessIdentity {
                        pid: 11,
                        start_time: 7,
                    },
                    lifetime: None,
                    operation: ObligationKind::InitialUmask,
                    path: PathBuf::from("/proc/self/status"),
                },
                expectation: PermissionExpectation::InitialUmask {
                    inherited: 0o022,
                    parent: None,
                    fork_sequence: None,
                },
            },
            ManifestEntry {
                id: ObligationId {
                    effect_sequence: 2,
                    process: ProcessIdentity {
                        pid: 11,
                        start_time: 7,
                    },
                    lifetime: None,
                    operation: ObligationKind::UmaskChange,
                    path: PathBuf::from("/proc/self/status"),
                },
                expectation: PermissionExpectation::UmaskChange {
                    previous: 0o022,
                    set: 0o077,
                },
            },
            ManifestEntry {
                id: ObligationId {
                    effect_sequence: 3,
                    process: ProcessIdentity {
                        pid: 11,
                        start_time: 7,
                    },
                    lifetime: None,
                    operation: ObligationKind::CredentialDomain,
                    path: PathBuf::from("/proc/self/status"),
                },
                expectation: PermissionExpectation::CredentialDomain {
                    domain: tracejit_effects::CredentialDomain {
                        digest: Hash::from(blake3::hash(b"digest")),
                        extra: String::new(),
                        user_ns: 1,
                        uid_map: "0 0 1".into(),
                        gid_map: "0 0 1".into(),
                        lsm_label: "unconfined".into(),
                    },
                },
            },
        ])
    }

    #[test]
    fn the_compiled_permission_guards_must_match_the_manifest_exactly() {
        let manifest = stream_manifest();
        let guards = tracejit_guards::compile_permission_guards(&manifest);
        assert!(permission_guard_correspondence(&manifest, &guards).is_ok());
        for drop_index in 0..guards.len() {
            let mut reduced = guards.clone();
            reduced.remove(drop_index);
            assert!(
                permission_guard_correspondence(&manifest, &reduced).is_err(),
                "dropping process guard {drop_index} must be refused"
            );
        }
        // A guard carrying a different payload is refused even when the count matches.
        let mut altered = guards.clone();
        for guard in &mut altered {
            if let tracejit_guards::Guard::ProcessUmask { changes, .. } = guard {
                changes[0].set = 0o002;
            }
        }
        assert!(permission_guard_correspondence(&manifest, &altered).is_err());
    }

    #[test]
    fn an_artifact_anchor_must_name_the_obligation_that_establishes_it() {
        let entry = creation("out.bin", 5);
        let manifest = ObligationManifest::new(vec![entry.clone()]);
        let artifact = |mode: u32| tracejit_cache::OutputArtifact {
            path: PathBuf::from("out.bin"),
            kind: OutputKind::File,
            content: Some(Hash::from(blake3::hash(b"bytes"))),
            unix_mode: Some(mode),
            unix_file_type: Some(0o100000),
            permission: Some(tracejit_effects::PermissionArtifact {
                final_lifetime: tracejit_effects::LifetimeId::Created { sequence: 5 },
                origin: entry.id.clone(),
            }),
            unix_uid: Some(3),
            unix_gid: Some(4),
            unix_accessed_ns: Some(1),
            unix_modified_ns: Some(1),
            artifact_version: 3,
            allows_create: true,
        };
        assert!(artifact_correspondence(&manifest, &[artifact(0o644)]).is_ok());
        // The artifact restores a mode the creation obligation does not establish.
        assert!(artifact_correspondence(&manifest, &[artifact(0o600)]).is_err());
        let mut wrong_path = artifact(0o644);
        wrong_path.path = PathBuf::from("other.bin");
        assert!(artifact_correspondence(&manifest, &[wrong_path]).is_err());
        let mut unanchored = artifact(0o644);
        unanchored.permission = None;
        assert!(artifact_correspondence(&manifest, &[unanchored]).is_err());
    }

    /// A created output whose final metadata differs from what its creation's own descriptor showed
    /// must be connected to it by recorded metadata operations (Revision 5 review). Revision 4 wrote
    /// the artifact's mode into the creation observation, which erased the independent evidence; the
    /// two states are now kept apart and the artifact must match the state the recorded chain
    /// reaches, re-walked from the obligation chain itself.
    #[test]
    fn a_creation_and_its_final_state_must_be_connected_by_a_recorded_transition() {
        let origin = creation("out.bin", 3);
        let artifact = |mode: u32| tracejit_cache::OutputArtifact {
            path: PathBuf::from("out.bin"),
            kind: OutputKind::File,
            content: Some(Hash::from(blake3::hash(b"bytes"))),
            unix_mode: Some(mode),
            unix_file_type: Some(0o100000),
            permission: Some(tracejit_effects::PermissionArtifact {
                final_lifetime: tracejit_effects::LifetimeId::Created { sequence: 3 },
                origin: origin.id.clone(),
            }),
            unix_uid: Some(3),
            unix_gid: Some(4),
            unix_accessed_ns: Some(1),
            unix_modified_ns: Some(1),
            artifact_version: 3,
            allows_create: true,
        };
        let creation_state = |effects: &[tracejit_effects::EffectRecord]| {
            tracejit_effects::observations(effects)
                .into_iter()
                .find_map(|observation| match &observation.expectation {
                    PermissionExpectation::Creation {
                        produced,
                        transition,
                        ..
                    } => Some(match produced {
                        PathState::Regular { mode, .. } => (*mode, transition.clone()),
                        _ => panic!("the fixture creates a regular file"),
                    }),
                    _ => None,
                })
                .expect("a creation observation")
        };

        // 1. No recorded operation produces 0600 from the creation's 0644: refused, and the
        //    creation observation still carries what the descriptor showed.
        let (mut effects, _) = complete_stream();
        let reason = establish_creation_transitions(&mut effects, &[artifact(0o600)])
            .expect("an unestablished final state must be refused");
        assert!(reason.contains("do not establish"), "{reason}");
        assert_eq!(creation_state(&effects).0, 0o644);
        let manifest = build_permission_manifest(&effects);
        assert!(artifact_correspondence(&manifest, &[artifact(0o600)]).is_err());

        // 2. With the `chmod` recorded, the same final state is admitted through the transition,
        //    and the creation observation still holds 0644 rather than being rewritten to 0600.
        let (mut effects, _) = complete_stream_with_chmod();
        assert!(establish_creation_transitions(&mut effects, &[artifact(0o600)]).is_none());
        let (mode, transition) = creation_state(&effects);
        assert_eq!(
            mode, 0o644,
            "the descriptor-observed creation state must not be rewritten"
        );
        let transition = transition.expect("a recorded transition");
        assert_eq!(transition.sequence, vec![4]);
        let manifest = build_permission_manifest(&effects);
        assert!(artifact_correspondence(&manifest, &[artifact(0o600)]).is_ok());

        // 3. A transition payload that claims a state the recorded operations do not reach is
        //    refused even when the artifact agrees with the payload.
        let mut tampered = build_permission_manifest(&effects);
        for entry in &mut tampered.entries {
            if let PermissionExpectation::Creation { transition, .. } = &mut entry.expectation {
                *transition = Some(tracejit_effects::CreationTransition {
                    sequence: vec![4],
                    final_state: PathState::Regular {
                        dev: 0,
                        ino: 0,
                        mode: 0o640,
                        uid: 3,
                        gid: 4,
                        nlink: 1,
                    },
                });
            }
        }
        assert!(artifact_correspondence(&tampered, &[artifact(0o640)]).is_err());
    }

    /// One `chmod` occurrence in the `out.bin` lifetime created at sequence 3.
    fn metadata_step(
        sequence: u64,
        target: u32,
        observed: u32,
        outcome: tracejit_effects::MetadataOutcome,
    ) -> ManifestEntry {
        ManifestEntry {
            id: ObligationId {
                effect_sequence: sequence,
                process: ProcessIdentity {
                    pid: 11,
                    start_time: 7,
                },
                lifetime: Some(tracejit_effects::LifetimeId::Created { sequence: 3 }),
                operation: ObligationKind::Metadata,
                path: PathBuf::from("out.bin"),
            },
            expectation: PermissionExpectation::Metadata {
                operation: tracejit_effects::MetadataOperation::Chmod,
                requested: observed,
                target: PathState::Regular {
                    dev: 1,
                    ino: 2,
                    mode: target,
                    uid: 3,
                    gid: 4,
                    nlink: 1,
                },
                credential: Hash::from(blake3::hash(b"credential")),
                outcome,
                observed: PathState::Regular {
                    dev: 1,
                    ino: 2,
                    mode: observed,
                    uid: 3,
                    gid: 4,
                    nlink: 1,
                },
            },
        }
    }

    /// An artifact for the `out.bin` creation at sequence 3 that publishes `mode`.
    fn creation_artifact(origin: &ManifestEntry, mode: u32) -> tracejit_cache::OutputArtifact {
        tracejit_cache::OutputArtifact {
            path: PathBuf::from("out.bin"),
            kind: OutputKind::File,
            content: Some(Hash::from(blake3::hash(b"bytes"))),
            unix_mode: Some(mode),
            unix_file_type: Some(0o100000),
            permission: Some(tracejit_effects::PermissionArtifact {
                final_lifetime: tracejit_effects::LifetimeId::Created { sequence: 3 },
                origin: origin.id.clone(),
            }),
            unix_uid: Some(3),
            unix_gid: Some(4),
            unix_accessed_ns: Some(1),
            unix_modified_ns: Some(1),
            artifact_version: 3,
            allows_create: true,
        }
    }

    /// Build the creation entry, its metadata occurrences and the transition that names them.
    fn creation_with_history(
        steps: &[(u64, u32, u32)],
        transition: Option<Vec<u64>>,
        artifact_mode: u32,
    ) -> (
        ObligationManifest,
        ObligationManifest,
        tracejit_cache::OutputArtifact,
    ) {
        let origin = creation("out.bin", 3);
        let mut entries = vec![origin.clone()];
        for (sequence, target, observed) in steps {
            entries.push(metadata_step(
                *sequence,
                *target,
                *observed,
                tracejit_effects::MetadataOutcome::Succeeded,
            ));
        }
        let mut anchored = origin.clone();
        if let PermissionExpectation::Creation {
            transition: slot, ..
        } = &mut anchored.expectation
        {
            *slot = transition.map(|sequence| tracejit_effects::CreationTransition {
                final_state: PathState::Regular {
                    dev: 1,
                    ino: 2,
                    mode: artifact_mode,
                    uid: 3,
                    gid: 4,
                    nlink: 1,
                },
                sequence,
            });
        }
        entries[0] = anchored;
        let artifact = creation_artifact(&entries[0], artifact_mode);
        (
            ObligationManifest::new(vec![origin]),
            ObligationManifest::new(entries),
            artifact,
        )
    }

    #[test]
    fn a_valid_ordered_metadata_chain_is_accepted() {
        let (origin_manifest, manifest, artifact) = creation_with_history(
            &[(4, 0o644, 0o600), (5, 0o600, 0o640)],
            Some(vec![4, 5]),
            0o640,
        );
        let origin = origin_manifest.entries[0].clone();
        let transition = match &manifest.entries[0].expectation {
            PermissionExpectation::Creation {
                transition: Some(transition),
                ..
            } => transition.clone(),
            other => panic!("a recorded transition: {other:?}"),
        };
        assert!(creation_transition_is_established(&origin, &transition, &manifest).is_ok());
        assert!(artifact_correspondence(&manifest, &[artifact]).is_ok());
    }

    #[test]
    fn a_reversed_metadata_chain_is_rejected() {
        // The occurrences exist, but the payload names them in the reverse of the order the trace
        // recorded. Accepting it would attribute the final state to an occurrence that had not
        // happened yet.
        let (origin_manifest, manifest, _) = creation_with_history(
            &[(4, 0o644, 0o600), (5, 0o600, 0o640)],
            Some(vec![5, 4]),
            0o640,
        );
        let origin = origin_manifest.entries[0].clone();
        let transition = match &manifest.entries[0].expectation {
            PermissionExpectation::Creation {
                transition: Some(transition),
                ..
            } => transition.clone(),
            other => panic!("a recorded transition: {other:?}"),
        };
        let reason = creation_transition_is_established(&origin, &transition, &manifest)
            .expect_err("a reversed chain must be refused");
        assert!(reason.contains("strictly"), "{reason}");
    }

    #[test]
    fn a_duplicated_metadata_occurrence_is_rejected() {
        let (origin_manifest, manifest, _) =
            creation_with_history(&[(4, 0o644, 0o600)], Some(vec![4, 4]), 0o600);
        let origin = origin_manifest.entries[0].clone();
        let transition = match &manifest.entries[0].expectation {
            PermissionExpectation::Creation {
                transition: Some(transition),
                ..
            } => transition.clone(),
            other => panic!("a recorded transition: {other:?}"),
        };
        let reason = creation_transition_is_established(&origin, &transition, &manifest)
            .expect_err("a duplicated occurrence must be refused");
        assert!(
            reason.contains("strictly") || reason.contains("twice"),
            "{reason}"
        );
    }

    #[test]
    fn a_metadata_occurrence_before_the_creation_is_rejected() {
        let (origin_manifest, manifest, _) =
            creation_with_history(&[(2, 0o644, 0o600)], Some(vec![2]), 0o600);
        let origin = origin_manifest.entries[0].clone();
        let transition = match &manifest.entries[0].expectation {
            PermissionExpectation::Creation {
                transition: Some(transition),
                ..
            } => transition.clone(),
            other => panic!("a recorded transition: {other:?}"),
        };
        let reason = creation_transition_is_established(&origin, &transition, &manifest)
            .expect_err("an occurrence before the creation must be refused");
        assert!(reason.contains("strictly"), "{reason}");
    }

    #[test]
    fn an_omitted_later_metadata_mutation_is_rejected() {
        // The artifact's state is reachable through the first occurrence alone, but the lifetime
        // records a second one that the payload leaves out.
        let (origin_manifest, manifest, artifact) = creation_with_history(
            &[(4, 0o644, 0o600), (5, 0o600, 0o644)],
            Some(vec![4]),
            0o600,
        );
        let origin = origin_manifest.entries[0].clone();
        let transition = match &manifest.entries[0].expectation {
            PermissionExpectation::Creation {
                transition: Some(transition),
                ..
            } => transition.clone(),
            other => panic!("a recorded transition: {other:?}"),
        };
        let reason = creation_transition_is_established(&origin, &transition, &manifest)
            .expect_err("an omitted later mutation must be refused");
        assert!(reason.contains("metadata history"), "{reason}");
        assert!(artifact_correspondence(&manifest, &[artifact]).is_err());
    }

    #[test]
    fn an_unexplained_intermediate_state_is_rejected() {
        // The second occurrence starts from 0640 although the first ended at 0600. The record
        // claims a mutation whose input it never observed.
        let (origin_manifest, manifest, _) = creation_with_history(
            &[(4, 0o644, 0o600), (5, 0o640, 0o600)],
            Some(vec![4, 5]),
            0o600,
        );
        let origin = origin_manifest.entries[0].clone();
        let transition = match &manifest.entries[0].expectation {
            PermissionExpectation::Creation {
                transition: Some(transition),
                ..
            } => transition.clone(),
            other => panic!("a recorded transition: {other:?}"),
        };
        let reason = creation_transition_is_established(&origin, &transition, &manifest)
            .expect_err("an unexplained intermediate state must be refused");
        assert!(reason.contains("does not explain"), "{reason}");
    }

    #[test]
    fn an_artifact_that_ignores_a_later_metadata_mutation_is_rejected() {
        // The artifact equals the creation's own state, and the record omits the transition. The
        // lifetime still records a mutation, so the metadata claim contradicts that mutation.
        let (_, manifest, artifact) = creation_with_history(&[(4, 0o644, 0o600)], None, 0o644);
        let reason = artifact_correspondence(&manifest, &[artifact])
            .expect_err("an artifact that ignores a recorded mutation must be refused");
        assert!(reason.contains("ignores"), "{reason}");
    }

    #[test]
    fn a_wrong_lifetime_or_pathname_is_rejected() {
        let (origin_manifest, manifest, artifact) =
            creation_with_history(&[(4, 0o644, 0o600)], Some(vec![4]), 0o600);
        let origin = origin_manifest.entries[0].clone();
        // An occurrence that claims another lifetime is a lifetime transition the model refuses.
        let mut foreign = manifest.clone();
        foreign.entries[1].id.lifetime =
            Some(tracejit_effects::LifetimeId::Created { sequence: 9 });
        let transition = match &foreign.entries[0].expectation {
            PermissionExpectation::Creation {
                transition: Some(transition),
                ..
            } => transition.clone(),
            other => panic!("a recorded transition: {other:?}"),
        };
        let reason = creation_transition_is_established(&origin, &transition, &foreign)
            .expect_err("another lifetime must be refused");
        assert!(reason.contains("another lifetime"), "{reason}");
        // An occurrence at another pathname cannot establish this artifact either: the history is
        // empty and the artifact publishes a state the creation did not produce.
        let mut elsewhere = manifest.clone();
        elsewhere.entries[1].id.path = PathBuf::from("other.bin");
        assert!(creation_transition_is_established(&origin, &transition, &elsewhere).is_err());
        assert!(artifact_correspondence(&elsewhere, &[artifact]).is_err());
    }

    #[test]
    fn a_failed_metadata_operation_is_rejected() {
        let origin = creation("out.bin", 3);
        let manifest = ObligationManifest::new(vec![
            origin.clone(),
            metadata_step(
                4,
                0o644,
                0o600,
                tracejit_effects::MetadataOutcome::Failed { errno: libc::EPERM },
            ),
        ]);
        let transition = tracejit_effects::CreationTransition {
            sequence: vec![4],
            final_state: PathState::Regular {
                dev: 1,
                ino: 2,
                mode: 0o600,
                uid: 3,
                gid: 4,
                nlink: 1,
            },
        };
        let reason = creation_transition_is_established(&origin, &transition, &manifest)
            .expect_err("a failed metadata operation must be refused");
        assert!(reason.contains("captured success"), "{reason}");
    }

    #[test]
    fn a_missing_observation_and_its_guard_are_detected() {
        // Set A derives the occurrence from the ordinary effect journal only. A manifest reduced
        // to drop the observation and its guard still leaves A longer than B and C.
        let effects = vec![tracejit_effects::EffectRecord {
            sequence: 9,
            pid: 11,
            effect: Effect::Write(WriteEffect::File(tracejit_effects::FileWrite {
                path: PathBuf::from("out.bin"),
                operation: FileWriteKind::CreateOrModify,
                allows_create: Some(true),
                semantic: tracejit_effects::FileWriteSemantic::Create,
            })),
        }];
        let manifest = ObligationManifest::new(Vec::new());
        let reason = permission_completeness(&effects, &manifest, &BTreeSet::new())
            .expect("a missing observation must be refused");
        assert!(reason.contains("ordinary write occurrences"), "{reason}");
    }

    /// One complete permission stream: the root's initial mask, its credential domain and one
    /// creation whose ordinary effect is recorded next to its observation.
    fn complete_stream() -> (Vec<tracejit_effects::EffectRecord>, ObligationManifest) {
        use tracejit_effects::{PermissionObservation, ReadEffect};
        let process = ProcessIdentity {
            pid: 11,
            start_time: 7,
        };
        let entry = creation("out.bin", 3);
        let initial = ManifestEntry {
            id: ObligationId {
                effect_sequence: 1,
                process,
                lifetime: None,
                operation: ObligationKind::InitialUmask,
                path: PathBuf::from("/proc/self/status"),
            },
            expectation: PermissionExpectation::InitialUmask {
                inherited: 0o022,
                parent: None,
                fork_sequence: None,
            },
        };
        let credential = ManifestEntry {
            id: ObligationId {
                effect_sequence: 2,
                process,
                lifetime: None,
                operation: ObligationKind::CredentialDomain,
                path: PathBuf::from("/proc/self/status"),
            },
            expectation: PermissionExpectation::CredentialDomain {
                domain: tracejit_effects::CredentialDomain {
                    digest: Hash::from(blake3::hash(b"digest")),
                    extra: String::new(),
                    user_ns: 1,
                    uid_map: "0 0 1".into(),
                    gid_map: "0 0 1".into(),
                    lsm_label: "unconfined".into(),
                },
            },
        };
        let observation = |entry: &ManifestEntry| tracejit_effects::EffectRecord {
            sequence: entry.id.effect_sequence + 100,
            pid: entry.id.process.pid,
            effect: Effect::Read(ReadEffect::Permission(PermissionObservation::new(
                entry.id.effect_sequence,
                entry.id.process,
                entry.id.lifetime,
                entry.id.path.clone(),
                entry.expectation.clone(),
            ))),
        };
        let effects = vec![
            observation(&initial),
            observation(&credential),
            tracejit_effects::EffectRecord {
                sequence: 3,
                pid: 11,
                effect: Effect::Write(WriteEffect::File(tracejit_effects::FileWrite {
                    path: PathBuf::from("out.bin"),
                    operation: FileWriteKind::CreateOrModify,
                    allows_create: Some(true),
                    semantic: tracejit_effects::FileWriteSemantic::Create,
                })),
            },
            observation(&entry),
        ];
        (
            effects,
            ObligationManifest::new(vec![initial, credential, entry]),
        )
    }

    /// The complete stream plus one recorded `chmod` from the creation's 0644 to 0600, so the
    /// effect stream itself establishes the transition an artifact publishing 0600 needs.
    fn complete_stream_with_chmod() -> (Vec<tracejit_effects::EffectRecord>, ObligationManifest) {
        use tracejit_effects::{
            MetadataOperation, MetadataOutcome, PermissionObservation, ReadEffect,
        };
        let (mut effects, mut manifest) = complete_stream();
        let process = ProcessIdentity {
            pid: 11,
            start_time: 7,
        };
        let state = |mode: u32| PathState::Regular {
            dev: 1,
            ino: 2,
            mode,
            uid: 3,
            gid: 4,
            nlink: 1,
        };
        let entry = ManifestEntry {
            id: ObligationId {
                effect_sequence: 4,
                process,
                lifetime: Some(tracejit_effects::LifetimeId::Created { sequence: 3 }),
                operation: ObligationKind::Metadata,
                path: PathBuf::from("out.bin"),
            },
            expectation: PermissionExpectation::Metadata {
                operation: MetadataOperation::Chmod,
                requested: 0o600,
                target: state(0o644),
                credential: Hash::from(blake3::hash(b"credential")),
                outcome: MetadataOutcome::Succeeded,
                observed: state(0o600),
            },
        };
        effects.push(tracejit_effects::EffectRecord {
            sequence: 4,
            pid: 11,
            effect: Effect::Write(WriteEffect::File(tracejit_effects::FileWrite {
                path: PathBuf::from("out.bin"),
                operation: FileWriteKind::CreateOrModify,
                allows_create: Some(false),
                semantic: tracejit_effects::FileWriteSemantic::Metadata,
            })),
        });
        effects.push(tracejit_effects::EffectRecord {
            sequence: 104,
            pid: 11,
            effect: Effect::Read(ReadEffect::Permission(PermissionObservation::new(
                4,
                process,
                entry.id.lifetime,
                entry.id.path.clone(),
                entry.expectation.clone(),
            ))),
        });
        manifest.entries.push(entry);
        (effects, manifest)
    }

    fn without_observation(
        effects: &[tracejit_effects::EffectRecord],
        manifest: &ObligationManifest,
        kind: ObligationKind,
    ) -> (Vec<tracejit_effects::EffectRecord>, ObligationManifest) {
        let effects = effects
            .iter()
            .filter(|record| match &record.effect {
                Effect::Read(ReadEffect::Permission(observation)) => {
                    observation.id.operation != kind
                }
                _ => true,
            })
            .cloned()
            .collect();
        let manifest = ObligationManifest::new(
            manifest
                .entries
                .iter()
                .filter(|entry| entry.id.operation != kind)
                .cloned()
                .collect(),
        );
        (effects, manifest)
    }

    #[test]
    fn a_complete_stream_admits() {
        let (effects, manifest) = complete_stream();
        assert!(
            permission_completeness(&effects, &manifest, &BTreeSet::new()).is_none(),
            "{:?}",
            permission_completeness(&effects, &manifest, &BTreeSet::new())
        );
    }

    #[test]
    fn dropping_the_initial_umask_observation_with_its_entry_and_guard_is_detected() {
        // The guard for this entry is compiled from the manifest, so dropping the observation, its
        // entry and its guard together is exactly the state this check must reject.
        let (effects, manifest) = complete_stream();
        let (effects, manifest) =
            without_observation(&effects, &manifest, ObligationKind::InitialUmask);
        let reason = permission_completeness(&effects, &manifest, &BTreeSet::new())
            .expect("a dropped initial-umask obligation must be refused");
        assert!(reason.contains("initial-umask"), "{reason}");
    }

    #[test]
    fn dropping_the_credential_domain_observation_with_its_entry_and_guard_is_detected() {
        let (effects, manifest) = complete_stream();
        let (effects, manifest) =
            without_observation(&effects, &manifest, ObligationKind::CredentialDomain);
        let reason = permission_completeness(&effects, &manifest, &BTreeSet::new())
            .expect("a dropped credential-domain obligation must be refused");
        assert!(reason.contains("credential-domain"), "{reason}");
    }

    #[test]
    fn dropping_the_creation_observation_with_its_entry_and_guard_is_detected() {
        let (effects, manifest) = complete_stream();
        let (effects, manifest) = without_observation(&effects, &manifest, ObligationKind::Create);
        let reason = permission_completeness(&effects, &manifest, &BTreeSet::new())
            .expect("a dropped creation obligation must be refused");
        assert!(
            reason.contains("ordinary write occurrences")
                || reason.contains("operation identities"),
            "{reason}"
        );
    }

    #[test]
    fn a_lifetime_that_contradicts_the_effect_stream_is_detected() {
        let (mut effects, mut manifest) = complete_stream();
        // Claim the creation continues the inode of the initial-umask record, which is not an
        // occurrence at all. Both sets agree with each other, so only the independent lifetime
        // reconciliation can catch it.
        let bogus = Some(tracejit_effects::LifetimeId::Created { sequence: 1 });
        for entry in &mut manifest.entries {
            if entry.id.operation == ObligationKind::Create {
                entry.id.lifetime = bogus;
            }
        }
        for record in &mut effects {
            if let Effect::Read(ReadEffect::Permission(observation)) = &mut record.effect {
                if observation.id.operation == ObligationKind::Create {
                    observation.id.lifetime = bogus;
                }
            }
        }
        let reason = permission_completeness(&effects, &manifest, &BTreeSet::new())
            .expect("a lifetime that contradicts the effect stream must be refused");
        assert!(reason.contains("lifetime"), "{reason}");
    }

    /// The ordinary effect and the observation must agree on the operation independently. A record
    /// that claims a creation for an ordinary write whose captured semantic is a metadata change
    /// is refused; before the semantic was carried in the ordinary stream both classes were
    /// admissible for that anchor.
    #[test]
    fn an_operation_that_contradicts_the_captured_semantic_is_refused() {
        let (mut effects, manifest) = complete_stream();
        for record in &mut effects {
            if let Effect::Write(WriteEffect::File(write)) = &mut record.effect {
                write.semantic = tracejit_effects::FileWriteSemantic::Metadata;
            }
        }
        let reason = permission_completeness(&effects, &manifest, &BTreeSet::new())
            .expect("a contradictory operation identity must be refused");
        assert!(reason.contains("ordinary effect establishes"), "{reason}");
    }

    /// A record whose ordinary stream carries no semantic cannot distinguish an existing write from
    /// a metadata change or a creation; it is refused instead of admitted through a union.
    #[test]
    fn an_unrecorded_semantic_is_refused_as_indistinguishable() {
        let (mut effects, manifest) = complete_stream();
        for record in &mut effects {
            if let Effect::Write(WriteEffect::File(write)) = &mut record.effect {
                write.semantic = tracejit_effects::FileWriteSemantic::Unrecorded;
            }
        }
        let reason = permission_completeness(&effects, &manifest, &BTreeSet::new())
            .expect("an indistinguishable operation must be refused");
        assert!(
            reason.contains("does not identify one operation class"),
            "{reason}"
        );
    }

    /// One metadata-write stream: the root's initial mask and credential domain plus one `chmod`
    /// occurrence carrying the given outcome and the state read back after the operation.
    fn metadata_stream(
        outcome: tracejit_effects::MetadataOutcome,
        observed_mode: u32,
    ) -> (
        Vec<tracejit_effects::EffectRecord>,
        ObligationManifest,
        ManifestEntry,
    ) {
        use tracejit_effects::{PermissionObservation, ReadEffect};
        let process = ProcessIdentity {
            pid: 11,
            start_time: 7,
        };
        let target = PathState::Regular {
            dev: 1,
            ino: 2,
            mode: 0o644,
            uid: 3,
            gid: 4,
            nlink: 1,
        };
        let expectation = PermissionExpectation::Metadata {
            operation: tracejit_effects::MetadataOperation::Chmod,
            requested: 0o4755,
            target,
            credential: Hash::from(blake3::hash(b"credential")),
            outcome,
            observed: PathState::Regular {
                dev: 1,
                ino: 2,
                mode: observed_mode,
                uid: 3,
                gid: 4,
                nlink: 1,
            },
        };
        let entry = ManifestEntry {
            id: ObligationId {
                effect_sequence: 3,
                process,
                lifetime: Some(tracejit_effects::LifetimeId::External {
                    dev: 9,
                    ino: 10,
                    first_sequence: 3,
                }),
                operation: ObligationKind::Metadata,
                path: PathBuf::from("out.bin"),
            },
            expectation,
        };
        let initial = ManifestEntry {
            id: ObligationId {
                effect_sequence: 1,
                process,
                lifetime: None,
                operation: ObligationKind::InitialUmask,
                path: PathBuf::from("/proc/self/status"),
            },
            expectation: PermissionExpectation::InitialUmask {
                inherited: 0o022,
                parent: None,
                fork_sequence: None,
            },
        };
        let credential = ManifestEntry {
            id: ObligationId {
                effect_sequence: 2,
                process,
                lifetime: None,
                operation: ObligationKind::CredentialDomain,
                path: PathBuf::from("/proc/self/status"),
            },
            expectation: PermissionExpectation::CredentialDomain {
                domain: tracejit_effects::CredentialDomain {
                    digest: Hash::from(blake3::hash(b"digest")),
                    extra: String::new(),
                    user_ns: 1,
                    uid_map: "0 0 1".into(),
                    gid_map: "0 0 1".into(),
                    lsm_label: "unconfined".into(),
                },
            },
        };
        let effects = vec![
            tracejit_effects::EffectRecord {
                sequence: 101,
                pid: 11,
                effect: Effect::Read(ReadEffect::Permission(PermissionObservation::new(
                    1,
                    initial.id.process,
                    None,
                    initial.id.path.clone(),
                    initial.expectation.clone(),
                ))),
            },
            tracejit_effects::EffectRecord {
                sequence: 102,
                pid: 11,
                effect: Effect::Read(ReadEffect::Permission(PermissionObservation::new(
                    2,
                    credential.id.process,
                    None,
                    credential.id.path.clone(),
                    credential.expectation.clone(),
                ))),
            },
            tracejit_effects::EffectRecord {
                sequence: 3,
                pid: 11,
                effect: Effect::Write(WriteEffect::File(tracejit_effects::FileWrite {
                    path: PathBuf::from("out.bin"),
                    operation: FileWriteKind::CreateOrModify,
                    allows_create: Some(false),
                    semantic: tracejit_effects::FileWriteSemantic::Metadata,
                })),
            },
            tracejit_effects::EffectRecord {
                sequence: 103,
                pid: 11,
                effect: Effect::Read(ReadEffect::Permission(PermissionObservation::new(
                    3,
                    entry.id.process,
                    entry.id.lifetime,
                    entry.id.path.clone(),
                    entry.expectation.clone(),
                ))),
            },
        ];
        let manifest = ObligationManifest::new(vec![initial, credential, entry.clone()]);
        (effects, manifest, entry)
    }

    #[test]
    fn a_metadata_outcome_that_is_not_a_captured_success_is_refused() {
        let (effects, manifest, _) = metadata_stream(
            tracejit_effects::MetadataOutcome::Failed { errno: libc::EPERM },
            0o600,
        );
        let reason = permission_completeness(&effects, &manifest, &BTreeSet::new())
            .expect("a failed metadata outcome must be refused");
        assert!(reason.contains("captured success"), "{reason}");
    }

    /// A successful `chmod` request does not establish the requested bits: the kernel can clear
    /// them. The artifact is compared with the state read back after the operation, so one that
    /// claims a set-user-ID bit the syscall did not produce is refused, while one that claims the
    /// observed state is admitted.
    #[test]
    fn a_metadata_artifact_must_match_the_observed_post_operation_state() {
        let (_, manifest, entry) =
            metadata_stream(tracejit_effects::MetadataOutcome::Succeeded, 0o755);
        let artifact = |mode: u32| tracejit_cache::OutputArtifact {
            path: PathBuf::from("out.bin"),
            kind: OutputKind::File,
            content: Some(Hash::from(blake3::hash(b"bytes"))),
            unix_mode: Some(mode),
            unix_file_type: Some(0o100000),
            permission: Some(tracejit_effects::PermissionArtifact {
                final_lifetime: entry.id.lifetime.expect("a metadata lifetime"),
                origin: entry.id.clone(),
            }),
            unix_uid: Some(3),
            unix_gid: Some(4),
            unix_accessed_ns: Some(1),
            unix_modified_ns: Some(1),
            artifact_version: 3,
            allows_create: false,
        };
        assert!(artifact_correspondence(&manifest, &[artifact(0o4755)]).is_err());
        assert!(artifact_correspondence(&manifest, &[artifact(0o755)]).is_ok());
    }

    #[test]
    fn a_manifest_payload_that_disagrees_with_the_observation_is_detected() {
        let (effects, manifest) = complete_stream();
        let mut tampered = manifest;
        for entry in &mut tampered.entries {
            if let PermissionExpectation::Creation { produced, .. } = &mut entry.expectation {
                *produced = PathState::Regular {
                    dev: 1,
                    ino: 2,
                    mode: 0o600,
                    uid: 3,
                    gid: 4,
                    nlink: 1,
                };
            }
        }
        let reason = permission_completeness(&effects, &tampered, &BTreeSet::new())
            .expect("a payload mismatch must be refused");
        assert!(
            reason.contains("does not carry the recorded observations"),
            "{reason}"
        );
    }

    /// A second metadata occurrence of the anchored lifetime at another pathname. A rename is the
    /// only way an inode changes its name, so this record describes a pathname transition the
    /// restricted model does not reconstruct.
    fn moved_step(sequence: u64, path: &str, target: u32, observed: u32) -> ManifestEntry {
        let mut entry = metadata_step(
            sequence,
            target,
            observed,
            tracejit_effects::MetadataOutcome::Succeeded,
        );
        entry.id.path = PathBuf::from(path);
        entry.expectation = PermissionExpectation::Metadata {
            operation: tracejit_effects::MetadataOperation::Chmod,
            requested: observed,
            target: PathState::Regular {
                dev: 1,
                ino: 2,
                mode: target,
                uid: 3,
                gid: 4,
                nlink: 1,
            },
            credential: Hash::from(blake3::hash(b"credential")),
            outcome: tracejit_effects::MetadataOutcome::Succeeded,
            observed: PathState::Regular {
                dev: 1,
                ino: 2,
                mode: observed,
                uid: 3,
                gid: 4,
                nlink: 1,
            },
        };
        entry
    }

    /// An occurrence of another kind in the anchored lifetime, at the output's pathname.
    fn occurrence(sequence: u64, operation: ObligationKind) -> ManifestEntry {
        ManifestEntry {
            id: ObligationId {
                effect_sequence: sequence,
                process: ProcessIdentity {
                    pid: 11,
                    start_time: 7,
                },
                lifetime: Some(tracejit_effects::LifetimeId::Created { sequence: 3 }),
                operation,
                path: PathBuf::from("out.bin"),
            },
            expectation: match operation {
                ObligationKind::Delete => PermissionExpectation::Delete {
                    target: PathState::Regular {
                        dev: 1,
                        ino: 2,
                        mode: 0o600,
                        uid: 3,
                        gid: 4,
                        nlink: 1,
                    },
                    parent: parent(),
                    credential: Hash::from(blake3::hash(b"credential")),
                },
                _ => PermissionExpectation::Rename {
                    source: PathState::Regular {
                        dev: 1,
                        ino: 2,
                        mode: 0o600,
                        uid: 3,
                        gid: 4,
                        nlink: 1,
                    },
                    source_path: PathBuf::from("out.bin"),
                    source_parent: parent(),
                    destination: PathState::Absent,
                    destination_path: PathBuf::from("moved.bin"),
                    destination_parent: parent(),
                    credential: Hash::from(blake3::hash(b"credential")),
                    internal_source: Some(3),
                },
            },
        }
    }

    fn candidate_identity() -> tracejit_effects::ExecutionIdentity {
        tracejit_effects::ExecutionIdentity {
            executable_hash: Hash::from(blake3::hash(b"bin")),
            argv: vec!["demo".into()],
            cwd: PathBuf::from("/tmp"),
            environment: BTreeMap::new(),
            input_dependencies: Vec::new(),
            runtime_identity: tracejit_effects::RuntimeIdentity {
                os: "linux".into(),
                architecture: "x86_64".into(),
                kernel_release: "6".into(),
                kernel_version: "6".into(),
                hostname: "host".into(),
                domain_name: String::new(),
                uid: 0,
                euid: 0,
                gid: 0,
                egid: 0,
                stack_limit_soft: 0,
                stack_limit_hard: 0,
                nofile_limit_soft: 0,
                nofile_limit_hard: 0,
                as_limit_soft: 0,
                as_limit_hard: 0,
                rss_limit_soft: 0,
                rss_limit_hard: 0,
                stdin: tracejit_effects::StdinIdentity::Empty,
            },
        }
    }

    /// A complete candidate record whose creation at sequence 3 is followed by recorded metadata
    /// occurrences. It is fed to `admit_permission_manifest`, so a refusal is reached through the
    /// admission path, not through one helper: the manifest, the effects, the compiled guards and
    /// the output artifact are all part of the candidate.
    fn creation_candidate(
        steps: &[(u64, u32, u32)],
        transition: Option<(Vec<u64>, u32)>,
        artifact: Option<(u64, u32)>,
    ) -> StoredExecution {
        let process = ProcessIdentity {
            pid: 11,
            start_time: 7,
        };
        let lifetime = tracejit_effects::LifetimeId::Created { sequence: 3 };
        let mut entries = vec![
            ManifestEntry {
                id: ObligationId {
                    effect_sequence: 1,
                    process,
                    lifetime: None,
                    operation: ObligationKind::InitialUmask,
                    path: PathBuf::from("/proc/self/status"),
                },
                expectation: PermissionExpectation::InitialUmask {
                    inherited: 0o022,
                    parent: None,
                    fork_sequence: None,
                },
            },
            ManifestEntry {
                id: ObligationId {
                    effect_sequence: 2,
                    process,
                    lifetime: None,
                    operation: ObligationKind::CredentialDomain,
                    path: PathBuf::from("/proc/self/status"),
                },
                expectation: PermissionExpectation::CredentialDomain {
                    domain: tracejit_effects::CredentialDomain {
                        digest: Hash::from(blake3::hash(b"digest")),
                        extra: String::new(),
                        user_ns: 1,
                        uid_map: "0 0 1".into(),
                        gid_map: "0 0 1".into(),
                        lsm_label: "unconfined".into(),
                    },
                },
            },
        ];
        let mut origin = creation("out.bin", 3);
        if let PermissionExpectation::Creation {
            transition: slot, ..
        } = &mut origin.expectation
        {
            *slot = transition.map(|(sequence, mode)| tracejit_effects::CreationTransition {
                sequence,
                final_state: PathState::Regular {
                    dev: 1,
                    ino: 2,
                    mode,
                    uid: 3,
                    gid: 4,
                    nlink: 1,
                },
            });
        }
        entries.push(origin.clone());
        for (sequence, target, observed) in steps {
            entries.push(metadata_step(
                *sequence,
                *target,
                *observed,
                tracejit_effects::MetadataOutcome::Succeeded,
            ));
        }
        // The output's filesystem context names the output pathname without touching its inode. The
        // history reconstruction must skip it rather than read it as a pathname transition.
        entries.push(ManifestEntry {
            id: ObligationId {
                effect_sequence: 6,
                process,
                lifetime: None,
                operation: ObligationKind::FilesystemContext,
                path: PathBuf::from("out.bin"),
            },
            expectation: PermissionExpectation::FilesystemContext {
                identity: tracejit_effects::FilesystemIdentity {
                    f_type: 0xef53,
                    fsid: 1,
                    dev: 1,
                    mount_id: 1,
                    read_only: false,
                    idmap: tracejit_effects::MountIdMapping::Absent,
                    path: PathBuf::from("out.bin"),
                },
            },
        });
        let mut effects = Vec::new();
        for (index, entry) in entries.iter().enumerate() {
            if entry.id.operation.is_file_occurrence() {
                let (semantic, allows_create) = match entry.id.operation {
                    ObligationKind::Create => {
                        (tracejit_effects::FileWriteSemantic::Create, Some(true))
                    }
                    ObligationKind::Metadata => {
                        (tracejit_effects::FileWriteSemantic::Metadata, Some(false))
                    }
                    _ => (
                        tracejit_effects::FileWriteSemantic::ExistingWrite,
                        Some(false),
                    ),
                };
                effects.push(tracejit_effects::EffectRecord {
                    sequence: entry.id.effect_sequence,
                    pid: 11,
                    effect: Effect::Write(WriteEffect::File(tracejit_effects::FileWrite {
                        path: entry.id.path.clone(),
                        operation: FileWriteKind::CreateOrModify,
                        allows_create,
                        semantic,
                    })),
                });
            }
            effects.push(tracejit_effects::EffectRecord {
                sequence: 100 + index as u64,
                pid: 11,
                effect: Effect::Read(ReadEffect::Permission(
                    tracejit_effects::PermissionObservation::new(
                        entry.id.effect_sequence,
                        entry.id.process,
                        entry.id.lifetime,
                        entry.id.path.clone(),
                        entry.expectation.clone(),
                    ),
                )),
            });
        }
        let manifest = ObligationManifest::new(entries.clone());
        let guards = tracejit_guards::compile_permission_guards(&manifest);
        let outputs = artifact
            .map(|(anchor, mode)| {
                let entry = entries
                    .iter()
                    .find(|entry| entry.id.effect_sequence == anchor)
                    .expect("an anchored occurrence");
                OutputArtifact {
                    path: PathBuf::from("out.bin"),
                    kind: OutputKind::File,
                    content: Some(Hash::from(blake3::hash(b"bytes"))),
                    unix_mode: Some(mode),
                    unix_file_type: Some(0o100000),
                    permission: Some(tracejit_effects::PermissionArtifact {
                        final_lifetime: lifetime,
                        origin: entry.id.clone(),
                    }),
                    unix_uid: Some(3),
                    unix_gid: Some(4),
                    unix_accessed_ns: Some(1),
                    unix_modified_ns: Some(1),
                    artifact_version: 3,
                    allows_create: true,
                }
            })
            .into_iter()
            .collect();
        StoredExecution {
            id: "exec-1".into(),
            lookup_key: Hash::from(blake3::hash(b"key")),
            command: vec!["demo".into()],
            executable: PathBuf::from("/bin/demo"),
            identity: candidate_identity(),
            classification: DeterminismClass::Guarded,
            classification_reasons: Vec::new(),
            effects,
            permission_obligations: manifest,
            contract: None,
            guards,
            outputs,
            stdout: Hash::from(blake3::hash(b"out")),
            stderr: Hash::from(blake3::hash(b"")),
            exit_code: 0,
            termination: None,
            baseline_runtime_ns: 0,
            process_count: 1,
            trace: Default::default(),
            last_decision: DecisionRecord {
                decision: CacheDecision::Executed,
                reason: "fixture".into(),
                guard_failure: None,
                decided_unix_ms: 0,
            },
        }
    }

    fn transition_of(manifest: &ObligationManifest) -> tracejit_effects::CreationTransition {
        match &manifest.entries[0].expectation {
            PermissionExpectation::Creation {
                transition: Some(transition),
                ..
            } => transition.clone(),
            other => panic!("a recorded transition: {other:?}"),
        }
    }

    /// R6-B1: the artifact is anchored to the later metadata occurrence, so the correspondence
    /// branch checks that occurrence's observed state and never looks at the creation. The reversed
    /// transition is only refused because every guard-consumed creation transition is re-walked
    /// independently of artifact anchoring.
    #[test]
    fn a_reversed_transition_is_refused_when_the_artifact_anchors_a_later_occurrence() {
        let candidate = creation_candidate(
            &[(4, 0o644, 0o600), (5, 0o600, 0o640)],
            Some((vec![5, 4], 0o640)),
            Some((5, 0o640)),
        );
        let reason = admit_permission_manifest(&candidate)
            .expect_err("a reversed creation transition must be refused at admission");
        assert!(reason.contains("strictly"), "{reason}");
    }

    /// PR87-B2: the anchor's own observed state matches the artifact, so only terminal
    /// correspondence can reject it. The lifetime ends at 0640 (occurrence 5) while the artifact is
    /// anchored to occurrence 4, whose observed state is 0600.
    #[test]
    fn an_artifact_anchored_to_an_intermediate_metadata_state_is_refused() {
        let candidate = creation_candidate(
            &[(4, 0o644, 0o600), (5, 0o600, 0o640)],
            Some((vec![4, 5], 0o640)),
            Some((4, 0o600)),
        );
        let reason = admit_permission_manifest(&candidate)
            .expect_err("an intermediate metadata anchor must not stand for the terminal state");
        assert!(reason.contains("intermediate"), "{reason}");
    }

    /// The same record accepted when the artifact is anchored to the terminal occurrence, so the
    /// new check rejects the shape, not the history.
    #[test]
    fn an_artifact_anchored_to_the_terminal_metadata_state_is_accepted() {
        let candidate = creation_candidate(
            &[(4, 0o644, 0o600), (5, 0o600, 0o640)],
            Some((vec![4, 5], 0o640)),
            Some((5, 0o640)),
        );
        assert!(admit_permission_manifest(&candidate).is_ok());
    }

    /// R6-B1: a transition whose final state the recorded operations never reach is refused even
    /// though the artifact is anchored to a metadata occurrence whose observed state it matches.
    #[test]
    fn a_fabricated_transition_state_is_refused_without_a_creation_artifact_anchor() {
        let candidate = creation_candidate(
            &[(4, 0o644, 0o600), (5, 0o600, 0o640)],
            Some((vec![4, 5], 0o700)),
            Some((5, 0o640)),
        );
        let reason = admit_permission_manifest(&candidate)
            .expect_err("a fabricated transition final state must be refused");
        assert!(reason.contains("does not publish"), "{reason}");
    }

    #[test]
    fn a_same_lifetime_rename_is_refused() {
        let (origin_manifest, manifest, _) =
            creation_with_history(&[(4, 0o644, 0o600)], Some(vec![4]), 0o600);
        let origin = origin_manifest.entries[0].clone();
        let transition = transition_of(&manifest);
        let mut renamed = manifest.clone();
        renamed
            .entries
            .push(moved_step(6, "moved.bin", 0o600, 0o600));
        let reason = creation_transition_is_established(&origin, &transition, &renamed)
            .expect_err("a same-lifetime rename must be refused");
        assert!(reason.contains("pathname transition"), "{reason}");
    }

    #[test]
    fn a_deletion_inside_the_asserted_lifetime_is_refused() {
        let (origin_manifest, manifest, _) =
            creation_with_history(&[(4, 0o644, 0o600)], Some(vec![4]), 0o600);
        let origin = origin_manifest.entries[0].clone();
        let transition = transition_of(&manifest);
        let mut deleted = manifest.clone();
        deleted.entries.push(occurrence(6, ObligationKind::Delete));
        let reason = creation_transition_is_established(&origin, &transition, &deleted)
            .expect_err("a deletion inside the lifetime must be refused");
        assert!(reason.contains("removes"), "{reason}");
    }

    #[test]
    fn a_metadata_occurrence_on_another_pathname_is_refused() {
        let (origin_manifest, manifest, _) =
            creation_with_history(&[(4, 0o644, 0o600)], Some(vec![4]), 0o600);
        let origin = origin_manifest.entries[0].clone();
        let transition = transition_of(&manifest);
        let mut moved = manifest.clone();
        moved.entries.push(moved_step(6, "other.bin", 0o600, 0o600));
        let reason = creation_transition_is_established(&origin, &transition, &moved)
            .expect_err("a metadata occurrence at another pathname must be refused");
        assert!(reason.contains("pathname transition"), "{reason}");
    }

    #[test]
    fn a_duplicated_manifest_occurrence_is_refused() {
        let (origin_manifest, manifest, _) =
            creation_with_history(&[(4, 0o644, 0o600)], Some(vec![4]), 0o600);
        let origin = origin_manifest.entries[0].clone();
        let transition = transition_of(&manifest);
        let mut duplicated = manifest.clone();
        // A second record of the same execution step under another id: the transition payload does
        // not name it twice, the manifest carries it twice.
        duplicated
            .entries
            .push(occurrence(4, ObligationKind::RenameSource));
        let reason = creation_transition_is_established(&origin, &transition, &duplicated)
            .expect_err("a duplicated manifest occurrence must be refused");
        assert!(reason.contains("more than once"), "{reason}");
    }

    #[test]
    fn a_chain_that_returns_to_the_creation_mode_is_accepted() {
        let candidate = creation_candidate(
            &[(4, 0o644, 0o600), (5, 0o600, 0o644)],
            Some((vec![4, 5], 0o644)),
            Some((5, 0o644)),
        );
        assert!(admit_permission_manifest(&candidate).is_ok());
    }

    #[test]
    fn an_empty_transition_payload_on_a_valid_record_is_refused() {
        let candidate = creation_candidate(&[], Some((Vec::new(), 0o644)), Some((3, 0o644)));
        let reason = admit_permission_manifest(&candidate)
            .expect_err("an empty transition payload must be refused");
        assert!(reason.contains("names no metadata occurrence"), "{reason}");
    }

    /// TJ-ADV-001, Property B as tested here: admission-gate correspondence.
    ///
    /// Property B tests admission-gate correspondence for selected malformed stored execution
    /// records. It establishes regression coverage for omitted, additional and substituted compiled
    /// permission guards, refusal of an intermediate metadata anchor and acceptance of the
    /// terminal anchor. These tests do not establish end-to-end reuse authorization,
    /// runtime observation binding or
    /// last-observation-wins resistance.
    ///
    /// The tests drive `admit_permission_manifest`, the gate `execute` runs for each candidate
    /// before any guard is validated, any stream object is loaded and any destination is touched. A
    /// refusal here is a refusal that happens before reuse; it is not evidence about a reuse path
    /// that these tests do not exercise.
    ///
    /// Each test names the mutation that makes it fail. The mutation is applied by hand and
    /// reverted; it is never committed.
    ///
    /// The original test reproduced PR87-B2 independently at ed18578. PR #87 merged as
    /// 7e752ac and added the terminal metadata check in artifact_correspondence.
    mod tj_adv_001_admission_binding {
        use super::*;

        fn admitted_record() -> StoredExecution {
            let candidate = creation_candidate(
                &[(4, 0o644, 0o600)],
                Some((vec![4], 0o600)),
                Some((4, 0o600)),
            );
            assert!(
                admit_permission_manifest(&candidate).is_ok(),
                "{:?}",
                admit_permission_manifest(&candidate)
            );
            candidate
        }

        /// The guard-to-cache handoff: the guards the cache would validate are the admission
        /// decision. A candidate that drops one compiled permission guard must be refused, because
        /// reuse would then run a weaker decision than the record was admitted under.
        ///
        /// Caught mutation: remove the `permission_guard_correspondence(manifest,
        /// &candidate.guards)?` call from `admit_permission_manifest`. The reduced candidate is then
        /// admitted and the assertion fails.
        #[test]
        fn a_candidate_that_drops_a_compiled_permission_guard_is_refused() {
            let mut candidate = admitted_record();
            let dropped = candidate
                .guards
                .iter()
                .position(|guard| matches!(guard, tracejit_guards::Guard::ProcessUmask { .. }))
                .expect("a compiled process-umask guard");
            candidate.guards.remove(dropped);
            let reason = admit_permission_manifest(&candidate)
                .expect_err("a dropped permission guard must be refused");
            assert!(reason.contains("permission guards expected"), "{reason}");
        }

        /// The handoff runs in both directions: a candidate that carries a permission guard the
        /// manifest does not compile to is refused as well, so a record cannot buy admission by
        /// adding a guard that always passes.
        ///
        /// Caught mutation: replace `stored.len() != expected.len()` in
        /// `permission_guard_correspondence` with `stored.len() < expected.len()`. The candidate
        /// with one extra guard is then admitted and the assertion fails.
        #[test]
        fn a_candidate_that_adds_a_permission_guard_is_refused() {
            let mut candidate = admitted_record();
            let duplicate = candidate
                .guards
                .iter()
                .find(|guard| matches!(guard, tracejit_guards::Guard::ProcessUmask { .. }))
                .cloned()
                .expect("a compiled process-umask guard");
            candidate.guards.push(duplicate);
            let reason = admit_permission_manifest(&candidate)
                .expect_err("an extra permission guard must be refused");
            assert!(reason.contains("permission guards expected"), "{reason}");
        }

        /// A same-length guard substitution: the guard count is unchanged, so only a payload
        /// comparison can see it. A record admitted with one payload must not be served with another.
        ///
        /// Caught mutation: replace the payload comparison in `permission_guard_correspondence`
        /// (`stored.iter().zip(&expected).any(|(stored, expected)| *stored != expected)`) so only
        /// the lengths are compared. The substituted candidate is then admitted and the assertion
        /// fails.
        #[test]
        fn a_permission_guard_with_a_different_payload_of_the_same_length_is_refused() {
            let mut candidate = admitted_record();
            let guard_count = candidate.guards.len();
            let mut substituted = false;
            for guard in &mut candidate.guards {
                if let tracejit_guards::Guard::Permission {
                    expected: tracejit_effects::PermissionExpectation::Creation { umask, .. },
                    ..
                } = guard
                {
                    *umask ^= 0o002;
                    substituted = true;
                    break;
                }
            }
            assert!(
                substituted,
                "the admitted record must compile a creation permission guard"
            );
            assert_eq!(
                candidate.guards.len(),
                guard_count,
                "the substitution must keep the guard count, so only the payload comparison can see it"
            );
            let reason = admit_permission_manifest(&candidate)
                .expect_err("a same-length guard substitution must be refused");
            assert!(reason.contains("permission guards expected"), "{reason}");
        }

        /// The metadata anchor: an artifact must be anchored to the occurrence that establishes the
        /// state it restores, not to any earlier occurrence of the same lifetime. Here the lifetime
        /// is created at `0644`, moved to `0600` at sequence 4 and to `0640` at sequence 5, and the
        /// candidate's own transition says the terminal state is `0640`. An artifact that publishes
        /// `0600` and names occurrence 4 is bound to an intermediate admission decision, so the
        /// record contradicts itself and must be refused.
        ///
        /// Removing the terminal correspondence check would admit this record. The positive
        /// control below also rejects a blanket refusal of metadata anchors.
        #[test]
        fn an_artifact_anchored_to_an_intermediate_metadata_occurrence_is_refused() {
            let candidate = creation_candidate(
                &[(4, 0o644, 0o600), (5, 0o600, 0o640)],
                Some((vec![4, 5], 0o640)),
                Some((4, 0o600)),
            );
            let reason = admit_permission_manifest(&candidate).expect_err(
                "an artifact bound to an intermediate metadata occurrence must be refused",
            );
            assert!(reason.contains("intermediate"), "{reason}");
        }

        /// Positive control for the test above: the same history with the artifact anchored at the
        /// terminal occurrence is accepted. Without it the negative oracle cannot tell a targeted
        /// terminal-state check from a verifier that rejects every metadata-anchored artifact.
        ///
        /// Caught mutation: make the `PermissionExpectation::Metadata` arm of
        /// `artifact_correspondence` return an error for every such anchor. The negative oracle still
        /// passes and this control fails.
        #[test]
        fn an_artifact_anchored_to_the_terminal_metadata_state_is_accepted() {
            let candidate = creation_candidate(
                &[(4, 0o644, 0o600), (5, 0o600, 0o640)],
                Some((vec![4, 5], 0o640)),
                Some((5, 0o640)),
            );
            assert_eq!(
                admit_permission_manifest(&candidate),
                Ok(()),
                "the same history with its terminal artifact state must be admitted"
            );
        }
    }
}
