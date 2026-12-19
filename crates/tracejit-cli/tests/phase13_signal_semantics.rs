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
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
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
/// `NewGroup` makes the child the leader of a fresh group, so this helper can kill the child and
/// every descendant that stayed in that group. `Inherit` keeps the caller's group: a nested test
/// run is already inside a group its caller created and will kill, and a second group would put the
/// nested run's children out of reach of that caller (INFRA89-B1).
#[derive(Clone, Copy)]
enum Containment {
    NewGroup,
    Inherit,
}

impl Containment {
    fn label(self) -> &'static str {
        match self {
            Self::NewGroup => "new-group",
            Self::Inherit => "inherit",
        }
    }
}

/// What `/proc` showed about the child's process group, which is not what was requested.
///
/// `Unobservable` and `Other` are separate outcomes on purpose: a failed read must not turn into the
/// requested containment, and an unexpected third group must not be reported as inherited
/// (INFRA89-B5).
#[derive(Clone, Debug, PartialEq)]
enum ObservedGroup {
    /// The child leads a group of its own: its group id is its own pid.
    Own,
    /// The child is in the group its parent leads, which a contained nested run expects.
    Parent(u32),
    /// The child is in some other group, named here, so nothing claims it is contained.
    Other(u32),
    /// `/proc` could not be read, so no group was observed.
    Unobservable(String),
}

impl ObservedGroup {
    fn label(&self) -> &'static str {
        match self {
            Self::Own => "own",
            Self::Parent(_) => "parent",
            Self::Other(_) => "other",
            Self::Unobservable(_) => "unobservable",
        }
    }

    fn detail(&self) -> String {
        match self {
            Self::Own => "the child leads its own group".to_string(),
            Self::Parent(group) => format!("the child is in the parent's group {group}"),
            Self::Other(group) => format!("the child is in an unexpected group {group}"),
            Self::Unobservable(why) => format!("the group could not be observed: {why}"),
        }
    }
}

