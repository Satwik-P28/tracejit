#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
//! The persistent session: one process, one open cache, many requests.
//!
//! These tests pin the observable contract rather than the speed:
//!
//! * a batch opens the cache once and still returns one result per request;
//! * the reuse decision is per request, so the first execution is a miss and the next ones hit;
//! * the default is still native, so a batch with no policy flags records nothing;
//! * an unsupported manifest version and an over-long request are refused before anything runs;
//! * a child's exit status and captured streams survive the session path.

use serde_json::Value;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

fn tracejit() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

fn batch(cache: &Path, manifest: &Path, extra: &[&str]) -> Output {
    let mut command = Command::new(tracejit());
    command
        .args(["batch"])
        .arg(manifest)
        .args(extra)
        .env("TRACEJIT_CACHE_DIR", cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0");
    command.output().expect("tracejit batch runs")
}

fn write_manifest(path: &Path, version: u64, requests: &Value, extra: Value) {
    let mut document = serde_json::json!({
        "version": version,
        "requests": requests,
    });
    if let (Some(target), Some(source)) = (document.as_object_mut(), extra.as_object()) {
        for (key, value) in source {
            target.insert(key.clone(), value.clone());
        }
    }
    std::fs::write(path, serde_json::to_vec_pretty(&document).unwrap()).unwrap();
}

#[test]
fn one_session_serves_repeated_requests_through_one_cache() {
    let scratch = tempfile::tempdir().unwrap();
    let cache = scratch.path().join("cache");
    let manifest = scratch.path().join("batch.json");
    let requests = serde_json::json!([
        {"command": ["/bin/true"]},
        {"command": ["/bin/true"]},
        {"command": ["/bin/true"]},
    ]);
    write_manifest(&manifest, 1, &requests, serde_json::json!({}));

    let output = batch(
        &cache,
        &manifest,
        &["--reuse", "conditional", "--admission", "always"],
    );
    assert!(
        output.status.success(),
        "batch failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    let report: Value = serde_json::from_slice(&output.stdout).expect("JSON report");
    assert_eq!(report["version"], 1);
    let outcomes = report["requests"].as_array().unwrap();
    assert_eq!(outcomes.len(), 3);
    let decisions: Vec<&str> = outcomes
        .iter()
        .map(|outcome| outcome["cache_decision"].as_str().unwrap())
        .collect();
    assert_eq!(decisions, vec!["Executed", "Reused", "Reused"]);
    for outcome in outcomes {
        assert_eq!(outcome["exit_code"], 0, "{outcome}");
        assert!(outcome["error"].is_null(), "{outcome}");
        assert!(outcome["runtime_ns"].as_u64().is_some());
    }
    assert_eq!(report["reused"], 2, "{report}");
    // The one-time open is reported, not hidden.
    assert!(report["session_open_ns"].as_u64().is_some());
}

#[test]
fn a_batch_defaults_to_native_and_touches_no_record() {
    let scratch = tempfile::tempdir().unwrap();
    let cache = scratch.path().join("cache");
    let manifest = scratch.path().join("batch.json");
    write_manifest(
        &manifest,
        1,
        &serde_json::json!([{"command": ["/bin/true"]}, {"command": ["/bin/true"]}]),
        serde_json::json!({}),
    );
    let output = batch(&cache, &manifest, &[]);
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let report: Value = serde_json::from_slice(&output.stdout).unwrap();
    for outcome in report["requests"].as_array().unwrap() {
        assert_eq!(outcome["cache_decision"], "Skipped", "{outcome}");
        assert_ne!(outcome["cache_decision"], "Reused");
    }
    assert!(
        !cache.exists(),
        "the native default must not create a cache directory"
    );
}

#[test]
fn a_child_failure_is_reported_per_request_without_ending_the_batch() {
    let scratch = tempfile::tempdir().unwrap();
    let cache = scratch.path().join("cache");
    let manifest = scratch.path().join("batch.json");
    write_manifest(
        &manifest,
        1,
        &serde_json::json!([
            {"command": ["/bin/sh", "-c", "printf out; printf err >&2; exit 7"]},
            {"command": ["/bin/true"]},
        ]),
        serde_json::json!({}),
    );
    let output = batch(
        &cache,
        &manifest,
        &["--reuse", "conditional", "--admission", "always"],
    );
    assert!(
        output.status.success(),
        "a child's non-zero status belongs in the report, not the batch status: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    let report: Value = serde_json::from_slice(&output.stdout).unwrap();
    let outcomes = report["requests"].as_array().unwrap();
    assert_eq!(outcomes[0]["exit_code"], 7, "{}", outcomes[0]);
    assert_eq!(outcomes[0]["stdout_bytes"], 3);
    assert_eq!(outcomes[0]["stderr_bytes"], 3);
    assert_eq!(outcomes[1]["exit_code"], 0);
}

#[test]
fn an_unsupported_manifest_version_is_refused_before_anything_runs() {
    let scratch = tempfile::tempdir().unwrap();
    let cache = scratch.path().join("cache");
    let manifest = scratch.path().join("batch.json");
    let marker = scratch.path().join("ran");
    write_manifest(
        &manifest,
        99,
        &serde_json::json!([
            {"command": ["/bin/sh", "-c", format!("touch {}", marker.display())]}
        ]),
        serde_json::json!({}),
    );
    let output = batch(&cache, &manifest, &[]);
    assert!(!output.status.success());
    assert!(
        !marker.exists(),
        "a refused manifest must not execute any request"
    );
    assert!(
        String::from_utf8_lossy(&output.stderr).contains("version"),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
}

#[test]
fn an_empty_command_is_refused_before_anything_runs() {
    let scratch = tempfile::tempdir().unwrap();
    let cache = scratch.path().join("cache");
    let manifest = scratch.path().join("batch.json");
    let marker = scratch.path().join("ran");
    write_manifest(
        &manifest,
        1,
        &serde_json::json!([
            {"command": ["/bin/sh", "-c", format!("touch {}", marker.display())]},
            {"command": []},
        ]),
        serde_json::json!({}),
    );
    let output = batch(&cache, &manifest, &[]);
    assert!(!output.status.success());
    assert!(!marker.exists(), "validation must precede execution");
}
