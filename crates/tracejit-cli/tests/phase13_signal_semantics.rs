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

use std::collections::HashSet;
use std::fs;
use std::fs::File;
use std::io;
use std::os::unix::process::{CommandExt, ExitStatusExt};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Output, Stdio};
use std::thread;
use std::time::{Duration, Instant};

mod support;

/// The longest interval between a successful spawn and the direct child's exit.
///
/// The four traced runs of the signal test take under a second together, so this interval can only
/// be reached by a hang. It is *not* an upper bound on the whole test: fixture compilation, the
/// spawn itself, process diagnosis and cleanup are outside it and have their own limits
/// (`CLEANUP_LIMIT`).
const DEADLINE: Duration = Duration::from_secs(60);

/// The interval a nested test run gets before its own contents are killed.
const NESTED_DEADLINE: Duration = Duration::from_secs(120);

/// The longest time spent killing and reaping one child after a deadline or a wait failure.
const CLEANUP_LIMIT: Duration = Duration::from_secs(5);

/// The polling interval for `try_wait`.
const POLL: Duration = Duration::from_millis(20);

/// Marks a nested test run as already contained. It is never passed on to `tracejit`.
const CONTAINMENT: &str = "TRACEJIT_TEST_CONTAINMENT";

fn binary() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

/// Where the child's process group comes from.
///
/// `NewGroup` makes the child the leader of a fresh group, so the helper can kill the child and
/// every descendant that stayed in that group. `Inherit` keeps the caller's group: a nested test
/// run is already inside the group its own caller created, and a second group would put its
/// children out of reach of the outer cleanup (INFRA89-B1).
#[derive(Clone, Copy)]
enum Containment {
    NewGroup,
    Inherit,
}

/// The containment a run gets: nested runs inherit, top-level runs create a group.
fn containment() -> Containment {
    if std::env::var_os(CONTAINMENT).is_some() {
        Containment::Inherit
    } else {
        Containment::NewGroup
    }
}

