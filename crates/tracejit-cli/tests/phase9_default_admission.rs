#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
//! Corrective regression: an ordinary invocation must not admit a trace.
//!
//! v0.3.0-beta.1 defaulted `--admission` to `always`, so a command whose nondeterministic inputs
//! the tracer cannot observe (`RDTSC`, `AT_RANDOM`, an observed code address) could be replayed
//! with the first run's bytes. This test pins the corrective default: without an explicit
//! `--admission`, nothing is traced and nothing can be reused. The opt-in path is exercised too, so
//! the fix cannot be "reuse is broken".

use serde_json::Value;
use std::path::{Path, PathBuf};
use std::process::Command;

mod support;

fn tracejit() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

fn run(cache: &Path, extra: &[&str]) -> Value {
    let output = support::isolated(Command::new(tracejit()))
        .args(["run", "--json"])
        .args(extra)
        .args(["--", "/bin/true"])
        .env("TRACEJIT_CACHE_DIR", cache)
        .output()
        .expect("tracejit runs");
    assert!(
        output.status.success(),
        "tracejit failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    serde_json::from_slice(&output.stdout).expect("JSON report")
}

#[test]
fn the_default_admission_policy_never_reuses() {
    let root = std::env::temp_dir().join(format!("tracejit-phase9-default-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&root);
    let first = run(&root, &[]);
    let second = run(&root, &[]);
    assert_eq!(first["cache_decision"], "Skipped", "{first}");
    assert_eq!(second["cache_decision"], "Skipped", "{second}");
    assert_eq!(second["exit_code"], 0, "{second}");
}

#[test]
fn reuse_is_still_reachable_when_the_caller_opts_in() {
    let root = std::env::temp_dir().join(format!("tracejit-phase9-optin-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&root);
    let first = run(&root, &["--admission", "always"]);
    let second = run(&root, &["--admission", "always"]);
    assert_eq!(first["cache_decision"], "Executed", "{first}");
    assert_eq!(
        second["cache_decision"], "Reused",
        "the opt-in path must still work: {second}"
    );
}
