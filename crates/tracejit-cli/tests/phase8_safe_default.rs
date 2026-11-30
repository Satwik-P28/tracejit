#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
//! Phase 8 acceptance: replay is opt-in, and the default never serves a known-unsound record.
//!
//! Phase 7 labelled the three hidden-channel hits as a T1 condition but still served them by
//! default. Phase 8 makes the default `native` (run the command, touch nothing), so an ordinary
//! invocation cannot reach those records at all; a caller who wants conditional reuse says so, and
//! a project may say so once in `.tracejit.json`.
//!
//! These tests never delete or weaken the Phase 7 counterexamples — they assert what the default
//! does with them.

use serde_json::Value;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

fn tracejit() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

/// Marks every descriptor above stderr close-on-exec inside the forked child, so an inherited
/// runner descriptor cannot make these tests refuse reuse for an unrelated reason.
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

fn invoke(cache: &Path, cwd: &Path, extra: &[&str], command: &[&str]) -> (Value, Output) {
    let mut process = Command::new(tracejit());
    process
        .args(["run", "--json"])
        .args(extra)
        .arg("--")
        .args(command)
        .env("TRACEJIT_CACHE_DIR", cache)
        .current_dir(cwd);
    without_inherited_descriptors(&mut process);
    let output = process.output().expect("tracejit runs");
    assert!(
        output.status.success(),
        "tracejit failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    let report = serde_json::from_slice(&output.stdout).unwrap_or_else(|error| {
        panic!(
            "report is not JSON ({error}): {}",
            String::from_utf8_lossy(&output.stdout)
        )
    });
    (report, output)
}

fn stdout_of(report: &Value) -> Vec<u8> {
    report["stdout_bytes"]
        .as_array()
        .expect("stdout_bytes array")
        .iter()
        .map(|value| value.as_u64().expect("byte") as u8)
        .collect()
}

/// The Phase 6 fixtures that produced incorrect hits: `RDTSC`, `AT_RANDOM`, observed address.
fn hidden_fixture() -> Option<PathBuf> {
    let source = Path::new("../../benchmarks/research/generations6/fixtures/hidden.c");
    if !source.exists() {
        return None;
    }
    let directory = tempfile::tempdir().ok()?;
    let binary = directory.keep().join("hidden");
    let status = Command::new("cc")
        .args(["-O2", "-o"])
        .arg(&binary)
        .arg(source)
        .status()
        .ok()?;
    status.success().then_some(binary)
}

/// The acceptance test the brief asks for: no ordinary invocation may silently serve the three
/// known incorrect results. Each fixture is run three times with no policy flags at all.
#[test]
fn default_invocation_never_serves_a_hidden_channel_record() {
    let Some(fixture) = hidden_fixture() else {
        eprintln!("skipping: the Phase 6 hidden fixture is unavailable");
        return;
    };
    let directory = tempfile::tempdir().unwrap();
    for channel in ["rdtsc", "auxv", "addr"] {
        let cache = directory.path().join(format!("cache-{channel}"));
        let native = Command::new(&fixture).arg(channel).output().unwrap().stdout;
        for iteration in 0..3 {
            let (report, _) = invoke(
                &cache,
                directory.path(),
                &[],
                &[fixture.to_str().unwrap(), channel],
            );
            assert_eq!(
                report["reuse_mode"], "native",
                "iteration {iteration}: an ordinary invocation must not select a reuse mode: {report}"
            );
            assert_ne!(
                report["cache_decision"], "Reused",
                "iteration {iteration}: the default must never serve a record: {report}"
            );
            // These channels differ on every run, so the assertion is not byte equality with a
            // previous native run: it is that the bytes came from *this* execution rather than
            // from a record. A reused record would repeat a fixed earlier value.
            assert!(
                !stdout_of(&report).is_empty(),
                "iteration {iteration}: the command must have run: {report}"
            );
            let _ = &native;
            assert!(
                !cache.exists(),
                "the default must not even create a cache directory"
            );
        }
    }
}

/// Conditional reuse still exists, but only when asked for, and it is never reported as certified.
#[test]
fn conditional_reuse_requires_explicit_selection_and_is_not_certified() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    let (first, _) = invoke(
        &cache,
        directory.path(),
        &["--reuse", "conditional"],
        &["/bin/true"],
    );
    assert_eq!(first["cache_decision"], "Executed", "{first}");
    assert_eq!(first["reuse_mode"], "conditional", "{first}");
    assert_eq!(first["certified"], false, "{first}");
    let (second, output) = invoke(
        &cache,
        directory.path(),
        &["--reuse", "conditional"],
        &["/bin/true"],
    );
    assert_eq!(second["cache_decision"], "Reused", "{second}");
    assert_eq!(second["certified"], false, "{second}");
    // The text report names the mode and says what it assumes, on a hit as well as a miss.
    // (`--json` is the machine format; the human report is what prints without it.)
    let mut text_run = Command::new(tracejit());
    text_run
        .args(["run", "--reuse", "conditional", "--", "/bin/true"])
        .env("TRACEJIT_CACHE_DIR", &cache)
        .current_dir(directory.path());
    without_inherited_descriptors(&mut text_run);
    let third = text_run.output().unwrap();
    let _ = output;
    let text = String::from_utf8_lossy(&third.stderr);
    assert!(
        text.contains("conditional") && text.contains("assumes"),
        "the report must state the mode and its assumption: {text}"
    );
}

