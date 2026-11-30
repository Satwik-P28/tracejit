#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
//! Phase 7 contract and admission regressions, exercised through the real binary.
//!
//! These pin the three behaviours Phase 7 changed:
//!
//! * a record carries a contract version, a tier and an observation model, and the report states
//!   them on every run;
//! * `--observation-model strict` never reuses, because nothing establishes that model;
//! * an economic admission policy may skip discovery for a workload it has classified as not
//!   worth tracing, and that bypass exposes no cached byte.

use serde_json::Value;
use std::path::{Path, PathBuf};
use std::process::Command;

fn tracejit() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

/// Marks every descriptor above stderr close-on-exec inside the forked child.
///
/// Without this, a descriptor the test process inherited from cargo or the terminal makes the
/// engine refuse reuse for a reason unrelated to the test. The sweep runs after `fork` in a
/// single-threaded child, so it cannot disturb another thread's descriptors.
fn without_inherited_descriptors(command: &mut Command) {
    unsafe {
        command.pre_exec(move || {
            let flagged = libc::syscall(
                libc::SYS_close_range,
                3_u32,
                u32::MAX,
                libc::CLOSE_RANGE_CLOEXEC,
            );
            if flagged != 0 {
                for fd in 3..1024 {
                    let flags = libc::fcntl(fd, libc::F_GETFD);
                    if flags >= 0 && flags & libc::FD_CLOEXEC == 0 {
                        libc::fcntl(fd, libc::F_SETFD, flags | libc::FD_CLOEXEC);
                    }
                }
            }
            Ok(())
        });
    }
}

use std::os::unix::process::CommandExt;

fn run(cache: &Path, cwd: &Path, extra: &[&str], command: &[&str]) -> Value {
    let mut process = Command::new(tracejit());
    process.env("TRACEJIT_CACHE_DIR", cache).current_dir(cwd);
    process.args(["run", "--json"]);
    // Replay is opt-in since Phase 8: every invocation that expects a record to be usable names
    // the contract it relies on, exactly as a user must.
    if !extra.contains(&"--reuse") {
        process.args(["--reuse", "conditional"]);
    }
    process.args(extra);
    process.arg("--");
    process.args(command);
    without_inherited_descriptors(&mut process);
    let output = process.output().expect("tracejit runs");
    assert!(
        output.status.success(),
        "tracejit failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    serde_json::from_slice(&output.stdout).unwrap_or_else(|error| {
        panic!(
            "report is not JSON ({error}): {}",
            String::from_utf8_lossy(&output.stdout)
        )
    })
}

fn stdout_of(report: &Value) -> Vec<u8> {
    report["stdout_bytes"]
        .as_array()
        .expect("stdout_bytes array")
        .iter()
        .map(|value| value.as_u64().expect("byte") as u8)
        .collect()
}

#[test]
fn every_report_states_its_contract_tier_and_observation_model() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    let report = run(&cache, directory.path(), &[], &["/bin/true"]);
    assert_eq!(report["contract_tier"], "T1", "{report}");
    assert_eq!(report["observation_model"], "syscall-mediated", "{report}");
    assert_eq!(report["classification"], "Guarded", "{report}");
}

#[test]
fn a_negative_admission_bypass_repeats_native_output_without_reusing() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    let command = ["/bin/sh", "-c", "echo phase7-negative"];
    let native = Command::new(command[0])
        .args(&command[1..])
        .output()
        .unwrap()
        .stdout;

    // The first run measures, the second decides, the third bypasses.
    let first = run(&cache, directory.path(), &["--admission", "auto"], &command);
    let second = run(&cache, directory.path(), &["--admission", "auto"], &command);
    assert_ne!(first["cache_decision"], "Reused", "{first}");
    assert_ne!(second["cache_decision"], "Reused", "{second}");

    let third = run(&cache, directory.path(), &["--admission", "auto"], &command);
    assert_eq!(third["cache_decision"], "Skipped", "{third}");
    let reason = third["decision_reason"].as_str().unwrap_or_default();
    assert!(
        reason.contains("negative admission"),
        "the third run must take the recorded bypass, got {reason:?} in {third}"
    );
    assert_eq!(
        stdout_of(&third),
        native,
        "a bypass must reproduce the native output exactly"
    );
    assert!(
        cache.join("negative-admission.bin").exists(),
        "the bypass decision must be persisted"
    );
}

