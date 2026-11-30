//! A bounded, versioned batch interface for the persistent session.
//!
//! One process, one open cache, many requests. The point is to stop paying process startup, SQLite
//! open and the schema check per command; everything that decides whether a record may be served
//! stays per request.
//!
//! The format describes argument vectors only. It contains no code, no shell syntax and no
//! environment overrides: the batch process environment is the environment of every request, which
//! keeps environment identity exactly as it is for a single `tracejit run`.
//!
//! Bounds are refused, not truncated: an unknown version, too many requests or an over-long
//! command fails the whole batch before anything runs.

use anyhow::{bail, Context, Result};
use clap::ValueEnum;
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::time::Instant;
use tracejit_cache::Cache;
use tracejit_core::{Admission, Contract, ReuseMode, RunOptions, Session};

use crate::{AdmissionArg, ContractArg, ObservationModelArg, ReuseModeArg};

pub const BATCH_VERSION: u64 = 1;
/// A batch is a local convenience, not a job queue. The bound keeps a mistaken glob from turning
/// one invocation into an unbounded run.
pub const MAX_REQUESTS: usize = 4096;
pub const MAX_MANIFEST_BYTES: usize = 8 * 1024 * 1024;
pub const MAX_ARGUMENTS: usize = 4096;

#[derive(Debug, Deserialize)]
struct Manifest {
    version: u64,
    #[serde(default)]
    reuse: Option<String>,
    #[serde(default)]
    admission: Option<String>,
    #[serde(default)]
    observation_model: Option<String>,
    #[serde(default)]
    contract: Option<String>,
    #[serde(default)]
    enforce: bool,
    requests: Vec<Request>,
}

#[derive(Debug, Deserialize)]
struct Request {
    command: Vec<String>,
    /// Working directory for this request. Sequential execution makes this safe without a
    /// per-request process; it is restored after every request, including on failure.
    #[serde(default)]
    cwd: Option<PathBuf>,
    #[serde(default)]
    reuse: Option<String>,
    #[serde(default)]
    admission: Option<String>,
    #[serde(default)]
    observation_model: Option<String>,
    #[serde(default)]
    contract: Option<String>,
    #[serde(default)]
    enforce: Option<bool>,
}

/// Defaults supplied on the command line, which override the manifest's batch section.
#[derive(Clone, Debug, Default)]
pub struct BatchDefaults {
    pub reuse: Option<ReuseMode>,
    pub admission: Option<Admission>,
    pub observation_model: Option<tracejit_cache::ObservationModel>,
    pub contract: Option<Contract>,
    pub enforce: bool,
}

#[derive(Debug, Serialize)]
struct Outcome {
    index: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    error: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    kind: Option<&'static str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    cache_decision: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    decision_reason: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    classification: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    exit_code: Option<i32>,
    runtime_ns: u128,
    wall_ns: u128,
    stdout_bytes: usize,
    stderr_bytes: usize,
    stdout_blake3: String,
    stderr_blake3: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    stdout_path: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    stderr_path: Option<String>,
}

#[derive(Debug, Serialize)]
struct Document {
    version: u64,
    cache_root: String,
    session_open_ns: u64,
    total_wall_ns: u128,
    requests: Vec<Outcome>,
    /// Sum of the per-request runtimes as the core reported them, and the wall time of the whole
    /// batch including the one open.
    executed: usize,
    reused: usize,
    skipped: usize,
    errors: usize,
}

fn digest(bytes: &[u8]) -> String {
    blake3::hash(bytes).to_hex().to_string()
}

fn parse_reuse(text: Option<&str>) -> Result<Option<ReuseMode>> {
    match text {
        None => Ok(None),
        Some(value) => ReuseModeArg::from_str(value, true)
            .map(|parsed| Some(parsed.into()))
            .map_err(|error| anyhow::anyhow!("unknown reuse mode: {error}")),
    }
}

fn parse_admission(text: Option<&str>) -> Result<Option<Admission>> {
    match text {
        None => Ok(None),
        Some(value) => AdmissionArg::from_str(value, true)
            .map(|parsed| Some(parsed.into()))
            .map_err(|error| anyhow::anyhow!("unknown admission policy: {error}")),
    }
}

fn parse_observation_model(text: Option<&str>) -> Result<Option<tracejit_cache::ObservationModel>> {
    match text {
        None => Ok(None),
        Some(value) => ObservationModelArg::from_str(value, true)
            .map(|parsed| Some(parsed.into()))
            .map_err(|error| anyhow::anyhow!("unknown observation model: {error}")),
    }
}