/// The containment this process was given, established by a process-relationship check.
///
/// A marker is accepted only when it names this process's parent *and* this process leads its own
/// process group. Those are process relationships that a caller which ran `process_group(0)`
/// produces: it wrote its own pid, and the child became the leader of a group the caller knows.
/// They show a configuration that looks successfully contained; they do not prove that the caller
/// owns a supervisor with a live timeout. This is therefore a validated containment configuration,
/// not an authenticated supervision protocol (INFRA89-B4). A marker inherited from a launcher, an
/// empty value, or a value that names another process fails the check, and the run falls back to a
/// group of its own, which is never weaker than a group this process does not control.
fn containment() -> Containment {
    let Some(value) = std::env::var_os(CONTAINMENT) else {
        return Containment::NewGroup;
    };
    let claimed_parent = value
        .to_str()
        .and_then(|text| text.trim().parse::<u32>().ok());
    // SAFETY: `getppid` and `getpgrp` read process state, take no argument and cannot fail.
    let parent = unsafe { libc::getppid() } as u32;
    let group = unsafe { libc::getpgrp() } as u32;
    if claimed_parent == Some(parent) && group == std::process::id() {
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

/// Runs `program` the way every test in this file runs a child.
///
/// The containment it reports is the one the child was actually observed in, not the one that was
/// requested, so a helper that silently creates another group cannot pass by echoing its input.
fn run_contained(
    program: &Path,
    root: &Path,
    arguments: &[&str],
    deadline: Duration,
) -> (Result<Output, String>, ObservedGroup) {
    match spawn_contained(program, root, arguments) {
        Ok(mut owner) => {
            let observed = owner.observed();
            (owner.finish(deadline), observed)
        }
        // No child existed, so no group was observed. This is not the requested containment
        // (INFRA89-B5).
        Err(error) => (
            Err(error),
            ObservedGroup::Unobservable("the child did not start".to_string()),
        ),
    }
}

/// Spawns a traced-run child with the containment this process was given, and returns the owner
/// without waiting for it.
///
/// Kept as one function so that a test which must take ownership of the processes first runs the
/// same containment decision as every other traced run (INFRA89-B6).
fn spawn_contained(program: &Path, root: &Path, arguments: &[&str]) -> Result<Supervised, String> {
    let command = contained_command(program, root, arguments);
    let decision = containment();
    Supervised::spawn(command, decision)
}

/// The command every traced-run helper builds, before any containment decision is applied.
///
/// Kept separate so a test can spawn it, take ownership of the processes it starts, and only then
/// block on it (INFRA89-B6).
fn contained_command(program: &Path, root: &Path, arguments: &[&str]) -> Command {
    let mut command = support::isolated(Command::new(program));
    command
        .args(arguments)
        .current_dir(root)
        .env("TRACEJIT_CACHE_DIR", root.join("cache"))
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        // The containment marker is harness state, never program state.
        .env_remove(CONTAINMENT);
    // SAFETY: the closure runs between `fork` and `exec`. It sets a signal disposition and mask and
    // allocates nothing, so it cannot deadlock on a lock another thread held at `fork`.
    unsafe {
        command.pre_exec(establish_signal_preconditions);
    }
    command
}

fn run(root: &Path, arguments: &[&str]) -> Output {
    match run_contained(&binary(), root, arguments, DEADLINE) {
        (Ok(output), _) => output,
        (Err(hang), _) => panic!("tracejit {arguments:?} did not complete: {hang}"),
    }
}

/// Runs one child under a deadline and returns its output, or fails and kills it.
fn bounded_output(
    command: Command,
    containment: Containment,
    deadline: Duration,
) -> Result<Output, String> {
    bounded_output_reporting(command, containment, deadline).0
}

/// As `bounded_output`, and also reports the containment the child was observed in.
///
/// The report survives a failed run, because the containment is decided at the spawn and the
/// failure is exactly the case the tests need to describe.
fn bounded_output_reporting(
    command: Command,
    containment: Containment,
    deadline: Duration,
) -> (Result<Output, String>, ObservedGroup) {
    match Supervised::spawn(command, containment) {
        Ok(mut supervised) => {
            let observed = supervised.observed();
            (supervised.finish(deadline), observed)
        }
        // No child existed, so no group was observed. This is not the requested containment
        // (INFRA89-B5).
        Err(error) => (
            Err(error),
            ObservedGroup::Unobservable("the child did not start".to_string()),
        ),
    }
}

/// Owns one child and works to kill and reap it, including when a test panics.
///
/// A bare `Child` is not enough: a `try_wait` error or a test assertion between the spawn and the
/// deadline could otherwise leave a running process behind, and a plain `wait` could block past the
/// advertised deadline. The `Drop` below continues that attempt across an unwind, and one
/// `CLEANUP_LIMIT` budget bounds the whole destructor, not each attempt (INFRA89-B2). Cleanup can
/// still fail: when it does, the outcome is reported, and the test fails unless it is already
/// unwinding. Nothing here is a guarantee that every descendant exits.
struct Supervised {
    child: Option<Child>,
    /// The process group this owner created, when it created one.
    group: Option<i32>,
    /// The group the child was actually found in, read from `/proc` after the spawn.
    observed: ObservedGroup,
    stdout: PathBuf,
    stderr: PathBuf,
    /// The capture directory this owner created, removed when the owner is dropped.
    capture: PathBuf,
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
        // SAFETY: `getpgrp` reads this process's group id, takes no argument and cannot fail.
        let parent_group = unsafe { libc::getpgrp() } as u32;
        if let Containment::NewGroup = containment {
            command.process_group(0);
        }
        let child = command
            .spawn()
            .map_err(|error| format!("could not start the child: {error}"))?;
        // The group to kill follows the request, so cleanup can never be weaker than what was
        // asked for; the reported value is what `/proc` shows, so a silent failure to create the
        // group is visible to the tests that check containment.
        let group = match containment {
            Containment::NewGroup => Some(child.id() as i32),
            Containment::Inherit => None,
        };
        let observed = observe_group(child.id(), parent_group);
        Ok(Self {
            child: Some(child),
            group,
            observed,
            stdout,
            stderr,
            capture,
        })
    }

    /// The group the child was observed in, which is not the one that was requested.
    fn observed(&self) -> ObservedGroup {
        self.observed.clone()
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
                    let cleanup = self.clean_up(
                        &format!("waiting for the child failed: {error}"),
                        CLEANUP_LIMIT,
                    );
                    return Err(cleanup);
                }
            }
            if started.elapsed() >= deadline {
                return Err(self.clean_up(
                    &format!(
                        "no exit within {deadline:?} of the spawn; that deadline covers only the \
                         interval from a successful spawn to the first observed exit, and \
                         diagnosis and cleanup follow it"
                    ),
                    CLEANUP_LIMIT,
                ));
            }
            thread::sleep(POLL);
        }
    }

    /// Kills the child, reaps it, and describes the failure, all within `budget`.
    ///
    /// Termination comes first and the process snapshot second, so the snapshot cannot delay the
    /// kill. The snapshot and the reap share one budget, so the whole call is bounded. Every failure
    /// is reported instead of discarded: a kill that did not deliver, a group that could not be
    /// signalled, and a child that could not be reaped inside the budget.
    fn clean_up(&mut self, reason: &str, budget: Duration) -> String {
        let started = Instant::now();
        let group = self.group;
        let Some(child) = self.child.as_mut() else {
            return format!("{reason}; the child had already been reaped");
        };
        let mut notes = Vec::new();
        if let Some(group) = group {
            // SAFETY: the negated pid names the group the child leads, and SIGKILL needs no cleanup.
            if unsafe { libc::kill(-group, libc::SIGKILL) } != 0 {
                let error = io::Error::last_os_error();
                // ESRCH means the group is already empty, which is the outcome we want.
                if error.raw_os_error() != Some(libc::ESRCH) {
                    notes.push(format!("process-group kill failed: {error}"));
                }
            }
        }
        let mut killed = true;
        match child.kill() {
            Ok(()) => {}
            // The child was already reaped, so there is nothing left to signal.
            Err(error) if error.kind() == io::ErrorKind::InvalidInput => {}
            Err(error) if error.raw_os_error() == Some(libc::ESRCH) => {}
            Err(error) => {
                killed = false;
                notes.push(format!("child kill failed: {error}"));
            }
        }
        let pid = child.id();
        let snapshot = process_tree(pid, budget.saturating_sub(started.elapsed()));
        // The owner keeps the child until the reap is confirmed: a failed reap stays owned, so a
        // second attempt is still possible.
        let reaped = match reap(child, budget.saturating_sub(started.elapsed())) {
            Ok(()) => true,
            Err(error) => {
                notes.push(error);
                false
            }
        };
        if reaped {
            self.child = None;
        }
        let termination = if killed { "killed" } else { "not killed" };
        let reaping = if reaped { "reaped" } else { "not reaped" };
        let mut message = format!(
            "{reason}. The child was {termination} and {reaping} within the {budget:?} cleanup \
             budget"
        );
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
            self.finish_cleanup();
        }
        // The capture directory is this owner's own temporary state, so it goes when the owner
        // does. Output has already been read by `finish` at this point.
        if let Err(error) = fs::remove_dir_all(&self.capture) {
            if error.kind() != io::ErrorKind::NotFound {
                eprintln!(
                    "phase13 signal test: could not remove the capture directory {}: {error}",
                    self.capture.display()
                );
            }
        }
    }
}