/// An `empirical` record and a `conditional` record are different identities even though both
/// claim T1: research reuse must not authorize a conditional claim, or the reverse.
#[test]
fn empirical_and_conditional_records_never_authorize_each_other() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    invoke(
        &cache,
        directory.path(),
        &["--reuse", "empirical"],
        &["/bin/true"],
    );
    let (empirical_hit, _) = invoke(
        &cache,
        directory.path(),
        &["--reuse", "empirical"],
        &["/bin/true"],
    );
    assert_eq!(empirical_hit["cache_decision"], "Reused", "{empirical_hit}");
    assert_eq!(empirical_hit["certified"], false, "{empirical_hit}");
    let (conditional_miss, _) = invoke(
        &cache,
        directory.path(),
        &["--reuse", "conditional"],
        &["/bin/true"],
    );
    assert_ne!(
        conditional_miss["cache_decision"], "Reused",
        "a conditional lookup must not reach an empirical record: {conditional_miss}"
    );
    let (conditional_hit, _) = invoke(
        &cache,
        directory.path(),
        &["--reuse", "conditional"],
        &["/bin/true"],
    );
    assert_eq!(
        conditional_hit["cache_decision"], "Reused",
        "{conditional_hit}"
    );
}

/// Discover records observations without authorizing replay, so a record built in discover mode
/// does not start serving results when the mode changes.
#[test]
fn discover_records_without_replaying() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    for iteration in 0..3 {
        let (report, _) = invoke(
            &cache,
            directory.path(),
            &["--reuse", "discover", "--admission", "always"],
            &["/bin/true"],
        );
        assert_ne!(report["cache_decision"], "Reused", "{report}");
        assert_eq!(
            report["classification"], "Guarded",
            "iteration {iteration}: discover must still trace, so the classification is real: {report}"
        );
        assert_eq!(report["reuse_mode"], "discover", "{report}");
    }
}

/// A project declares its policy once; the file is reported, versioned, and part of the identity.
#[test]
fn project_configuration_selects_the_policy_and_joins_the_identity() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    let config = directory.path().join(".tracejit.json");

    let (without, _) = invoke(
        &cache,
        directory.path(),
        &["--reuse", "conditional"],
        &["/bin/true"],
    );
    assert_eq!(without["cache_decision"], "Executed", "{without}");
    assert_eq!(without["policy_config"], Value::Null, "{without}");

    std::fs::write(
        &config,
        r#"{"version":1,"reuse":"conditional","admission":"always"}"#,
    )
    .unwrap();
    let (first, _) = invoke(&cache, directory.path(), &[], &["/bin/true"]);
    assert_eq!(first["reuse_mode"], "conditional", "{first}");
    assert_eq!(
        first["policy_config"].as_str().unwrap(),
        config.to_str().unwrap(),
        "{first}"
    );
    let (second, _) = invoke(&cache, directory.path(), &[], &["/bin/true"]);
    assert_eq!(second["cache_decision"], "Reused", "{second}");

    // Any change to the file changes the identity: it cannot reach the earlier record.
    std::fs::write(
        &config,
        r#"{"version":1,"reuse":"conditional","admission":"always","note":"edited"}"#,
    )
    .unwrap();
    let (edited, _) = invoke(&cache, directory.path(), &[], &["/bin/true"]);
    assert_ne!(
        edited["cache_decision"], "Reused",
        "an edited policy must not reach records written under the old one: {edited}"
    );
    assert_eq!(edited["reuse_mode"], "conditional", "{edited}");
}

/// Every policy mistake fails closed before the command runs, with a message naming the problem.
#[test]
fn policy_errors_fail_closed() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    let cases: &[(&[&str], &str)] = &[
        (&["--reuse", "audited"], "requires --contract"),
        (&["--reuse", "enforced"], "requires --enforce"),
        (
            &["--reuse", "conditional", "--observation-model", "strict"],
            "contradicts",
        ),
    ];
    for (flags, expected) in cases {
        let mut process = Command::new(tracejit());
        process
            .args(["run"])
            .args(*flags)
            .args(["--", "/bin/true"])
            .env("TRACEJIT_CACHE_DIR", &cache)
            .current_dir(directory.path());
        without_inherited_descriptors(&mut process);
        let output = process.output().unwrap();
        assert!(!output.status.success(), "{flags:?} must be refused");
        let message = String::from_utf8_lossy(&output.stderr);
        assert!(
            message.contains(expected),
            "{flags:?}: the refusal must say {expected:?}, got {message:?}"
        );
    }

    std::fs::write(
        directory.path().join(".tracejit.json"),
        r#"{"version":99,"reuse":"conditional"}"#,
    )
    .unwrap();
    let mut process = Command::new(tracejit());
    process
        .args(["run", "--", "/bin/true"])
        .env("TRACEJIT_CACHE_DIR", &cache)
        .current_dir(directory.path());
    without_inherited_descriptors(&mut process);
    let output = process.output().unwrap();
    assert!(
        !output.status.success(),
        "an unknown config version must fail"
    );
    assert!(
        String::from_utf8_lossy(&output.stderr).contains("version 99"),
        "the refusal must name the version"
    );
}
