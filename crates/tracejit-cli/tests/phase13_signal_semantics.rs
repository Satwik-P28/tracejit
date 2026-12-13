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
use std::fs::File;
use std::os::unix::process::{CommandExt, ExitStatusExt};
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::thread;
use std::time::{Duration, Instant};

mod support;

/// How long one `tracejit` invocation may take before the test fails.
///
/// The four traced runs of the signal test take under a second together, so this limit can only be
/// reached by a hang. It exists because the failure this file once had was a hang, not a wrong
/// assertion: `Command::output` waited forever for a child that never exited.
const DEADLINE: Duration = Duration::from_secs(60);

/// The deadline for re-running one whole test in a child process.
const NESTED_DEADLINE: Duration = Duration::from_secs(120);

fn binary() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

/// Gives the child the default action for the signals this file asserts on.
///
/// A shell starts a background job with `SIGINT` and `SIGQUIT` ignored, and `nohup` adds `SIGHUP`;
/// `execve` keeps an ignored disposition. The fixture asks the kernel to kill it with `SIGINT`,
/// which only happens when that signal is not ignored, so the test states the precondition instead
/// of inheriting it from whatever started the suite. Without this reset the same test passed from a
/// terminal and hung when the suite ran as a background job (TJ-INFRA-001).
fn restore_default_dispositions() {
    // SAFETY: `signal` with `SIG_DFL` writes one disposition and touches no memory owned by Rust.
    // It is async-signal-safe, so it is valid between `fork` and `exec`.
    unsafe {
        for signal in [libc::SIGHUP, libc::SIGINT, libc::SIGQUIT] {
            libc::signal(signal, libc::SIG_DFL);
        }
    }
}

fn run(root: &Path, arguments: &[&str]) -> Output {
    let mut command = support::isolated(Command::new(binary()));
    command
        .args(arguments)
        .current_dir(root)
        .env("TRACEJIT_CACHE_DIR", root.join("cache"))
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0");
    // SAFETY: the closure runs between `fork` and `exec`. It sets signal dispositions and
    // allocates nothing, so it cannot deadlock on a lock another thread held at `fork`.
    unsafe {
        command.pre_exec(|| {
            restore_default_dispositions();
            Ok(())
        });
    }
    bounded_output(command, DEADLINE)
        .unwrap_or_else(|hang| panic!("tracejit {arguments:?} did not complete: {hang}"))
}

/// Runs one child with its output in files and its own process group, and fails at `deadline`.
///
/// Output goes to files rather than pipes on purpose: reading a pipe would itself block until the
/// child exits, which is the failure this helper has to report. The process group lets the deadline
/// kill the traced program as well as the wrapper.
fn bounded_output(mut command: Command, deadline: Duration) -> Result<Output, String> {
    let capture = tempdir("capture");
    let stdout_path = capture.join("stdout");
    let stderr_path = capture.join("stderr");
    let stdout = File::create(&stdout_path).map_err(|error| error.to_string())?;
    let stderr = File::create(&stderr_path).map_err(|error| error.to_string())?;
    // Match `Command::output`: an unset standard input is a null device, so an inherited pipe
    // cannot change the identity the test exercises.
    command
        .stdin(Stdio::null())
        .stdout(Stdio::from(stdout))
        .stderr(Stdio::from(stderr));
    command.process_group(0);
    let mut child = command.spawn().map_err(|error| error.to_string())?;
    let started = Instant::now();
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {}
            Err(error) => return Err(format!("could not wait for the child: {error}")),
        }
        if started.elapsed() >= deadline {
            let state = process_tree(child.id());
            // SAFETY: the negated process-group id names the group `process_group(0)` created for
            // this child, and SIGKILL needs no cleanup.
            unsafe {
                libc::kill(-(child.id() as i32), libc::SIGKILL);
            }
            let _ = child.wait();
            return Err(format!(
                "no exit within {deadline:?}; the run was killed. Process state at the deadline:\n{state}"
            ));
        }
        thread::sleep(Duration::from_millis(20));
    };
    Ok(Output {
        status,
        stdout: fs::read(&stdout_path).map_err(|error| error.to_string())?,
        stderr: fs::read(&stderr_path).map_err(|error| error.to_string())?,
    })
}

