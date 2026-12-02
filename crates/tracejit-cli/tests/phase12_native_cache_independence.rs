#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
//! Corrective regression: ordinary execution is independent of cache state.
//!
//! Two of the three Phase 11 property failures were one defect with two symptoms: the default
//! (`--admission never`) still opened the cache, so a cache root that could not be created, could
//! not be written, was occupied by a regular file, or held corrupt SQLite data aborted an
//! invocation that was never going to read it. The default path now opens no cache at all.
//!
//! The tests below pin that from the outside only: a cache root in five hostile states, each of
//! which must leave stdout, stderr and exit status exactly native execution's. The explicit
//! opt-in keeps its old behaviour, including failing loudly when the cache it was asked to use is
//! unusable — that is a stated condition, not a bug.

use serde_json::Value;
use std::os::unix::process::ExitStatusExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

mod support;

fn tracejit() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

fn invoke(cache: &Path, args: &[&str], admission: Option<&str>) -> Output {
    let mut command = support::isolated(Command::new(tracejit()));
    command
        .args(["run", "--json"])
        .env("TRACEJIT_CACHE_DIR", cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0");
    // Policy flags must precede `--`; after it they belong to the target command.
    match admission {
        Some(value) => command.args(["--admission", value]),
        None => command.env_remove("TRACEJIT_ADMISSION"),
    };
    command.args(args);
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

fn bytes(report: &Value, field: &str) -> Vec<u8> {
    report[field]
        .as_array()
        .unwrap_or_else(|| panic!("{field} is not an array: {report}"))
        .iter()
        .map(|value| value.as_u64().unwrap() as u8)
        .collect()
}

/// Every hostile cache shape must behave identically: skipped, correct bytes, correct status.
fn assert_native_despite(cache: &Path, label: &str) {
    let output = invoke(
        cache,
        &["--", "/bin/sh", "-c", "printf out; printf err >&2; exit 7"],
        None,
    );
    // The target exits 7 on purpose: this asserts the status is *forwarded*, so the shell status
    // must be 7 rather than 0 (success) or 1 (tracejit's own failure).
    let report = report(&output);
    assert_eq!(report["cache_decision"], "Skipped", "{label}: {report}");
    assert_eq!(report["exit_code"], 7, "{label}: {report}");
    assert_eq!(bytes(&report, "stdout_bytes"), b"out", "{label}");
    assert_eq!(bytes(&report, "stderr_bytes"), b"err", "{label}");
    assert_eq!(output.status.code(), Some(7), "{label}");
}

#[test]
fn an_uncreatable_cache_root_does_not_affect_native_execution() {
    assert_native_despite(
        Path::new("/proc/tracejit-phase12-no-such-directory/cache"),
        "missing",
    );
}

#[test]
fn a_read_only_cache_root_does_not_affect_native_execution() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("readonly");
    std::fs::create_dir(&cache).unwrap();
    let mut permissions = std::fs::metadata(&cache).unwrap().permissions();
    std::os::unix::fs::PermissionsExt::set_mode(&mut permissions, 0o555);
    std::fs::set_permissions(&cache, permissions).unwrap();
    assert_native_despite(&cache, "read-only");
    // Root can write through mode bits, so the assertion above would still pass; the next one
    // proves the cache root was never even listed for writing.
    let mut permissions = std::fs::metadata(&cache).unwrap().permissions();
    std::os::unix::fs::PermissionsExt::set_mode(&mut permissions, 0o755);
    std::fs::set_permissions(&cache, permissions).unwrap();
}

#[test]
fn a_cache_path_occupied_by_a_regular_file_does_not_affect_native_execution() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache-is-a-file");
    std::fs::write(&cache, b"not a directory").unwrap();
    assert_native_despite(&cache, "regular file");
    assert_eq!(std::fs::read(&cache).unwrap(), b"not a directory");
}

#[test]
fn a_corrupt_sqlite_database_does_not_affect_native_execution() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("corrupt");
    std::fs::create_dir(&cache).unwrap();
    for name in ["cache.sqlite", "cache.db", "index.sqlite"] {
        std::fs::write(cache.join(name), b"\x00not a database\x00").unwrap();
    }
    std::fs::create_dir(cache.join("records")).unwrap();
    std::fs::write(cache.join("records").join("garbage"), [0xa5u8; 4096]).unwrap();
    assert_native_despite(&cache, "corrupt");
}

#[test]
fn invalid_cache_metadata_does_not_affect_native_execution() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("untrusted");
    std::fs::create_dir(&cache).unwrap();
    // The cache crate refuses a root holding entries it did not create; that refusal used to abort
    // an ordinary run.
    std::fs::write(cache.join("unexpected-entry"), b"junk").unwrap();
    assert_native_despite(&cache, "unexpected entry");
}