fn parse_contract(text: Option<&str>) -> Result<Option<Contract>> {
    match text {
        None => Ok(None),
        Some(value) => ContractArg::from_str(value, true)
            .map(|parsed| Some(parsed.into()))
            .map_err(|error| anyhow::anyhow!("unknown contract: {error}")),
    }
}

fn validate(request: &Request, index: usize) -> Result<()> {
    if request.command.is_empty() {
        bail!("request {index}: command is empty");
    }
    if request.command.len() > MAX_ARGUMENTS {
        bail!(
            "request {index}: {} arguments exceeds the bound of {MAX_ARGUMENTS}",
            request.command.len()
        );
    }
    if let Some(argument) = request
        .command
        .iter()
        .find(|argument| argument.contains('\0'))
    {
        bail!(
            "request {index}: argument contains a NUL byte: {:?}",
            argument.replace('\0', "\\0")
        );
    }
    Ok(())
}

/// Execute a batch manifest. Returns the batch's own exit status: 0 when every request ran (even
/// if a child returned a non-zero status, which is reported per request), 1 when any request could
/// not be run at all.
pub fn run_batch(manifest: &Path, defaults: &BatchDefaults, out_dir: Option<&Path>) -> Result<i32> {
    let bytes = std::fs::read(manifest)
        .with_context(|| format!("cannot read batch manifest {}", manifest.display()))?;
    if bytes.len() > MAX_MANIFEST_BYTES {
        bail!(
            "batch manifest is {} bytes; the bound is {MAX_MANIFEST_BYTES}",
            bytes.len()
        );
    }
    let manifest: Manifest =
        serde_json::from_slice(&bytes).context("batch manifest is not valid JSON")?;
    if manifest.version != BATCH_VERSION {
        bail!(
            "batch manifest version {} is not supported (this build understands {BATCH_VERSION})",
            manifest.version
        );
    }
    if manifest.requests.len() > MAX_REQUESTS {
        bail!(
            "batch declares {} requests; the bound is {MAX_REQUESTS}",
            manifest.requests.len()
        );
    }
    for (index, request) in manifest.requests.iter().enumerate() {
        validate(request, index)?;
    }

    // Resolving every policy before the first execution keeps a malformed later request from
    // producing a half-run batch with no report.
    let manifest_reuse = parse_reuse(manifest.reuse.as_deref())?;
    let manifest_admission = parse_admission(manifest.admission.as_deref())?;
    let manifest_observation = parse_observation_model(manifest.observation_model.as_deref())?;
    let manifest_contract = parse_contract(manifest.contract.as_deref())?;
    let mut overrides = Vec::with_capacity(manifest.requests.len());
    for (index, request) in manifest.requests.iter().enumerate() {
        // Parse errors are reported, not silently replaced by a default.
        let reuse = match parse_reuse(request.reuse.as_deref()) {
            Ok(value) => defaults.reuse.or(value).or(manifest_reuse),
            Err(error) => bail!("request {index}: {error}"),
        };
        let admission = match parse_admission(request.admission.as_deref()) {
            Ok(value) => defaults.admission.or(value).or(manifest_admission),
            Err(error) => bail!("request {index}: {error}"),
        };
        let observation = match parse_observation_model(request.observation_model.as_deref()) {
            Ok(value) => defaults
                .observation_model
                .or(value)
                .or(manifest_observation),
            Err(error) => bail!("request {index}: {error}"),
        };
        let contract = match parse_contract(request.contract.as_deref()) {
            Ok(value) => defaults.contract.or(value).or(manifest_contract),
            Err(error) => bail!("request {index}: {error}"),
        };
        let enforce = defaults.enforce || request.enforce.unwrap_or(manifest.enforce);
        overrides.push((reuse, admission, observation, contract, enforce));
    }

    if let Some(directory) = out_dir {
        std::fs::create_dir_all(directory)
            .with_context(|| format!("cannot create {}", directory.display()))?;
    }

    let started = Instant::now();
    let mut session = Session::open(Cache::default_root())?;
    let mut outcomes = Vec::with_capacity(manifest.requests.len());
    let mut executed = 0;
    let mut reused = 0;
    let mut skipped = 0;
    let mut errors = 0;

    for (index, request) in manifest.requests.iter().enumerate() {
        let (reuse, admission, observation, contract, enforce) = overrides[index];
        let outcome = run_one(
            &mut session,
            request,
            index,
            reuse,
            admission,
            observation,
            contract,
            enforce,
            out_dir,
        );
        match outcome {
            Ok((outcome, decision)) => {
                match decision.as_deref() {
                    Some("Reused") => reused += 1,
                    Some("Executed") => executed += 1,
                    Some("Skipped") => skipped += 1,
                    _ => executed += 1,
                }
                outcomes.push(outcome);
            }
            Err(error) => {
                errors += 1;
                outcomes.push(Outcome {
                    index,
                    error: Some(format!("{error:#}")),
                    kind: None,
                    cache_decision: None,
                    decision_reason: None,
                    classification: None,
                    exit_code: None,
                    runtime_ns: 0,
                    wall_ns: 0,
                    stdout_bytes: 0,
                    stderr_bytes: 0,
                    stdout_blake3: digest(&[]),
                    stderr_blake3: digest(&[]),
                    stdout_path: None,
                    stderr_path: None,
                });
            }
        }
    }

    // Read after the loop: the open is lazy, so this is what the session actually paid, and zero
    // when every request ran natively.
    let open = session.open_timings();
    let document = Document {
        version: BATCH_VERSION,
        cache_root: Cache::default_root().display().to_string(),
        session_open_ns: open.prepare_ns + open.sqlite_open_ns + open.schema_ns,
        total_wall_ns: started.elapsed().as_nanos(),
        requests: outcomes,
        executed,
        reused,
        skipped,
        errors,
    };
    println!("{}", serde_json::to_string_pretty(&document)?);
    Ok(if errors == 0 { 0 } else { 1 })
}

