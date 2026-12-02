//! Phase 13, section B: how a command stops must survive the engine.
//!
//! A child killed by a signal used to reach the CLI as `exit_code = -1`, which the exit-code
//! conversion clamped to `0`: a killed command looked like success. These tests pin the whole
//! path — the native path, an explicit `--admission never`, a traced miss, and a deoptimization —
//! and require the machine-readable output to distinguish `exit 143` from `SIGTERM`.
//!
//! Nothing here claims process-level signal equivalence. TraceJIT returns a numeric status
//! (Bash's 128 + signal) rather than dying by the signal itself, and `signal_termination_is_numeric`
//! asserts exactly that: the wrapper's own wait status reports an exit, not a signal.

#![cfg(target_os = "linux")]

use std::fs;
use std::os::unix::process::ExitStatusExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

mod support;

fn binary() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

fn run(root: &Path, arguments: &[&str]) -> Output {
    support::isolated(Command::new(binary()))
        .args(arguments)
        .current_dir(root)
        .env("TRACEJIT_CACHE_DIR", root.join("cache"))
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        .output()
        .expect("tracejit runs")
}

fn json(output: &Output) -> serde_json::Value {
    serde_json::from_slice(&output.stdout).unwrap_or_else(|error| {
        panic!(
            "not JSON ({error}): stdout={} stderr={}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        )
    })
}

/// A fixture with observable, allocation-free behaviour, so a traced miss can actually be stored.
///
/// `exit`, `read-status`, `raise`, `pipe` and `talk` are the only modes. `pipe` dies by SIGPIPE
/// without issuing a signal syscall, so the termination has to come from the wait status rather
/// than from a recorded `kill`.
const FIXTURE: &str = r#"
#define _GNU_SOURCE
#include <fcntl.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

static long number(const char *text) {
    long value = 0;
    for (const char *p = text; *p; p++) value = value * 10 + (*p - '0');
    return value;
}

static void die_by(long signal) {
    syscall(SYS_tgkill, syscall(SYS_getpid), syscall(SYS_gettid), signal);
    for (;;) syscall(SYS_pause);
}

int main(int argc, char **argv) {
    if (argc >= 3 && !strcmp(argv[1], "exit")) return (int)number(argv[2]);
    if (argc >= 3 && !strcmp(argv[1], "read-status")) {
        int fd = (int)syscall(SYS_openat, AT_FDCWD, argv[2], O_RDONLY, 0);
        unsigned char byte = 1;
        if (fd >= 0) {
            long got = syscall(SYS_read, fd, &byte, 1);
            if (got < 0) byte = 2;
            syscall(SYS_close, fd);
        }
        return byte;
    }
    if (argc >= 3 && !strcmp(argv[1], "raise")) die_by(number(argv[2]));
    if (argc >= 2 && !strcmp(argv[1], "talk")) {
        syscall(SYS_write, 1, "out", 3);
        syscall(SYS_write, 2, "err", 3);
        die_by(15);
    }
    if (argc >= 2 && !strcmp(argv[1], "pipe")) {
        int fds[2];
        if (syscall(SYS_pipe2, fds, 0) < 0) return 3;
        syscall(SYS_close, fds[0]);
        syscall(SYS_write, fds[1], "x", 1);
        return 4;
    }
    return 5;
}
"#;

fn fixture(directory: &Path) -> PathBuf {
    let source = directory.join("phase13_termination_fixture.c");
    let program = directory.join("phase13_termination_fixture");
    fs::write(&source, FIXTURE).unwrap();
    let status = Command::new("cc")
        .arg("-O1")
        .arg("-o")
        .arg(&program)
        .arg(&source)
        .status()
        .expect("a C compiler is available");
    assert!(status.success(), "fixture did not compile");
    program
}

fn tempdir(tag: &str) -> PathBuf {
    let base = std::env::temp_dir().join(format!(
        "tracejit-phase13-{tag}-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir_all(&base).unwrap();
    base
}

#[test]
fn normal_exit_statuses_are_preserved_on_every_execution_path() {
    let root = tempdir("exits");
    let program = fixture(&root);
    for code in [0_u8, 1, 2, 42, 127, 130, 143, 255] {
        let text = code.to_string();
        let program_text = program.to_string_lossy().into_owned();
        for (label, extra) in [
            ("native", Vec::new()),
            ("never", vec!["--admission", "never"]),
            ("traced", vec!["--admission", "always", "--json"]),
        ] {
            let mut arguments = vec!["run"];
            arguments.extend(extra.iter().copied());
            arguments.extend(["--", program_text.as_str(), "exit", text.as_str()]);
            let output = run(&root, &arguments);
            assert_eq!(
                output.status.code(),
                Some(i32::from(code)),
                "{label} exit {code}: stderr={}",
                String::from_utf8_lossy(&output.stderr)
            );
            if label == "traced" {
                let report = json(&output);
                assert_eq!(report["exit_code"], i32::from(code), "{report}");
                assert_eq!(
                    report["termination"],
                    serde_json::json!({"Exited": {"code": i32::from(code)}}),
                    "{report}"
                );
            }
        }
    }
}

#[test]
fn signal_termination_is_numeric_and_never_zero() {
    let root = tempdir("signals");
    let program = fixture(&root);
    let program_text = program.to_string_lossy().into_owned();
    for (signal, expected) in [(15_i32, 143_i32), (2, 130), (9, 137), (11, 139)] {
        let text = signal.to_string();
        let output = run(
            &root,
            &[
                "run",
                "--admission",
                "always",
                "--json",
                "--",
                &program_text,
                "raise",
                &text,
            ],
        );
        assert_eq!(
            output.status.code(),
            Some(expected),
            "signal {signal}: stderr={}",
            String::from_utf8_lossy(&output.stderr)
        );
        // The wrapper returns a status; it does not re-raise the signal. Claiming otherwise
        // would be the difference between a numeric convention and process semantics.
        assert_eq!(output.status.signal(), None);
        let report = json(&output);
        assert_eq!(report["exit_code"], expected, "{report}");
        assert_eq!(
            report["termination"]["Signaled"]["signal"], signal,
            "{report}"
        );
    }
}

#[test]
fn a_killed_child_through_a_pipe_reports_sigpipe() {
    let root = tempdir("sigpipe");
    let program = fixture(&root);
    let program_text = program.to_string_lossy().into_owned();
    let output = run(
        &root,
        &[
            "run",
            "--admission",
            "always",
            "--json",
            "--",
            &program_text,
            "pipe",
        ],
    );
    assert_eq!(
        output.status.code(),
        Some(141),
        "stderr={}",
        String::from_utf8_lossy(&output.stderr)
    );
    let report = json(&output);
    assert_eq!(report["exit_code"], 141, "{report}");
    assert_eq!(report["termination"]["Signaled"]["signal"], 13, "{report}");
}

#[test]
fn exit_143_and_sigterm_are_distinguishable_in_machine_readable_output() {
    let root = tempdir("ambiguous");
    let program = fixture(&root);
    let program_text = program.to_string_lossy().into_owned();
    let exited = run(
        &root,
        &[
            "run",
            "--admission",
            "never",
            "--json",
            "--",
            &program_text,
            "exit",
            "143",
        ],
    );
    let signaled = run(
        &root,
        &[
            "run",
            "--admission",
            "never",
            "--json",
            "--",
            &program_text,
            "raise",
            "15",
        ],
    );
    assert_eq!(exited.status.code(), signaled.status.code());
    let exited = json(&exited);
    let signaled = json(&signaled);
    assert_eq!(
        exited["termination"],
        serde_json::json!({"Exited": {"code": 143}})
    );
    assert_eq!(
        signaled["termination"],
        serde_json::json!({"Signaled": {"signal": 15, "core_dumped": false}})
    );
    assert_ne!(exited["termination"], signaled["termination"]);
}

#[test]
fn output_written_before_termination_is_preserved() {
    let root = tempdir("output");
    let program = fixture(&root);
    let program_text = program.to_string_lossy().into_owned();
    let output = run(
        &root,
        &[
            "run",
            "--admission",
            "always",
            "--json",
            "--",
            &program_text,
            "talk",
        ],
    );
    assert_eq!(output.status.code(), Some(143));
    let report = json(&output);
    assert_eq!(report["stdout_bytes"], serde_json::json!([111, 117, 116]));
    assert_eq!(report["stderr_bytes"], serde_json::json!([101, 114, 114]));
    assert_eq!(report["termination"]["Signaled"]["signal"], 15);
}

#[test]
fn a_signal_terminated_execution_is_never_reused() {
    let root = tempdir("refused");
    let program = fixture(&root);
    let program_text = program.to_string_lossy().into_owned();
    let arguments = [
        "run",
        "--admission",
        "always",
        "--json",
        "--",
        program_text.as_str(),
        "talk",
    ];
    let first = run(&root, &arguments);
    assert_eq!(first.status.code(), Some(143));
    let second = run(&root, &arguments);
    assert_eq!(second.status.code(), Some(143));
    let report = json(&second);
    assert_ne!(report["cache_decision"], "Reused", "{report}");
    let reasons = report["reasons"].to_string();
    assert!(
        reasons.contains("died by signal 15"),
        "the refusal must name the termination: {report}"
    );
}

#[test]
fn a_deoptimized_retrace_reports_its_status() {
    let root = tempdir("deopt");
    let program = fixture(&root);
    let program_text = program.to_string_lossy().into_owned();
    let probe = root.join("probe.bin");
    fs::write(&probe, [143_u8]).unwrap();
    let probe_text = probe.to_string_lossy().into_owned();
    let arguments = [
        "run",
        "--admission",
        "always",
        "--json",
        "--",
        program_text.as_str(),
        "read-status",
        probe_text.as_str(),
    ];
    let first = run(&root, &arguments);
    assert_eq!(json(&first)["cache_decision"], "Executed");
    assert_eq!(first.status.code(), Some(143));
    // A changed input deoptimizes the record; the retrace must still surface the new status.
    fs::write(&probe, [42_u8]).unwrap();
    let second = run(&root, &arguments);
    assert_eq!(json(&second)["cache_decision"], "Deoptimized");
    assert_eq!(second.status.code(), Some(42));
    assert_eq!(
        json(&second)["termination"],
        serde_json::json!({"Exited": {"code": 42}})
    );
}
