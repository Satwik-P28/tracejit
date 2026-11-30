//! Project-level reuse policy.
//!
//! Replay is opt-in, so the CLI cannot default it on. Typing five flags on every invocation is not
//! a usable interface either, so a project may declare its policy once in `.tracejit.json`, found
//! by walking up from the working directory. The file is versioned, its path is reported, and its
//! digest joins the reuse identity — editing it cannot reach records written under the old policy.
//!
//! A configuration file is a statement of intent, not evidence. Nothing here verifies that the
//! declared assumptions are true; it only makes the choice explicit, reviewable and part of the
//! cache key.

use anyhow::{bail, Context, Result};
use std::path::{Path, PathBuf};
use tracejit_cache::ObservationModel;
use tracejit_core::{Admission, Contract, ReuseMode};

/// The file name searched for in the working directory and its ancestors.
pub const CONFIG_FILE: &str = ".tracejit.json";
/// Only this schema version is understood. An unknown version fails closed instead of being
/// partially interpreted.
pub const CONFIG_VERSION: u64 = 1;

#[derive(Clone, Debug)]
pub struct ResolvedPolicy {
    pub reuse: ReuseMode,
    pub observation_model: ObservationModel,
    pub admission: Admission,
    pub contract: Option<Contract>,
    pub enforce: bool,
    /// Path and digest of the configuration that supplied any of the above.
    pub config: Option<(PathBuf, [u8; 32])>,
    pub digest: Option<[u8; 32]>,
}

#[derive(Clone, Debug, Default)]
pub struct CliOverrides {
    pub reuse: Option<ReuseMode>,
    pub observation_model: Option<ObservationModel>,
    pub admission: Option<Admission>,
    pub contract: Option<Contract>,
    pub enforce: bool,
}

/// Resolve flags over the discovered configuration over the built-in defaults.
pub fn resolve(overrides: CliOverrides) -> Result<ResolvedPolicy> {
    let discovered = discover();
    let config = match &discovered {
        Some(found) => Some(parse(&found.path, &found.bytes)?),
        None => None,
    };
    let reuse = overrides
        .reuse
        .or_else(|| config.as_ref().and_then(|config| config.reuse))
        .unwrap_or(ReuseMode::Native);
    let observation_model = overrides
        .observation_model
        .or_else(|| config.as_ref().and_then(|config| config.observation_model))
        .unwrap_or(ObservationModel::SyscallMediated);
    let admission = overrides
        .admission
        .or_else(|| config.as_ref().and_then(|config| config.admission))
        .unwrap_or(Admission::Always);
    let contract = overrides
        .contract
        .or_else(|| config.as_ref().and_then(|config| config.contract));
    let enforce = overrides.enforce || config.as_ref().is_some_and(|config| config.enforce);

    // Contradictions are refused here, before any trace, rather than resolved silently.
    if matches!(reuse, ReuseMode::Audited) && contract.is_none() {
        bail!("audited reuse requires --contract <id> or a contract in {CONFIG_FILE}");
    }
    if matches!(reuse, ReuseMode::Enforced) && !enforce {
        bail!("enforced reuse requires --enforce or \"enforce\": true in {CONFIG_FILE}");
    }
    if reuse.may_replay() && matches!(observation_model, ObservationModel::Strict) {
        bail!(
            "reuse mode `{}` contradicts --observation-model strict, which never replays",
            reuse.id()
        );
    }

    let config = discovered.map(|found| {
        let value = digest(&found.bytes);
        (found.path, value)
    });
    Ok(ResolvedPolicy {
        reuse,
        observation_model,
        admission,
        contract,
        enforce,
        digest: config.as_ref().map(|(_, value)| *value),
        config,
    })
}

struct Discovered {
    path: PathBuf,
    bytes: Vec<u8>,
}

fn discover() -> Option<Discovered> {
    let cwd = std::env::current_dir().ok()?;
    for directory in cwd.ancestors() {
        let candidate = directory.join(CONFIG_FILE);
        if candidate.is_file() {
            let bytes = std::fs::read(&candidate).ok()?;
            return Some(Discovered {
                path: candidate,
                bytes,
            });
        }
    }
    None
}

struct ConfigValues {
    reuse: Option<ReuseMode>,
    observation_model: Option<ObservationModel>,
    admission: Option<Admission>,
    contract: Option<Contract>,
    enforce: bool,
}

fn parse(path: &Path, bytes: &[u8]) -> Result<ConfigValues> {
    let value: serde_json::Value = serde_json::from_slice(bytes)
        .with_context(|| format!("{} is not valid JSON", path.display()))?;
    let object = value
        .as_object()
        .with_context(|| format!("{} must be a JSON object", path.display()))?;
    let version = object
        .get("version")
        .and_then(serde_json::Value::as_u64)
        .with_context(|| format!("{} must declare an integer \"version\"", path.display()))?;
    if version != CONFIG_VERSION {
        bail!(
            "{} declares policy version {version}; this build understands {CONFIG_VERSION}",
            path.display()
        );
    }
    let text = |key: &str| -> Option<String> {
        object
            .get(key)
            .and_then(serde_json::Value::as_str)
            .map(str::to_owned)
    };
    let reuse = match text("reuse").as_deref() {
        None => None,
        Some("native") => Some(ReuseMode::Native),
        Some("discover") => Some(ReuseMode::Discover),
        Some("conditional") => Some(ReuseMode::Conditional),
        Some("audited") => Some(ReuseMode::Audited),
        Some("enforced") => Some(ReuseMode::Enforced),
        Some("empirical") => Some(ReuseMode::Empirical),
        Some(other) => bail!("{} declares unknown reuse mode {other:?}", path.display()),
    };
    let observation_model = match text("observation_model").as_deref() {
        None => None,
        Some("syscall-mediated") => Some(ObservationModel::SyscallMediated),
        Some("strict") => Some(ObservationModel::Strict),
        Some(other) => bail!(
            "{} declares unknown observation_model {other:?}",
            path.display()
        ),
    };
    let admission = match text("admission").as_deref() {
        None => None,
        Some("always") => Some(Admission::Always),
        Some("auto") => Some(Admission::Auto),
        Some("auto-v1") => Some(Admission::AutoLegacy),
        Some("never") => Some(Admission::Never),
        Some(other) => bail!("{} declares unknown admission {other:?}", path.display()),
    };
    let contract = match text("contract").as_deref() {
        None => None,
        Some(id) => Some(
            [Contract::AllocatorEntropyV1, Contract::CompilerRuntimeV1]
                .into_iter()
                .find(|contract| contract.id() == id)
                .with_context(|| format!("{} declares unknown contract {id:?}", path.display()))?,
        ),
    };
    let enforce = object
        .get("enforce")
        .and_then(serde_json::Value::as_bool)
        .unwrap_or(false);
    Ok(ConfigValues {
        reuse,
        observation_model,
        admission,
        contract,
        enforce,
    })
}

fn digest(bytes: &[u8]) -> [u8; 32] {
    let mut hasher = blake3::Hasher::new();
    hasher.update(b"tracejit.policy.v1");
    hasher.update(bytes);
    *hasher.finalize().as_bytes()
}