/// States the signal preconditions this file relies on, in the child, before `exec`.
///
/// Only `SIGINT` is demonstrated to be necessary: the fixture asks the kernel to kill it with
/// `SIGINT`, and an ignored `SIGINT` makes that request a no-op. `SIGHUP` and `SIGQUIT` are reset
/// with it because a launcher that changes one usually changes the others (a non-interactive shell
/// sets `SIGINT` and `SIGQUIT` for a background job, and `nohup` adds `SIGHUP`), so the test should
/// not depend on which of them a particular launcher happens to change. A blocked mask has the
/// same effect on the fixture as an ignored disposition, so the mask is cleared too.
///
/// The setup fails instead of continuing when a disposition or the mask cannot be set.
fn establish_signal_preconditions() -> io::Result<()> {
    for signal in [libc::SIGHUP, libc::SIGINT, libc::SIGQUIT] {
        // SAFETY: `signal` with `SIG_DFL` writes one disposition and touches no memory owned by
        // Rust. It is async-signal-safe, so it is valid between `fork` and `exec`.
        if unsafe { libc::signal(signal, libc::SIG_DFL) } == libc::SIG_ERR {
            return Err(io::Error::last_os_error());
        }
    }
    // SAFETY: an empty set is a valid `sigset_t` value; `sigprocmask` borrows only that value and is
    // async-signal-safe, so it is valid between `fork` and `exec`.
    let empty: libc::sigset_t = unsafe { std::mem::zeroed() };
    if unsafe { libc::sigprocmask(libc::SIG_SETMASK, &empty, std::ptr::null_mut()) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

fn run(root: &Path, arguments: &[&str]) -> Output {
    let mut command = support::isolated(Command::new(binary()));
    command
        .args(arguments)
        .current_dir(root)
        .env("TRACEJIT_CACHE_DIR", root.join("cache"))
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        // The containment marker is for the harness, not for the program under test.
        .env_remove(CONTAINMENT);
    // SAFETY: the closure runs between `fork` and `exec`. It sets a signal disposition and mask and
    // allocates nothing, so it cannot deadlock on a lock another thread held at `fork`.
    unsafe {
        command.pre_exec(establish_signal_preconditions);
    }
    bounded_output(command, containment(), DEADLINE)
        .unwrap_or_else(|hang| panic!("tracejit {arguments:?} did not complete: {hang}"))
}

/// Runs one child under a deadline and returns its output, or fails and kills it.
fn bounded_output(
    command: Command,
    containment: Containment,
    deadline: Duration,
) -> Result<Output, String> {
    let mut supervised = Supervised::spawn(command, containment)?;
    supervised.finish(deadline)
}

/// Owns one child and guarantees it is killed and reaped, including when a test panics.
///
/// A bare `Child` is not enough: a `try_wait` error or a test assertion between the spawn and the
/// deadline could otherwise leave a running process behind, and the final `wait` could block past
/// the advertised deadline. The `Drop` below is the guarantee that survives an unwind, and every
/// wait it performs is bounded (INFRA89-B2).
struct Supervised {
    child: Option<Child>,
    /// The process group this owner created, when it created one.
    group: Option<i32>,
    stdout: PathBuf,
    stderr: PathBuf,
}

impl Supervised {
    /// Spawns `command` with standard input closed and its output captured in files.
    ///
    /// The output goes to files, not pipes. A pipe read would itself block until the child exits,
    /// which is the failure this helper has to report. The descriptor type is observable to the
    /// child, so this is not a general replacement for `Command::output()`: use it only for
    /// programs whose behaviour does not depend on whether standard output is a pipe or a file.
    fn spawn(mut command: Command, containment: Containment) -> Result<Self, String> {
        let capture = tempdir("capture");
        let stdout = capture.join("stdout");
        let stderr = capture.join("stderr");
        let out = File::create(&stdout)
            .map_err(|error| format!("could not capture the child's stdout: {error}"))?;
        let err = File::create(&stderr)
            .map_err(|error| format!("could not capture the child's stderr: {error}"))?;
        command
            .stdin(Stdio::null())
            .stdout(Stdio::from(out))
            .stderr(Stdio::from(err));
        if let Containment::NewGroup = containment {
            command.process_group(0);
        }
        let child = command
            .spawn()
            .map_err(|error| format!("could not start the child: {error}"))?;
        let group = match containment {
            Containment::NewGroup => Some(child.id() as i32),
            Containment::Inherit => None,
        };
        Ok(Self {
            child: Some(child),
            group,
            stdout,
            stderr,
        })
    }

    /// Waits for the direct child until `deadline`, then kills and reaps it.
    ///
    /// The bound covers only the interval from the spawn to the first observed exit. A successful
    /// return means the direct child exited; it does not prove that every process it started has
    /// exited. A failed return means the group was killed and the direct child was reaped, or the
    /// failure message says why that did not happen.
    fn finish(&mut self, deadline: Duration) -> Result<Output, String> {
        let started = Instant::now();
        loop {
            let exit = self
                .child
                .as_mut()
                .expect("the owner holds its child until it is reaped")
                .try_wait();
            match exit {
                Ok(Some(status)) => {
                    self.child = None;
                    return Ok(Output {
                        status,
                        stdout: read_output(&self.stdout)?,
                        stderr: read_output(&self.stderr)?,
                    });
                }
                Ok(None) => {}
                Err(error) => {
                    let cleanup = self.clean_up(&format!("waiting for the child failed: {error}"));
                    return Err(cleanup);
                }
            }
            if started.elapsed() >= deadline {
                return Err(self.clean_up(&format!(
                    "no exit within {deadline:?} of the spawn (this deadline covers only that interval; 
                     diagnosis and cleanup follow it)"
                )));
            }
            thread::sleep(POLL);
        }
    }

    /// Kills the child, reaps it within `CLEANUP_LIMIT`, and describes the failure.
    ///
    /// Termination comes first and the process snapshot second, so the snapshot cannot delay the
    /// kill. Every failure is reported instead of discarded: a kill that did not deliver, a group
    /// that could not be signalled, and a child that could not be reaped inside the limit.
    fn clean_up(&mut self, reason: &str) -> String {
        let Some(mut child) = self.child.take() else {
            return format!("{reason}; the child had already been reaped");
        };
        let mut notes = Vec::new();
        if let Some(group) = self.group {
            // SAFETY: the negated pid names the group the child leads, and SIGKILL needs no cleanup.
            if unsafe { libc::kill(-group, libc::SIGKILL) } != 0 {
                let error = io::Error::last_os_error();
                // ESRCH means the group is already empty, which is the outcome we want.
                if error.raw_os_error() != Some(libc::ESRCH) {
                    notes.push(format!("process-group kill failed: {error}"));
                }
            }
        }
        match child.kill() {
            Ok(()) => {}
            // The child was already reaped, so there is nothing left to signal.
            Err(error) if error.kind() == io::ErrorKind::InvalidInput => {}
            Err(error) if error.raw_os_error() == Some(libc::ESRCH) => {}
            Err(error) => notes.push(format!("child kill failed: {error}")),
        }
        let snapshot = process_tree(child.id());
        let reaped = match reap(&mut child, CLEANUP_LIMIT) {
            Ok(()) => true,
            Err(error) => {
                notes.push(error);
                false
            }
        };
        let mut message = format!("{reason}. The child was killed");
        if !reaped {
            message.push_str(&format!(" but not reaped within {CLEANUP_LIMIT:?}"));
        }
        message.push_str(&format!(
            ". Best-effort snapshot after termination:\n{snapshot}"
        ));
        if !notes.is_empty() {
            message.push_str(&format!("\nCleanup notes: {}", notes.join("; ")));
        }
        message
    }
}

impl Drop for Supervised {
    fn drop(&mut self) {
        if self.child.is_some() {
            let _ = self.clean_up("the owner was dropped while its child was still running");
        }
    }
}

/// Reaps `child`, giving up after `limit`.
fn reap(child: &mut Child, limit: Duration) -> Result<(), String> {
    let started = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(_)) => return Ok(()),
            Ok(None) => {}
            Err(error) => return Err(format!("could not reap the child: {error}")),
        }
        if started.elapsed() >= limit {
            return Err(format!("the child survived {limit:?} of reaping"));
        }
        thread::sleep(POLL);
    }
}