#[allow(clippy::too_many_arguments)]
fn run_one(
    session: &mut Session,
    request: &Request,
    index: usize,
    reuse: Option<ReuseMode>,
    admission: Option<Admission>,
    observation: Option<tracejit_cache::ObservationModel>,
    contract: Option<Contract>,
    enforce: bool,
    out_dir: Option<&Path>,
) -> Result<(Outcome, Option<String>)> {
    let previous = std::env::current_dir().context("cannot read the current directory")?;
    if let Some(directory) = request.cwd.as_deref() {
        std::env::set_current_dir(directory)
            .with_context(|| format!("cannot enter {}", directory.display()))?;
    }
    // The policy is resolved from the request's own working directory, exactly as a single `run`
    // would resolve it, and restored before the next request.
    let resolved = crate::policy::resolve(crate::policy::CliOverrides {
        reuse: reuse.or(Some(ReuseMode::Native)),
        observation_model: observation,
        admission,
        contract,
        enforce,
    });
    let result = resolved.and_then(|policy| {
        let options = RunOptions {
            command: request
                .command
                .iter()
                .map(std::ffi::OsString::from)
                .collect::<Vec<_>>(),
            guard_mode: tracejit_guards::GuardMode::Strict,
            enforce: policy.enforce,
            cache_root: Cache::default_root(),
            contract: policy.contract,
            admission: policy.admission,
            observation_model: policy.observation_model,
            reuse: policy.reuse,
            policy_digest: policy.digest,
        };
        let started = Instant::now();
        let report = session.run(options)?;
        Ok::<_, anyhow::Error>((report, started.elapsed().as_nanos()))
    });
    let restore = std::env::set_current_dir(&previous)
        .with_context(|| format!("cannot restore {}", previous.display()));
    let (report, wall_ns) = result?;
    restore?;

    let mut stdout_path = None;
    let mut stderr_path = None;
    if let Some(directory) = out_dir {
        let out = directory.join(format!("{index}.stdout"));
        let err = directory.join(format!("{index}.stderr"));
        std::fs::write(&out, &report.stdout)
            .with_context(|| format!("cannot write {}", out.display()))?;
        std::fs::write(&err, &report.stderr)
            .with_context(|| format!("cannot write {}", err.display()))?;
        stdout_path = Some(out.display().to_string());
        stderr_path = Some(err.display().to_string());
    }

    let decision = report.cache_decision.map(|value| format!("{value:?}"));
    let outcome = Outcome {
        index,
        error: None,
        kind: Some(match report.kind {
            tracejit_core::RunKind::Executed => "Executed",
            tracejit_core::RunKind::Reused => "Reused",
        }),
        cache_decision: decision.clone(),
        decision_reason: report.decision_reason.clone(),
        classification: Some(report.classification.to_string()),
        exit_code: Some(report.exit_code),
        runtime_ns: report.runtime_ns,
        wall_ns,
        stdout_bytes: report.stdout.len(),
        stderr_bytes: report.stderr.len(),
        stdout_blake3: digest(&report.stdout),
        stderr_blake3: digest(&report.stderr),
        stdout_path,
        stderr_path,
    };
    Ok((outcome, decision))
}