#[test]
fn strict_observation_model_never_reuses() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    for _ in 0..3 {
        let report = run(
            &cache,
            directory.path(),
            &["--reuse", "discover", "--observation-model", "strict"],
            &["/bin/true"],
        );
        assert_ne!(
            report["cache_decision"], "Reused",
            "strict mode must never reuse: {report}"
        );
    }
    // And a mode that would replay cannot be combined with a model it cannot establish: the
    // contradiction is refused before anything runs instead of being silently resolved.
    let mut process = Command::new(tracejit());
    process
        .args([
            "run",
            "--reuse",
            "conditional",
            "--observation-model",
            "strict",
            "--",
            "/bin/true",
        ])
        .env("TRACEJIT_CACHE_DIR", &cache);
    without_inherited_descriptors(&mut process);
    let refused = process.output().unwrap();
    assert!(!refused.status.success(), "the combination must be refused");
    let message = String::from_utf8_lossy(&refused.stderr);
    assert!(
        message.contains("contradicts"),
        "the refusal must name the contradiction, got {message:?}"
    );
}

#[test]
fn the_negative_store_cannot_preempt_a_reusable_record() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    // Build a reusable record under the policy that always traces.
    let first = run(&cache, directory.path(), &[], &["/bin/true"]);
    assert_eq!(first["cache_decision"], "Executed", "{first}");
    let second = run(&cache, directory.path(), &[], &["/bin/true"]);
    assert_eq!(second["cache_decision"], "Reused", "{second}");

    // An economic policy must still serve the reusable record, not bypass it.
    let third = run(
        &cache,
        directory.path(),
        &["--admission", "auto"],
        &["/bin/true"],
    );
    assert_eq!(third["cache_decision"], "Reused", "{third}");
}

#[test]
fn a_legacy_record_without_a_contract_tier_is_not_decodable() {
    // The schema migration deletes old rows, and the required fields make a transplanted or
    // hand-written record undecodable: the reuse path skips it instead of guessing a guarantee.
    let legacy = serde_json::json!({
        "id": "legacy",
        "lookup_key": blake3_hex(b"key"),
        "command": ["true"],
        "executable": "/bin/true",
        "identity": {
            "executable_hash": blake3_hex(b"bin"),
            "argv": ["true"],
            "cwd": "/tmp",
            "environment": {},
            "input_dependencies": [],
            "runtime_identity": {
                "os": "linux", "architecture": "x86_64", "kernel_release": "6",
                "kernel_version": "6", "hostname": "host", "domain_name": "",
                "uid": 0, "euid": 0, "gid": 0, "egid": 0,
                "stack_limit_soft": 0, "stack_limit_hard": 0,
                "nofile_limit_soft": 0, "nofile_limit_hard": 0,
                "as_limit_soft": 0, "as_limit_hard": 0,
                "rss_limit_soft": 0, "rss_limit_hard": 0,
                "stdin": {"target": "/dev/null", "fingerprint": null}
            }
        },
        "classification": "Guarded",
        "classification_reasons": [],
        "effects": [],
        "contract": null,
        "guards": [],
        "outputs": [],
        "stdout": blake3_hex(b""),
        "stderr": blake3_hex(b""),
        "exit_code": 0,
        "baseline_runtime_ns": 1,
        "last_decision": {
            "decision": "Reused",
            "reason": "legacy",
            "guard_failure": null,
            "decided_unix_ms": 0
        }
    });
    let text = serde_json::to_vec(&legacy).unwrap();
    assert!(
        serde_json::from_slice::<tracejit_cache::StoredExecution>(&text).is_err(),
        "a record without contract_version, contract_tier and observation_model must not decode"
    );
}

fn blake3_hex(bytes: &[u8]) -> String {
    blake3::hash(bytes).to_hex().to_string()
}