fn read_output(path: &Path) -> Result<Vec<u8>, String> {
    fs::read(path)
        .map_err(|error| format!("could not read captured output {}: {error}", path.display()))
}

/// A best-effort snapshot of the process tree below `root`.
///
/// Children are listed per thread, so a process started by any thread is found while it exists. The
/// walk can still miss a process that exits or is re-parented during it, so treat this as evidence,
/// not as an authoritative inventory.
fn process_tree(root: u32) -> String {
    let mut report = Vec::new();
    let mut seen = HashSet::new();
    let mut pending = vec![root];
    while let Some(pid) = pending.pop() {
        if !seen.insert(pid) {
            continue;
        }
        report.push(process_state(pid));
        let Ok(entries) = fs::read_dir(format!("/proc/{pid}/task")) else {
            continue;
        };
        for tid in entries.filter_map(|entry| entry.ok()?.file_name().to_str()?.parse::<u32>().ok())
        {
            if let Ok(children) = fs::read_to_string(format!("/proc/{pid}/task/{tid}/children")) {
                pending.extend(
                    children
                        .split_whitespace()
                        .filter_map(|child| child.parse::<u32>().ok()),
                );
            }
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
    let mut command = Command::new("cc");
    command.arg("-O1").arg("-o").arg(&program).arg(&source);
    let output = bounded_output(command, containment(), DEADLINE)
        .unwrap_or_else(|hang| panic!("the fixture compiler did not complete: {hang}"));
    assert!(
        output.status.success(),
        "fixture did not compile: {}",
        String::from_utf8_lossy(&output.stderr)
    );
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

/// The signal mask of one probe child, read back from `/proc`.
fn mask(report: &str, field: &str) -> u64 {
    let value = report
        .lines()
        .find(|line| line.starts_with(field))
        .and_then(|line| line.split_whitespace().nth(1))
        .unwrap_or_else(|| panic!("no {field} mask in {report}"));
    u64::from_str_radix(value, 16).unwrap_or_else(|error| panic!("{field} is not hex: {error}"))
}

/// The precondition this file needs is set where the child is created, not inherited.
///
/// The probe starts as a background job does: `SIGINT` and `SIGQUIT` ignored, `SIGHUP` blocked. It
/// then applies the same setup `run` applies. If the setup is removed, the masks below still carry
/// the inherited bits and this test fails.
#[test]
fn the_signal_precondition_is_set_in_the_child_not_inherited_from_the_runner() {
    let mut command = Command::new("sh");
    command.args(["-c", "grep -E '^(SigIgn|SigBlk):' /proc/self/status"]);
    // SAFETY: the closure runs between `fork` and `exec`. It sets signal dispositions and a mask
    // and allocates nothing.
    unsafe {
        command.pre_exec(|| {
            libc::signal(libc::SIGINT, libc::SIG_IGN);
            libc::signal(libc::SIGQUIT, libc::SIG_IGN);
            let mut blocked: libc::sigset_t = std::mem::zeroed();
            libc::sigemptyset(&mut blocked as *mut libc::sigset_t);
            libc::sigaddset(&mut blocked as *mut libc::sigset_t, libc::SIGHUP);
            libc::sigprocmask(libc::SIG_BLOCK, &blocked, std::ptr::null_mut());
            establish_signal_preconditions()
        });
    }
    let output =
        bounded_output(command, Containment::NewGroup, DEADLINE).expect("the probe finishes");
    let report = String::from_utf8_lossy(&output.stdout);
    assert!(output.status.success(), "probe failed: {report}");
    // SIGHUP is bit 0, SIGINT bit 1, SIGQUIT bit 2.
    assert_eq!(
        mask(&report, "SigIgn:") & 0b111,
        0,
        "no signal this file uses may stay ignored: {report}"
    );
    assert_eq!(
        mask(&report, "SigBlk:") & 0b111,
        0,
        "no signal this file uses may stay blocked: {report}"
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
    // The nested run gets its own containment group, and the marker makes its own helpers keep
    // that group instead of starting a second one, so this test's deadline reaches the `tracejit`
    // and fixture the nested run starts.
    command.env(CONTAINMENT, "1");
    // SAFETY: the closure runs between `fork` and `exec`. It sets signal dispositions and
    // allocates nothing.
    unsafe {
        command.pre_exec(|| {
            libc::signal(libc::SIGINT, libc::SIG_IGN);
            libc::signal(libc::SIGQUIT, libc::SIG_IGN);
            Ok(())
        });
    }
    let output = bounded_output(command, Containment::NewGroup, NESTED_DEADLINE)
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
    // The exact record of the selected test, not a count that another test could also produce.
    let record = "test signal_termination_is_numeric_and_never_zero ... ok";
    assert!(
        report.lines().any(|line| line.trim() == record),
        "the nested run must report `{record}`: {report}"
    );
}

/// Reads a pid a probe wrote, waiting briefly for the file to appear.
fn read_pid(path: &Path) -> u32 {
    let started = Instant::now();
    loop {
        if let Ok(text) = fs::read_to_string(path) {
            if let Ok(pid) = text.trim().parse::<u32>() {
                return pid;
            }
        }
        assert!(
            started.elapsed() < Duration::from_secs(10),
            "no pid was written to {}",
            path.display()
        );
        thread::sleep(POLL);
    }
}

/// True when `pid` is gone or is only waiting to be reaped.
fn exited(pid: u32) -> bool {
    let Ok(stat) = fs::read_to_string(format!("/proc/{pid}/stat")) else {
        return true;
    };
    let state = stat
        .rsplit(')')
        .next()
        .and_then(|rest| rest.split_whitespace().next());
    matches!(state, Some("Z" | "X" | "x"))
}

fn assert_exited(pid: u32, label: &str, within: Duration, context: &str) {
    let started = Instant::now();
    while !exited(pid) {
        assert!(
            started.elapsed() < within,
            "{label} {pid} was still alive {within:?} later: {context}"
        );
        thread::sleep(POLL);
    }
}

/// The outer boundary must reach a worker that a nested run started (INFRA89-B1).
///
/// A nested run keeps the caller's process group, so the group the outer helper created still holds
/// everything the nested run starts. The stand-in for a nested run is a shell that starts a worker
/// without a new group and then stalls itself; both processes must be dead when the helper returns.
#[test]
fn a_stalled_nested_worker_is_killed_by_the_outer_deadline() {
    let root = tempdir("stalled");
    let middle = root.join("middle.pid");
    let worker = root.join("worker.pid");
    let script = format!(
        "sh -c 'echo $$ > {}; exec sleep 300' & echo $$ > {}; exec sleep 300",
        worker.display(),
        middle.display()
    );
    let mut command = Command::new("sh");
    command.arg("-c").arg(&script);
    let started = Instant::now();
    let error = bounded_output(command, Containment::NewGroup, Duration::from_secs(1))
        .expect_err("a stalled worker must not finish");
    let elapsed = started.elapsed();
    assert!(
        error.contains("no exit within"),
        "the failure must name the deadline: {error}"
    );
    assert!(
        elapsed < Duration::from_secs(30),
        "the failure must be bounded; it took {elapsed:?}: {error}"
    );
    let middle_pid = read_pid(&middle);
    let worker_pid = read_pid(&worker);
    assert_ne!(middle_pid, worker_pid, "the worker is a separate process");
    assert_exited(
        middle_pid,
        "the stalled middle process",
        Duration::from_secs(10),
        &error,
    );
    assert_exited(
        worker_pid,
        "the worker started by the nested run",
        Duration::from_secs(10),
        &error,
    );
}

/// A panic while the child runs must still kill it: the owner is the guarantee, not the caller.
#[test]
fn a_panicking_owner_still_kills_its_child() {
    let root = tempdir("unwind");
    let middle = root.join("middle.pid");
    let worker = root.join("worker.pid");
    let script = format!(
        "sh -c 'echo $$ > {}; exec sleep 300' & echo $$ > {}; exec sleep 300",
        worker.display(),
        middle.display()
    );
    let outcome = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        let mut command = Command::new("sh");
        command.arg("-c").arg(&script);
        let _owner = Supervised::spawn(command, Containment::NewGroup).expect("the child starts");
        // Fail only once both processes are really running and have written their pids, so the
        // unwind has something to clean up and the assertions below have pids to look for.
        read_pid(&middle);
        read_pid(&worker);
        panic!("deliberate failure while the child runs");
    }));
    assert!(outcome.is_err(), "the deliberate panic is expected");
    let middle_pid = read_pid(&middle);
    let worker_pid = read_pid(&worker);
    assert_exited(
        middle_pid,
        "the middle process",
        Duration::from_secs(10),
        "after a panicking owner",
    );
    assert_exited(
        worker_pid,
        "the worker",
        Duration::from_secs(10),
        "after a panicking owner",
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
