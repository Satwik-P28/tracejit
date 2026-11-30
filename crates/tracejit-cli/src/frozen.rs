//! A frozen-input contract: the smallest defensible "discovery to contract" step.
//!
//! A discovery run tells us which files a command read and wrote, but a record in a cache is not a
//! declaration a person can review. This module writes the reviewable artifact instead: a versioned
//! JSON file that names the executable, the exact argument vector, and every input the caller
//! vouches for, each with its content digest, size and mode. `tracejit run --frozen <file>` refuses
//! to run under reuse unless every declared identity still matches the filesystem at that moment.
//!
//! What this is *not*: a proof of determinism. Every property in the file is either observed once
//! (the digests) or declared by the caller (that the list of inputs is complete). The contract
//! records that distinction explicitly so no report can imply more than it establishes.

use anyhow::{bail, Context, Result};
use serde::{Deserialize, Serialize};
use std::io::Cursor;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

pub const CONTRACT_VERSION: u32 = 1;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct FileIdentity {
    pub path: String,
    pub sha256: String,
    pub size: u64,
    pub mode: u32,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct FrozenContract {
    /// Bumped whenever the meaning of a field changes; an unknown version is refused.
    pub version: u32,
    /// The complete argument vector, program first, exactly as it will be executed.
    pub argv: Vec<String>,
    /// The program as resolved at freeze time: a symlink target may differ later.
    pub executable: FileIdentity,
    /// Every input the caller declares; nothing outside this list is verified.
    pub inputs: Vec<FileIdentity>,
    /// Paths the command is expected to produce. Informational: restoration still goes through the
    /// engine's own guards and output checks.
    pub outputs: Vec<String>,
    /// What the caller asserted. Never phrased as something the tool proved.
    pub assumptions: Vec<String>,
    /// Conditions under which this contract does not apply.
    pub unsupported_conditions: Vec<String>,
    /// Digest of the contract body (all fields above), so a hand-edited contract is visible.
    pub digest: String,
}

impl FrozenContract {
    pub fn digest_of(body: &FrozenContract) -> String {
        let mut canonical = body.clone();
        canonical.digest = String::new();
        let encoded = serde_json::to_vec(&canonical).unwrap_or_default();
        hex(&tracejit_guards::hash_reader(Cursor::new(encoded))
            .map(|digest| *digest.as_bytes())
            .unwrap_or([0_u8; 32]))
    }
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn identity(path: &Path) -> Result<FileIdentity> {
    let metadata =
        std::fs::metadata(path).with_context(|| format!("cannot stat {}", path.display()))?;
    if !metadata.is_file() {
        bail!("{} is not a regular file", path.display());
    }
    let digest = tracejit_guards::hash_file(path)
        .map_err(|error| anyhow::anyhow!("cannot hash {}: {error}", path.display()))?;
    Ok(FileIdentity {
        path: path.display().to_string(),
        sha256: hex(digest.as_bytes()),
        size: metadata.len(),
        mode: metadata.mode() & 0o7777,
    })
}

fn resolve_program(program: &str) -> Result<PathBuf> {
    if program.contains('/') {
        return Ok(PathBuf::from(program));
    }
    if let Some(path) = std::env::var_os("PATH") {
        for directory in std::env::split_paths(&path) {
            let candidate = directory.join(program);
            if candidate.is_file() {
                return Ok(candidate);
            }
        }
    }
    bail!("cannot resolve {program} on PATH")
}

/// Freeze the current state of the declared inputs into a candidate contract. The caller supplies
/// the argument vector, the inputs and the expected outputs; nothing is inferred.
pub fn freeze(
    command: &[String],
    inputs: &[PathBuf],
    outputs: &[String],
) -> Result<FrozenContract> {
    let program = command
        .first()
        .context("a frozen contract needs a command")?;
    let executable = identity(&resolve_program(program)?)?;
    let mut declared = Vec::with_capacity(inputs.len());
    for path in inputs {
        declared.push(identity(path)?);
    }
    declared.sort_by(|left, right| left.path.cmp(&right.path));
    let mut body = FrozenContract {
        version: CONTRACT_VERSION,
        argv: command.to_vec(),
        executable,
        inputs: declared,
        outputs: outputs.to_vec(),
        assumptions: vec![
            "the caller declared this input list complete".to_string(),
            "the command does not depend on an input the tracer cannot observe".to_string(),
        ],
        unsupported_conditions: vec![
            "any input not listed here is unverified, including files created later".to_string(),
            "an input whose path is a different file with identical bytes is accepted".to_string(),
            "wall-clock time, the timestamp counter, randomness and addresses are not verified"
                .to_string(),
        ],
        digest: String::new(),
    };
    body.digest = FrozenContract::digest_of(&body);
    Ok(body)
}

pub fn load(path: &Path) -> Result<FrozenContract> {
    let bytes =
        std::fs::read(path).with_context(|| format!("cannot read contract {}", path.display()))?;
    let contract: FrozenContract =
        serde_json::from_slice(&bytes).context("contract is not valid JSON")?;
    if contract.version != CONTRACT_VERSION {
        bail!(
            "contract version {} is not supported (this build understands {CONTRACT_VERSION})",
            contract.version
        );
    }
    let expected = FrozenContract::digest_of(&contract);
    if contract.digest != expected {
        bail!("contract digest does not match its body; the file was edited");
    }
    Ok(contract)
}

/// The contract digest as the 32 bytes the core's policy digest expects.
pub fn digest_bytes(hex_digest: &str) -> Option<[u8; 32]> {
    if hex_digest.len() != 64 {
        return None;
    }
    let mut bytes = [0_u8; 32];
    for (index, chunk) in hex_digest.as_bytes().chunks(2).enumerate() {
        bytes[index] = u8::from_str_radix(std::str::from_utf8(chunk).ok()?, 16).ok()?;
    }
    Some(bytes)
}

/// Every declared identity that no longer matches the filesystem, as human-readable differences.
/// An empty vector means the contract still applies.
pub fn differences(contract: &FrozenContract) -> Vec<String> {
    let mut found = Vec::new();
    compare(&contract.executable, "executable", &mut found);
    for input in &contract.inputs {
        compare(input, "input", &mut found);
    }
    found
}

fn compare(expected: &FileIdentity, kind: &str, found: &mut Vec<String>) {
    match identity(Path::new(&expected.path)) {
        Ok(actual) => {
            if actual.sha256 != expected.sha256 {
                found.push(format!("{kind} {}: content changed", expected.path));
            } else if actual.size != expected.size {
                found.push(format!("{kind} {}: size changed", expected.path));
            } else if actual.mode != expected.mode {
                found.push(format!("{kind} {}: mode changed", expected.path));
            }
        }
        Err(error) => found.push(format!("{kind} {}: {error}", expected.path)),
    }
}

/// Format differences for a person, one per line.
pub fn describe(differences: &[String]) -> String {
    differences
        .iter()
        .map(|difference| format!("  - {difference}"))
        .collect::<Vec<_>>()
        .join("\n")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let directory =
            std::env::temp_dir().join(format!("tracejit-frozen-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).unwrap();
        directory
    }

    #[test]
    fn a_frozen_contract_detects_content_and_mode_changes() {
        let directory = scratch("detect");
        let input = directory.join("input.txt");
        std::fs::write(&input, b"one").unwrap();
        let contract = freeze(
            &["/bin/cat".to_string(), input.display().to_string()],
            std::slice::from_ref(&input),
            &[],
        )
        .unwrap();
        assert!(differences(&contract).is_empty());

        std::fs::write(&input, b"two").unwrap();
        assert_eq!(differences(&contract).len(), 1);

        std::fs::write(&input, b"one").unwrap();
        std::fs::set_permissions(&input, std::os::unix::fs::PermissionsExt::from_mode(0o600))
            .unwrap();
        let mode_change = differences(&contract);
        assert_eq!(mode_change.len(), 1, "{mode_change:?}");
    }

    #[test]
    fn an_edited_contract_is_refused() {
        let directory = scratch("edited");
        let input = directory.join("input.txt");
        std::fs::write(&input, b"one").unwrap();
        let contract = freeze(
            &["/bin/cat".to_string(), input.display().to_string()],
            std::slice::from_ref(&input),
            &[],
        )
        .unwrap();
        let path = directory.join("contract.json");
        std::fs::write(&path, serde_json::to_vec_pretty(&contract).unwrap()).unwrap();
        assert!(load(&path).is_ok());

        let mut edited = contract.clone();
        edited.outputs.push("/tmp/extra".to_string());
        std::fs::write(&path, serde_json::to_vec_pretty(&edited).unwrap()).unwrap();
        assert!(
            load(&path).is_err(),
            "a body edit must invalidate the digest"
        );
    }

    #[test]
    fn an_unknown_version_is_refused() {
        let directory = scratch("version");
        let input = directory.join("input.txt");
        std::fs::write(&input, b"one").unwrap();
        let mut contract = freeze(
            &["/bin/cat".to_string(), input.display().to_string()],
            std::slice::from_ref(&input),
            &[],
        )
        .unwrap();
        contract.version = 99;
        contract.digest = FrozenContract::digest_of(&contract);
        let path = directory.join("contract.json");
        std::fs::write(&path, serde_json::to_vec_pretty(&contract).unwrap()).unwrap();
        assert!(load(&path).is_err());
    }
}