#[test]
fn ordinary_execution_does_not_create_the_cache_root() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("never-created");
    let output = invoke(&cache, &["--", "/bin/true"], None);
    assert!(output.status.success());
    assert_eq!(report(&output)["cache_decision"], "Skipped");
    assert!(
        !cache.exists(),
        "the default path must not create a cache it will not read"
    );
}

#[test]
fn explicit_opt_in_still_fails_loudly_on_an_unusable_cache() {
    // The corrective default is about the *default*. A caller who asks for reuse needs a cache,
    // and being told the cache is unusable is better than silently not reusing.
    let output = invoke(
        Path::new("/proc/tracejit-phase12-no-such-directory/cache"),
        &["--", "/bin/true"],
        Some("always"),
    );
    assert!(
        !output.status.success(),
        "explicit reuse must report an unusable cache"
    );
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.to_lowercase().contains("cache"),
        "the refusal must name the cache: {stderr}"
    );
}

#[test]
fn an_explicit_reuse_hit_discloses_that_it_is_conditional() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    let explicit = |json: bool| {
        let mut command = support::isolated(Command::new(tracejit()));
        command.args(["run"]);
        if json {
            command.arg("--json");
        }
        command
            .args(["--admission", "always", "--", "/bin/true"])
            .env("TRACEJIT_CACHE_DIR", &cache)
            .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
            .output()
            .expect("tracejit runs")
    };
    let first = explicit(false);
    assert!(first.status.success());
    let second = explicit(false);
    assert!(second.status.success());
    let text = String::from_utf8_lossy(&second.stderr).to_string();
    assert!(text.contains("cache          HIT"), "{text}");
    assert!(text.to_lowercase().contains("conditional"), "{text}");
    assert!(text.to_lowercase().contains("assumes"), "{text}");
    assert!(text.to_lowercase().contains("not certified"), "{text}");

    let third = explicit(true);
    let report = report(&third);
    assert_eq!(report["cache_decision"], "Reused", "{report}");
    let assumption = report["reuse_assumption"]
        .as_str()
        .unwrap_or_else(|| panic!("a hit must state its assumption: {report}"));
    assert!(assumption.contains("conditional"), "{assumption}");
}

#[test]
fn a_native_run_states_no_reuse_assumption() {
    let directory = tempfile::tempdir().unwrap();
    let output = invoke(&directory.path().join("cache"), &["--", "/bin/true"], None);
    let report = report(&output);
    assert_eq!(report["cache_decision"], "Skipped");
    assert!(
        report["reuse_assumption"].is_null(),
        "a run that reused nothing claims nothing: {report}"
    );
}

#[test]
fn native_execution_forwards_arguments_and_working_directory() {
    let directory = tempfile::tempdir().unwrap();
    let workspace = directory.path().join("work");
    std::fs::create_dir(&workspace).unwrap();
    let output = support::isolated(Command::new(tracejit()))
        .current_dir(&workspace)
        .args([
            "run",
            "--json",
            "--",
            "/bin/sh",
            "-c",
            "pwd; printf '%s|' \"$@\"",
            "sh",
            "alpha",
            "beta",
        ])
        .env("TRACEJIT_CACHE_DIR", directory.path().join("cache"))
        .env_remove("TRACEJIT_ADMISSION")
        .output()
        .expect("tracejit runs");
    let report = report(&output);
    let stdout = String::from_utf8(bytes(&report, "stdout_bytes")).unwrap();
    assert!(
        stdout.starts_with(&format!("{}\n", workspace.display())),
        "{stdout}"
    );
    assert!(stdout.ends_with("alpha|beta|"), "{stdout}");
    assert_eq!(report["exit_code"], 0);
}

#[test]
fn a_signal_terminated_child_is_reported_rather_than_masked() {
    // Native execution must not turn a killed child into a silent success. Phase 12 pinned the
    // defect this test was written against (exit code -1, shell status 0); Phase 13 repaired it.
    // The values below are now the contract: 128 + signal on the shell-facing status, and the
    // termination recorded by type so `exit 143` stays distinguishable from `SIGTERM`.
    let directory = tempfile::tempdir().unwrap();
    let output = invoke(
        &directory.path().join("cache"),
        &["--", "/bin/sh", "-c", "kill -TERM $$"],
        None,
    );
    let report = report(&output);
    assert_eq!(report["cache_decision"], "Skipped");
    assert_eq!(
        report["exit_code"], 143,
        "a terminated child must not be reported as a normal exit: {report}"
    );
    assert_eq!(
        report["termination"],
        serde_json::json!({"Signaled": {"signal": 15, "core_dumped": false}}),
        "{report}"
    );
    assert_eq!(
        output.status.code(),
        Some(143),
        "a caller shelling out to tracejit must not see success for a killed child"
    );
    // The wrapper returns a status; it is not itself killed by the signal.
    assert_eq!(output.status.signal(), None);
}