/// One line per process in the tree below `root`, so a hang says where it hung.
fn process_tree(root: u32) -> String {
    let mut report = Vec::new();
    let mut pending = vec![root];
    while let Some(pid) = pending.pop() {
        report.push(process_state(pid));
        if let Ok(children) = fs::read_to_string(format!("/proc/{pid}/task/{pid}/children")) {
            pending.extend(
                children
                    .split_whitespace()
                    .filter_map(|child| child.parse::<u32>().ok()),
            );
        }
    }
    report.join("\n")
}

fn process_state(pid: u32) -> String {
    let status = fs::read_to_string(format!("/proc/{pid}/status"))
        .unwrap_or_else(|error| format!("<{error}>"));
    let fields = status
        .lines()
        .filter(|line| {
            [
                "Name:",
                "State:",
                "Tgid:",
                "Pid:",
                "PPid:",
                "TracerPid:",
                "SigIgn:",
                "Threads:",
            ]
            .iter()
            .any(|field| line.starts_with(field))
        })
        .collect::<Vec<_>>()
        .join(" ");
    let mut line = format!("pid {pid}: {fields}");
    if let Ok(entries) = fs::read_dir(format!("/proc/{pid}/task")) {
        let mut tids = entries
            .filter_map(|entry| entry.ok()?.file_name().to_str()?.parse::<u32>().ok())
            .collect::<Vec<_>>();
        tids.sort_unstable();
        for tid in tids {
            let wchan =
                fs::read_to_string(format!("/proc/{pid}/task/{tid}/wchan")).unwrap_or_default();
            line.push_str(&format!(" thread {tid} wchan={}", wchan.trim()));
        }
    }
    line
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

/// The precondition this file needs is set where the child is created, not inherited.
///
/// The probe starts with `SIGINT` and `SIGQUIT` ignored, as a background job does, and then applies
/// the same reset `run` applies. If the reset is removed, the printed mask still has both bits set
/// and this test fails.
#[test]
fn the_signal_precondition_is_set_in_the_child_not_inherited_from_the_runner() {
    let mut command = Command::new("sh");
    command.args(["-c", "grep '^SigIgn:' /proc/self/status"]);
    // SAFETY: the closure runs between `fork` and `exec`. It sets signal dispositions and
    // allocates nothing.
    unsafe {
        command.pre_exec(|| {
            libc::signal(libc::SIGINT, libc::SIG_IGN);
            libc::signal(libc::SIGQUIT, libc::SIG_IGN);
            restore_default_dispositions();
            Ok(())
        });
    }
    let output = bounded_output(command, DEADLINE).expect("the probe finishes");
    let report = String::from_utf8_lossy(&output.stdout);
    assert!(output.status.success(), "probe failed: {report}");
    let mask = report
        .split_whitespace()
        .last()
        .expect("the probe prints a mask");
    let mask = u64::from_str_radix(mask, 16).expect("SigIgn is a hexadecimal mask");
    assert_eq!(
        mask & 0b110,
        0,
        "SIGINT and SIGQUIT must be default here: {report}"
    );
}

/// The recorded failure, reproduced inside the suite rather than from a terminal.
///
/// When the run started as a background job, `SIGINT` and `SIGQUIT` were ignored, `execve` carried
/// that to the traced fixture, the fixture's self-directed `SIGINT` was dropped, and it never left
/// `pause()`; the tracer waited on `waitpid` and the test waited on the tracer. The real test is
/// re-run here in a child that starts with `SIGINT` ignored, and it must finish and pass.
#[test]
fn an_ignored_sigint_inherited_from_the_runner_cannot_hang_the_signal_case() {
    let mut command = Command::new(std::env::current_exe().expect("the test binary is known"));
    command.args([
        "signal_termination_is_numeric_and_never_zero",
        "--exact",
        "--test-threads=1",
    ]);
    // SAFETY: the closure runs between `fork` and `exec`. It sets signal dispositions and
    // allocates nothing.
    unsafe {
        command.pre_exec(|| {
            libc::signal(libc::SIGINT, libc::SIG_IGN);
            libc::signal(libc::SIGQUIT, libc::SIG_IGN);
            Ok(())
        });
    }
    let output = bounded_output(command, NESTED_DEADLINE)
        .unwrap_or_else(|hang| panic!("the nested signal test did not finish: {hang}"));
    let report = format!(
        "{}{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(
        output.status.success(),
        "the nested signal test failed: {report}"
    );
    assert!(
        report.contains("1 passed"),
        "the nested signal test must run and pass: {report}"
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
