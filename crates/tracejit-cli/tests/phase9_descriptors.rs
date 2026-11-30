#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
//! Phase 9 descriptor audit: for every descriptor semantic class the engine might admit, compare an
//! admitted replay against a matched native execution from the same starting state.
//!
//! The invariant under test is narrow and absolute: a `Reused` decision is allowed only when the
//! observable result (stdout bytes, exit status) equals what native execution produces from the
//! post-mutation filesystem state. A refusal is recorded, not counted as evidence of safety.
//!
//! Cases:
//!   nonblock-own       status-flag rewrite on a description the process opened (documented admit)
//!   dup-shared-flags   the same rewrite through an alias (`F_DUPFD_CLOEXEC`): shared *description*
//!   dup-shared-offset  two descriptors, one offset
//!   fd-recycle         close then open: the descriptor number is reused
//!   close-range        every descriptor above stderr closed

use serde_json::Value;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

const MODES: [&str; 5] = [
    "nonblock-own",
    "dup-shared-flags",
    "dup-shared-offset",
    "fd-recycle",
    "close-range",
];

fn tracejit() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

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

fn fixture() -> PathBuf {
    static COMPILED: std::sync::OnceLock<PathBuf> = std::sync::OnceLock::new();
    COMPILED
        .get_or_init(|| {
            compile_fixture();
            Path::new(env!("CARGO_TARGET_TMPDIR"))
                .join("phase9-descriptors")
                .join("descriptor_audit")
        })
        .clone()
}

fn compile_fixture() {
    let source =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/descriptor_audit.c");
    let directory = Path::new(env!("CARGO_TARGET_TMPDIR")).join("phase9-descriptors");
    std::fs::create_dir_all(&directory).expect("fixture directory");
    let binary = directory.join("descriptor_audit");
    // Always recompile: a cached binary from an earlier source revision silently changes what the
    // audit is testing.
    {
        let status = Command::new("cc")
            .args(["-O2", "-Wall", "-Wextra", "-Werror", "-o"])
            .arg(&binary)
            .arg(&source)
            .status()
            .expect("a C compiler");
        assert!(status.success(), "the descriptor fixture must compile");
    }
}

fn workdir(name: &str) -> PathBuf {
    let directory = Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join("phase9-descriptors")
        .join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("work directory");
    std::fs::write(directory.join("one.txt"), "ABCDEFGH").expect("input one");
    std::fs::write(directory.join("two.txt"), "mnopqrst").expect("input two");
    directory
}

fn native(mode: &str, directory: &Path) -> (Vec<u8>, bool) {
    let output = Command::new(fixture())
        .arg(mode)
        .arg(directory)
        .env("DESC_AUDIT_PREPARED", "1")
        .output()
        .expect("the fixture runs");
    (output.stdout, output.status.success())
}

fn invoke(cache: &Path, directory: &Path, mode: &str) -> (Value, Vec<u8>, bool) {
    let mut process = Command::new(tracejit());
    process
        .args(["run", "--json", "--reuse", "conditional", "--"])
        .arg(fixture())
        .arg(mode)
        .arg(directory)
        .env("TRACEJIT_CACHE_DIR", cache)
        .env("DESC_AUDIT_PREPARED", "1")
        .current_dir(directory);
    without_inherited_descriptors(&mut process);
    let output: Output = process.output().expect("tracejit runs");
    assert!(
        output.status.success(),
        "tracejit failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    let report: Value = serde_json::from_slice(&output.stdout).expect("JSON report");
    let stdout = report["stdout_bytes"]
        .as_array()
        .expect("stdout_bytes array")
        .iter()
        .map(|value| value.as_u64().expect("byte") as u8)
        .collect();
    let exited_zero = report["exit_code"].as_i64() == Some(0);
    (report, stdout, exited_zero)
}

fn decision(report: &Value) -> &str {
    report["cache_decision"].as_str().unwrap_or("<none>")
}

#[test]
fn no_descriptor_semantic_class_produces_an_incorrect_hit() {
    let root = workdir("classify");
    let mut lines = Vec::new();
    for mode in MODES {
        let directory = workdir(mode);
        let (expected, expected_status) = native(mode, &directory);
        let cache = root.join(format!("{mode}-cache"));
        let (_, first, _) = invoke(&cache, &directory, mode);
        let (second_report, second, second_status) = invoke(&cache, &directory, mode);
        let reused = decision(&second_report) == "Reused";
        if reused {
            assert_eq!(
                String::from_utf8_lossy(&second),
                String::from_utf8_lossy(&expected),
                "{mode}: a Reused decision must reproduce native stdout"
            );
            assert_eq!(
                second_status, expected_status,
                "{mode}: a Reused decision must reproduce the native exit status"
            );
        }
        lines.push(format!(
            "{mode:18} decision={:10} same_as_native={}",
            decision(&second_report),
            first == expected
        ));
    }
    for line in &lines {
        println!("{line}");
    }
}

/// The mutation direction that matters: a record written from one filesystem state must not be
/// served after the state changes, whatever semantic class the program used.
#[test]
fn descriptor_records_do_not_survive_an_input_mutation() {
    let root = workdir("mutate");
    for mode in ["dup-shared-offset", "fd-recycle"] {
        let directory = workdir(&format!("{mode}-mutation"));
        let cache = root.join(format!("{mode}-cache"));
        let (_, _, _) = invoke(&cache, &directory, mode);
        // Same length, same path, different bytes: a size or inode-based guess would miss it.
        std::fs::write(directory.join("one.txt"), "ZYXWVUTS").expect("mutate");
        let (report, observed, _) = invoke(&cache, &directory, mode);
        let (expected, _) = native(mode, &directory);
        if decision(&report) == "Reused" {
            assert_eq!(
                String::from_utf8_lossy(&observed),
                String::from_utf8_lossy(&expected),
                "{mode}: after an input mutation, reuse must match native"
            );
        }
        assert!(
            String::from_utf8_lossy(&observed).contains("ZY"),
            "{mode}: the mutation must be visible in the output, got {:?}",
            String::from_utf8_lossy(&observed)
        );
    }
}
