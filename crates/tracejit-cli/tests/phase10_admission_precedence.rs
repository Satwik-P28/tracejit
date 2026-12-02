#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
//! Admission precedence, pinned rather than incidental.
//!
//! The corrective default is `never`. Three things must hold around it:
//!
//! 1. an explicit flag always wins, in both directions, so an environment variable cannot silently
//!    make an invocation stricter or looser than the caller asked for;
//! 2. the environment variable is only a way to state the same policy when no flag is present;
//! 3. an unparseable value fails closed: the invocation is refused, not run with a fallback.
//!
//! The last test is the one a corrective release must not lose: in the default mode the child's
//! streams and exit status are exactly what native execution produces.

use serde_json::Value;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

mod support;

fn tracejit() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

fn invoke(cache: &Path, args: &[&str], admission_env: Option<&str>) -> Output {
    let mut command = support::isolated(Command::new(tracejit()));
    command
        .args(["run", "--json"])
        .args(args)
        .env("TRACEJIT_CACHE_DIR", cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0");
    match admission_env {
        Some(value) => command.env("TRACEJIT_ADMISSION", value),
        None => command.env_remove("TRACEJIT_ADMISSION"),
    };
    command.output().expect("tracejit runs")
}

fn report(output: &Output) -> Value {
    serde_json::from_slice(&output.stdout).unwrap_or_else(|_| {
        panic!(
            "no JSON report (status {:?}): {}",
            output.status.code(),
            String::from_utf8_lossy(&output.stderr)
        )
    })
}

fn decision(cache: &Path, args: &[&str], admission_env: Option<&str>) -> String {
    let output = invoke(cache, args, admission_env);
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    report(&output)["cache_decision"]
        .as_str()
        .unwrap()
        .to_string()
}

#[test]
fn an_explicit_flag_beats_the_environment_in_both_directions() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    assert_eq!(
        decision(
            &cache,
            &["--admission", "always", "--", "/bin/true"],
            Some("never")
        ),
        "Executed"
    );
    assert_eq!(
        decision(
            &cache,
            &["--admission", "always", "--", "/bin/true"],
            Some("never")
        ),
        "Reused"
    );

    let strict = directory.path().join("cache-strict");
    assert_eq!(
        decision(
            &strict,
            &["--admission", "never", "--", "/bin/true"],
            Some("always")
        ),
        "Skipped"
    );
    assert_eq!(
        decision(
            &strict,
            &["--admission", "never", "--", "/bin/true"],
            Some("always")
        ),
        "Skipped"
    );
}

#[test]
fn the_environment_supplies_the_policy_when_no_flag_is_present() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    assert_eq!(
        decision(&cache, &["--", "/bin/true"], Some("always")),
        "Executed"
    );
    assert_eq!(
        decision(&cache, &["--", "/bin/true"], Some("always")),
        "Reused"
    );

    let fresh = directory.path().join("cache-fresh");
    assert_eq!(decision(&fresh, &["--", "/bin/true"], None), "Skipped");
}

#[test]
fn an_unparseable_environment_value_fails_closed() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    let marker = directory.path().join("ran");
    let output = invoke(
        &cache,
        &[
            "--",
            "/bin/sh",
            "-c",
            &format!("touch {}", marker.display()),
        ],
        Some("sometimes"),
    );
    assert!(
        !output.status.success(),
        "an unknown policy value must be refused, not defaulted"
    );
    assert!(
        !marker.exists(),
        "a refused policy must not execute the command"
    );
}

#[test]
fn the_default_mode_preserves_streams_and_exit_status() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    let output = invoke(
        &cache,
        &["--", "/bin/sh", "-c", "printf out; printf err >&2; exit 3"],
        None,
    );
    let report = report(&output);
    assert_eq!(report["cache_decision"], "Skipped");
    assert_eq!(report["exit_code"], 3);
    let stdout: Vec<u8> = report["stdout_bytes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|value| value.as_u64().unwrap() as u8)
        .collect();
    let stderr: Vec<u8> = report["stderr_bytes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|value| value.as_u64().unwrap() as u8)
        .collect();
    assert_eq!(stdout, b"out");
    assert_eq!(stderr, b"err");
    assert_eq!(output.status.code(), Some(3));
}