impl Supervised {
    /// The destructor body: one budget, at most two attempts, and a report for either outcome.
    fn finish_cleanup(&mut self) {
        // One budget covers the whole destructor, not one budget per attempt.
        let started = Instant::now();
        let first = self.clean_up(
            "the owner was dropped while its child was still running",
            CLEANUP_LIMIT,
        );
        if self.child.is_none() {
            // Report the outcome instead of discarding it (INFRA89-B2).
            eprintln!("phase13 signal test: {first}");
            return;
        }
        let remaining = CLEANUP_LIMIT.saturating_sub(started.elapsed());
        if remaining.is_zero() {
            // The first attempt used the whole budget, so a second one is not possible.
            let report = format!(
                "{first}\nthe {CLEANUP_LIMIT:?} cleanup budget is used up, so no second attempt \
                 was made"
            );
            eprintln!("phase13 signal test: {report}");
            if !std::thread::panicking() {
                panic!("a child could not be cleaned up: {report}");
            }
            return;
        }
        // The first attempt did not confirm the reap; try once more inside the same budget, and
        // report a success as clearly as a failure.
        let second = self.clean_up(
            "a second cleanup attempt after an unconfirmed reap",
            remaining,
        );
        if self.child.is_none() {
            eprintln!(
                "phase13 signal test: the second cleanup attempt reaped the child\n{first}\n\
                 {second}"
            );
            return;
        }
        let report = format!("{first}\n{second}");
        eprintln!("phase13 signal test: {report}");
        // A destructor cannot fail the test, but it must not stay quiet about a child it could not
        // clean up. While the thread is already unwinding, a second panic would abort.
        if !std::thread::panicking() {
            panic!("a child could not be cleaned up: {report}");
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

/// The fields of `/proc/<pid>/stat` after the command name, or why they could not be read.
///
/// Field 3 of the whole line is the state, so index 0 of this slice is field 3.
fn stat_fields_after_command(pid: u32) -> Result<Vec<String>, String> {
    let stat = fs::read_to_string(format!("/proc/{pid}/stat"))
        .map_err(|error| format!("could not read /proc/{pid}/stat: {error}"))?;
    let rest = stat
        .rsplit(')')
        .next()
        .ok_or_else(|| format!("/proc/{pid}/stat has no fields after the command name"))?;
    Ok(rest.split_whitespace().map(str::to_string).collect())
}

/// The process group of `pid`, read from `/proc/<pid>/stat` field 5.
///
/// A failure is an error and not a default: the caller must be able to tell an unobserved group
/// from an observed one (INFRA89-B5).
fn process_group_of(pid: u32) -> Result<u32, String> {
    stat_fields_after_command(pid)?
        .get(2)
        .ok_or_else(|| format!("/proc/{pid}/stat has no group field"))?
        .parse::<u32>()
        .map_err(|_| format!("/proc/{pid}/stat has no numeric group field"))
}

/// The group the child was actually found in, or why it could not be read.
///
/// Nothing here falls back to the requested containment: an unreadable `/proc` is unobservable, and
/// a group that is neither the child's own nor the parent's is reported as unexpected, so no test
/// can claim a containment that nobody observed (INFRA89-B5).
fn observe_group(pid: u32, parent_group: u32) -> ObservedGroup {
    match process_group_of(pid) {
        Err(why) => ObservedGroup::Unobservable(why),
        Ok(group) if group == pid => ObservedGroup::Own,
        Ok(group) if group == parent_group => ObservedGroup::Parent(group),
        Ok(group) => ObservedGroup::Other(group),
    }
}

fn read_output(path: &Path) -> Result<Vec<u8>, String> {
    fs::read(path)
        .map_err(|error| format!("could not read captured output {}: {error}", path.display()))
}

/// A best-effort snapshot of the process tree below `root`, taken within `within`.
///
/// Children are listed per thread, so a process started by any thread is found while it exists. The
/// walk can still miss a process that exits or is re-parented during it, so treat this as evidence,
/// not as an authoritative inventory. The walk stops when `within` is used up, because it shares the
/// cleanup budget it is given (INFRA89-B2).
fn process_tree(root: u32, within: Duration) -> String {
    let started = Instant::now();
    let mut report = Vec::new();
    let mut seen = HashSet::new();
    let mut pending = vec![root];
    while let Some(pid) = pending.pop() {
        if started.elapsed() >= within {
            report.push(format!("<snapshot stopped after {within:?}>"));
            break;
        }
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
    command
        .arg("-O1")
        .arg("-o")
        .arg(&program)
        .arg(&source)
        .env_remove(CONTAINMENT);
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
            // Establish the adverse condition deliberately, and fail if any step is refused: a
            // probe that silently starts in a friendly state would prove nothing.
            for signal in [libc::SIGINT, libc::SIGQUIT] {
                if libc::signal(signal, libc::SIG_IGN) == libc::SIG_ERR {
                    return Err(io::Error::last_os_error());
                }
            }
            let mut blocked: libc::sigset_t = std::mem::zeroed();
            if libc::sigemptyset(&mut blocked as *mut libc::sigset_t) != 0
                || libc::sigaddset(&mut blocked as *mut libc::sigset_t, libc::SIGHUP) != 0
                || libc::sigprocmask(libc::SIG_BLOCK, &blocked, std::ptr::null_mut()) != 0
            {
                return Err(io::Error::last_os_error());
            }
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
    // The nested run gets its own containment group, and the marker names this process so the
    // nested helpers can verify they really are inside that group before keeping it.
    command.env(CONTAINMENT, std::process::id().to_string());
    // SAFETY: the closure runs between `fork` and `exec`. It sets signal dispositions and
    // allocates nothing.
    unsafe {
        command.pre_exec(|| {
            for signal in [libc::SIGINT, libc::SIGQUIT] {
                if libc::signal(signal, libc::SIG_IGN) == libc::SIG_ERR {
                    return Err(io::Error::last_os_error());
                }
            }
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
fn read_pid(path: &Path) -> Result<u32, String> {
    let started = Instant::now();
    loop {
        if let Ok(text) = fs::read_to_string(path) {
            if let Ok(pid) = text.trim().parse::<u32>() {
                return Ok(pid);
            }
        }
        if started.elapsed() >= Duration::from_secs(10) {
            return Err(format!("no pid was written to {}", path.display()));
        }
        thread::sleep(POLL);
    }
}

/// Reads a pid and takes ownership of it at once, reporting when that cannot be done.
///
/// The guard is passed in so the diagnostic outlives the panic: a process whose number is unknown is
/// a cleanup obligation the test could not establish (INFRA89-B6).
fn pid_or_report(path: &Path, guard: &mut KillOnDrop, label: &str) -> u32 {
    match read_pid(path) {
        Ok(pid) => {
            guard.add(pid);
            pid
        }
        Err(why) => {
            guard.record_unestablished(format!("{label}: {why}"));
            panic!("{label} was not identified, so its cleanup is not established: {why}");
        }
    }
}

/// What `/proc` says about a pid.
///
/// `Gone` is a confirmed exit and the only outcome that proves a process was reaped. `Zombie` means
/// it is not running but its new parent has not reaped it. `Unobservable` confirms nothing, so it is
/// never treated as an exit (INFRA89-B5).
#[derive(Clone, Debug, PartialEq)]
enum Observation {
    Gone,
    Zombie,
    Running,
    Unobservable(String),
}

fn observe(pid: u32) -> Observation {
    let stat = match fs::read_to_string(format!("/proc/{pid}/stat")) {
        Ok(stat) => stat,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Observation::Gone,
        Err(error) => return Observation::Unobservable(error.to_string()),
    };
    let state = stat
        .rsplit(')')
        .next()
        .and_then(|rest| rest.split_whitespace().next())
        .unwrap_or("");
    match state {
        "Z" | "X" | "x" => Observation::Zombie,
        _ => Observation::Running,
    }
}

/// Waits until the pid is confirmed gone or is a zombie, and returns which.
fn wait_not_running(pid: u32, within: Duration) -> Result<Observation, String> {
    let started = Instant::now();
    loop {
        let last = match observe(pid) {
            Observation::Gone => return Ok(Observation::Gone),
            Observation::Zombie => return Ok(Observation::Zombie),
            other => other,
        };
        if started.elapsed() >= within {
            return Err(format!("pid {pid} was {last:?} after {within:?}"));
        }
        thread::sleep(POLL);
    }
}

/// Requires a confirmed reap, not merely a process that stopped running.
fn assert_reaped(pid: u32, label: &str, within: Duration, context: &str) {
    match wait_not_running(pid, within) {
        Ok(Observation::Gone) => {}
        Ok(other) => panic!("{label} {pid} was {other:?}, not reaped: {context}"),
        Err(detail) => panic!("{label} was still running: {detail}: {context}"),
    }
}

/// Accepts a confirmed exit or a zombie, and reports which, so neither is called a reap.
fn assert_not_running(pid: u32, label: &str, within: Duration, context: &str) -> Observation {
    match wait_not_running(pid, within) {
        Ok(observation) => observation,
        Err(detail) => panic!("{label} was still running: {detail}: {context}"),
    }
}

/// A handle the kernel will not let us use on another process.
///
/// A number can name a different process later, and a start-time check does not make the following
/// `kill` atomic with it. A pidfd is bound to one process when it is opened, and the kernel then
/// refuses to signal through it once that process has exited, so no signal can reach a stranger
/// (INFRA89-B6).
enum ProcessHandle {
    /// A descriptor bound to the process when the guard took ownership of it.
    Pidfd(OwnedFd),
    /// The process was already gone when ownership was taken.
    Gone,
    /// No pidfd is available, so no safe termination is possible and none is attempted.
    Unavailable(String),
}

impl ProcessHandle {
    /// Opens a handle for `pid`, or records why one cannot be opened.
    fn open(pid: u32) -> Self {
        // SAFETY: `pidfd_open` takes a pid and flags and returns a new descriptor or -1. It borrows
        // nothing, and the descriptor is owned from here on.
        let fd = unsafe {
            libc::syscall(
                libc::SYS_pidfd_open as libc::c_long,
                pid as libc::c_long,
                0 as libc::c_long,
            )
        };
        if fd >= 0 {
            // SAFETY: the call returned a fresh descriptor that nothing else owns.
            return Self::Pidfd(unsafe { OwnedFd::from_raw_fd(fd as libc::c_int) });
        }
        let error = io::Error::last_os_error();
        if error.raw_os_error() == Some(libc::ESRCH) {
            Self::Gone
        } else {
            Self::Unavailable(error.to_string())
        }
    }

    /// Sends `SIGKILL` through the handle. `Ok(false)` means the process had already exited.
    fn terminate(&self) -> Result<bool, String> {
        let fd = match self {
            Self::Pidfd(fd) => fd,
            Self::Gone => return Ok(false),
            Self::Unavailable(why) => {
                return Err(format!(
                    "no pidfd was available, so termination was refused: {why}"
                ))
            }
        };
        // SAFETY: `pidfd_send_signal` reads a descriptor this guard owns. The kernel applies the
        // identity check, so no process that merely reused the number can be signalled.
        let sent = unsafe {
            libc::syscall(
                libc::SYS_pidfd_send_signal as libc::c_long,
                fd.as_raw_fd() as libc::c_long,
                libc::SIGKILL as libc::c_long,
                std::ptr::null::<libc::siginfo_t>(),
                0 as libc::c_long,
            )
        };
        if sent < 0 {
            let error = io::Error::last_os_error();
            if error.raw_os_error() == Some(libc::ESRCH) {
                // The handle is exact, so an exited process is the outcome the test wants.
                return Ok(false);
            }
            return Err(format!("the pidfd could not be signalled: {error}"));
        }
        Ok(true)
    }

    /// Waits until the handle reports exit, within `within`.
    fn wait_exit(&self, pid: u32, within: Duration) -> Result<(), String> {
        let Self::Pidfd(fd) = self else {
            // Without a descriptor only observation is possible. Nothing is signalled with a
            // number, so this cannot terminate the wrong process.
            return wait_not_running(pid, within).map(|_| ());
        };
        let started = Instant::now();
        loop {
            let mut polled = libc::pollfd {
                fd: fd.as_raw_fd(),
                events: libc::POLLIN,
                revents: 0,
            };
            // SAFETY: `poll` reads one `pollfd` this frame owns and writes its `revents` field.
            let ready = unsafe { libc::poll(&mut polled, 1, 0) };
            if ready > 0 {
                return Ok(());
            }
            if ready < 0 {
                let error = io::Error::last_os_error();
                if error.kind() != io::ErrorKind::Interrupted {
                    return Err(format!("polling the pidfd failed: {error}"));
                }
            }
            if started.elapsed() >= within {
                return Err(format!("the process did not exit within {within:?}"));
            }
            thread::sleep(POLL);
        }
    }
}

/// Kills owned processes on every path, including a failed assertion.
///
/// The cleanup regressions deliberately start processes that must not survive. The guard is created
/// before the first fallible operation on the processes it owns, so an assertion that fails first
/// cannot leave one running. Ownership is a pidfd opened while the process exists, so termination
/// cannot reach a process that merely reused the number; when no handle can be opened, the guard
/// refuses to terminate and reports that (INFRA89-B6).
struct KillOnDrop {
    owned: Vec<(u32, ProcessHandle)>,
    /// Why ownership could not be taken. This stays a failure even if a later assertion passes.
    unestablished: Vec<String>,
}

impl KillOnDrop {
    fn empty() -> Self {
        Self {
            owned: Vec::new(),
            unestablished: Vec::new(),
        }
    }

    /// Takes ownership of `pid` as soon as its number is known.
    fn add(&mut self, pid: u32) {
        self.owned.push((pid, ProcessHandle::open(pid)));
    }

    /// Records an obligation the guard could not take on.
    fn record_unestablished(&mut self, why: String) {
        self.unestablished.push(why);
    }

    /// Gives up the obligation to kill a process that is already confirmed gone.
    ///
    /// The diagnostics are kept: a failure to establish cleanup is still a failure (INFRA89-B6).
    fn disarm(mut self) {
        self.owned.clear();
    }
}

impl Drop for KillOnDrop {
    fn drop(&mut self) {
        let mut notes = std::mem::take(&mut self.unestablished);
        for (pid, handle) in &self.owned {
            match handle.terminate() {
                Ok(true) => {}
                // It had already exited; the handle checked that, not a number.
                Ok(false) => continue,
                Err(why) => {
                    notes.push(format!("pid {pid}: {why}"));
                    continue;
                }
            }
            if let Err(why) = handle.wait_exit(*pid, Duration::from_secs(5)) {
                notes.push(format!("pid {pid}: {why}"));
            }
        }
        if notes.is_empty() {
            return;
        }
        let report = format!(
            "phase13 signal test: cleanup was not established: {}",
            notes.join("; ")
        );
        eprintln!("{report}");
        if !std::thread::panicking() {
            panic!("{report}");
        }
    }
}

/// The outer boundary must reach a worker that a same-group child started (INFRA89-B1).
///
/// The child starts a worker without a new group and then stalls itself; both must be gone when the
/// helper returns. This covers an ordinary timeout; the containment probe below covers the real
/// selection of containment.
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
    // Supervise the child first, then take ownership of each process it starts as soon as its pid
    // exists, before the blocking deadline call can let it exit and give its number away. The guard
    // therefore exists before every assertion (INFRA89-B6).
    let mut owner = Supervised::spawn(command, Containment::NewGroup).expect("the child starts");
    let mut guard = KillOnDrop::empty();
    let middle_pid = pid_or_report(&middle, &mut guard, "the stalled middle process");
    let worker_pid = pid_or_report(&worker, &mut guard, "the worker started by the child");
    let error = owner
        .finish(Duration::from_secs(1))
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
    assert_ne!(middle_pid, worker_pid, "the worker is a separate process");
    assert_reaped(
        middle_pid,
        "the stalled middle process",
        Duration::from_secs(10),
        &error,
    );
    let observed = assert_not_running(
        worker_pid,
        "the worker started by the child",
        Duration::from_secs(10),
        &error,
    );
    guard.disarm();
    assert!(
        observed == Observation::Gone || observed == Observation::Zombie,
        "the worker must not be running: {observed:?}"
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
    let mut command = Command::new("sh");
    command.arg("-c").arg(&script);
    let owner = Supervised::spawn(command, Containment::NewGroup).expect("the child starts");
    // Own both processes, and hold the guard, before the assertion and the unwind that follow.
    let mut guard = KillOnDrop::empty();
    let middle_pid = pid_or_report(&middle, &mut guard, "the middle process");
    let worker_pid = pid_or_report(&worker, &mut guard, "the worker");
    // The owner dies inside the panic, so the owner's cleanup and this guard protect them.
    let outcome = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        let _owner = owner;
        panic!("deliberate failure while the child runs");
    }));
    assert!(outcome.is_err(), "the deliberate panic is expected");
    assert_reaped(
        middle_pid,
        "the middle process",
        Duration::from_secs(10),
        "after a panicking owner",
    );
    assert_not_running(
        worker_pid,
        "the worker",
        Duration::from_secs(10),
        "after a panicking owner",
    );
    guard.disarm();
}

/// The containment decision this helper makes, and proof that a new group contains a grandchild.
///
/// Run as a normal test this is the top-level case. The nested regression below runs it again from
/// a nested position, with a valid marker and with stray ones, and reads the two lines it prints.
#[test]
fn the_containment_decision_is_verified_and_contains_a_stalled_grandchild() {
    let decision = containment();
    let root = tempdir("containment-probe");
    let worker = root.join("worker.pid");
    let script = format!(
        "sh -c 'echo $$ > {}; exec sleep 300' & exec sleep 300",
        worker.display()
    );
    // Spawn through the same helper the traced runs use, take ownership of the successor, and only
    // then block: the identity is taken while the process exists (INFRA89-B6).
    let mut owner =
        spawn_contained(Path::new("sh"), &root, &["-c", &script]).expect("the child starts");
    let group = owner.observed();
    let mut guard = KillOnDrop::empty();
    let worker_pid = pid_or_report(&worker, &mut guard, "the stalled grandchild");
    let error = owner
        .finish(Duration::from_secs(1))
        .expect_err("a stalled child must not finish");
    assert!(
        error.contains("no exit within"),
        "the failure must name the deadline: {error}"
    );
    // The decision and the group `/proc` shows must agree. An unreadable `/proc` or an unexpected
    // third group fails, so this probe cannot pass on the containment the tested code asked for
    // (INFRA89-B5).
    match (&group, decision) {
        (ObservedGroup::Own, Containment::NewGroup) => {}
        (ObservedGroup::Parent(_), Containment::Inherit) => {}
        (observed @ ObservedGroup::Unobservable(_), _) => panic!(
            "containment is not verified because {}: {error}",
            observed.detail()
        ),
        (observed @ ObservedGroup::Other(_), _) => {
            panic!(
                "{}, so containment is not verified: {error}",
                observed.detail()
            )
        }
        (observed, decision) => panic!(
            "containment was chosen as {} but the child was observed as {}: {}",
            decision.label(),
            observed.label(),
            error
        ),
    }
    let grandchild = match decision {
        // The group is this run's to kill, so the grandchild must die with it. A survivor here
        // means containment was silently weakened.
        Containment::NewGroup => {
            assert_not_running(
                worker_pid,
                "the stalled grandchild",
                Duration::from_secs(10),
                &error,
            );
            guard.disarm();
            "gone"
        }
        // An enclosing supervisor owns this group and kills it; this run may only kill its direct
        // child. Kill the grandchild here so a probe run without such a supervisor cannot leave it.
        Containment::Inherit => {
            drop(guard);
            assert_not_running(
                worker_pid,
                "the stalled grandchild after local cleanup",
                Duration::from_secs(10),
                &error,
            );
            "left-to-enclosing-supervisor"
        }
    };
    println!("decision={}", decision.label());
    println!("group={}", group.label());
    println!("grandchild={grandchild}");
}

/// The nested containment decision is established and verified, not read off the environment.
///
/// The probe runs through the same helper the traced runs use, so it shows which containment the
/// real code selects. A marker that does not name this process and match a group this process leads
/// must not switch containment off (INFRA89-B4, INFRA89-B5).
#[test]
fn nested_containment_is_established_and_a_stray_marker_is_rejected() {
    let probe_path = std::env::current_exe().expect("the test binary is known");
    let probe = "the_containment_decision_is_verified_and_contains_a_stalled_grandchild";
    let own_pid = std::process::id().to_string();

    // The form this harness produces: this process created a group for the child and names itself.
    let nested = run_probe(&probe_path, probe, &own_pid, Containment::NewGroup);
    assert_eq!(
        nested.decision, "inherit",
        "a marker that matches the parent and the group must be honoured: {}",
        nested.report
    );
    assert_eq!(
        nested.group, "parent",
        "a nested run must not create a second group of its own: {}",
        nested.report
    );

    // A marker inherited from a launcher names another process, so it must be ignored.
    let stray = run_probe(&probe_path, probe, "0", Containment::NewGroup);
    assert_eq!(
        stray.decision, "new-group",
        "a stray marker must not change containment: {}",
        stray.report
    );
    assert_eq!(
        stray.group, "own",
        "a stray marker must leave this run owning a group: {}",
        stray.report
    );
    assert_eq!(stray.grandchild, "gone", "{}", stray.report);

    // An empty marker is evidence of nothing either.
    let empty = run_probe(&probe_path, probe, "", Containment::NewGroup);
    assert_eq!(
        empty.decision, "new-group",
        "an empty marker must not change containment: {}",
        empty.report
    );
    assert_eq!(
        empty.group, "own",
        "an empty marker must leave this run owning a group: {}",
        empty.report
    );
    assert_eq!(empty.grandchild, "gone", "{}", empty.report);

    // The dangerous case: the marker names this process, but the launcher did *not* create a group
    // for the child, so the child does not lead a group and must not rely on one.
    let uncontained = run_probe(&probe_path, probe, &own_pid, Containment::Inherit);
    assert_eq!(
        uncontained.decision, "new-group",
        "a marker without a group of our own must not be honoured: {}",
        uncontained.report
    );
    assert_eq!(
        uncontained.group, "own",
        "this run must still own a group to kill: {}",
        uncontained.report
    );
    assert_eq!(uncontained.grandchild, "gone", "{}", uncontained.report);
}

struct ProbeReport {
    decision: String,
    group: String,
    grandchild: String,
    report: String,
}

fn run_probe(probe_path: &Path, name: &str, marker: &str, containment: Containment) -> ProbeReport {
    let mut command = Command::new(probe_path);
    command
        .args([name, "--exact", "--nocapture"])
        .env(CONTAINMENT, marker);
    let output = bounded_output(command, containment, NESTED_DEADLINE)
        .unwrap_or_else(|hang| panic!("the containment probe did not finish: {hang}"));
    let report = format!(
        "{}{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(
        output.status.success(),
        "the containment probe failed: {report}"
    );
    ProbeReport {
        decision: line_value(&report, "decision="),
        group: line_value(&report, "group="),
        grandchild: line_value(&report, "grandchild="),
        report,
    }
}

fn line_value(report: &str, prefix: &str) -> String {
    report
        .lines()
        .find_map(|line| line.trim().strip_prefix(prefix))
        .unwrap_or_else(|| panic!("no `{prefix}` line in {report}"))
        .trim()
        .to_string()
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
