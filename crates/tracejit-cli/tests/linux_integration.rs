#![cfg(all(target_os = "linux", target_arch = "x86_64"))]

use serde_json::Value;
use std::fs;
use std::fs::File;
use std::io::{Seek, SeekFrom, Write};
use std::os::fd::{AsRawFd, FromRawFd};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::time::{Duration, Instant};

fn tracejit() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

/// Whether this host lets the classifier verify an output's filesystem identity.
///
/// Recorded output reuse needs an allowlisted filesystem type and a readable mount id mapping.
/// A filesystem outside the allowlist is refused, and so is a kernel that cannot answer the
/// id-mapping question at all (the supported-mask answer arrived in Linux 6.15). Both refusals are
/// part of the fail-closed contract, so a test that asserts positive reuse has no meaning there:
/// it reports SKIP instead of asserting an outcome the contract deliberately withholds. The
/// refusal tests keep running on such a host; only the positive-reuse assertions skip.
fn output_filesystem_is_verifiable() -> bool {
    let Ok(directory) = tempfile::tempdir() else {
        return false;
    };
    tracejit_guards::filesystem_identity(directory.path())
        .map(|identity| {
            tracejit_guards::supported_filesystem(&identity)
                && identity.idmap == tracejit_effects::MountIdMapping::Absent
        })
        .unwrap_or(false)
}

fn compile_fixture(directory: &Path) -> PathBuf {
    let source =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/fixture_driver.c");
    let binary = directory.join("fixture-driver");
    let status = Command::new("cc")
        .args(["-O2", "-Wall", "-Wextra", "-Werror"])
        .arg("-pthread")
        .arg(source)
        .arg("-o")
        .arg(&binary)
        .status()
        .expect("C compiler must be available");
    assert!(status.success(), "fixture compilation failed");
    let interpreter = directory.join("fixture-interpreter");
    fs::copy(&binary, &interpreter).unwrap();
    let script = directory.join("fixture-script");
    fs::write(
        &script,
        format!(
            "#!{} script_interpreter\nfixture body\n",
            interpreter.display()
        ),
    )
    .unwrap();
    let mut permissions = fs::metadata(&script).unwrap().permissions();
    std::os::unix::fs::PermissionsExt::set_mode(&mut permissions, 0o700);
    fs::set_permissions(&script, permissions).unwrap();
    binary
}

fn workspace(directory: &Path) {
    fs::write(directory.join("input.txt"), b"input one\n").unwrap();
    #[cfg(unix)]
    std::os::unix::fs::symlink("input.txt", directory.join("input-link")).unwrap();
}

/// Marks every descriptor the harness did not hand to this child close-on-exec, **in the child**.
///
/// TraceJIT correctly refuses reuse when a non-CLOEXEC descriptor above stderr reaches the traced
/// child, so a descriptor this test process inherited from cargo, the shell or a CI runner makes
/// every ordinary integration test refuse. GitHub Actions hands the test process descriptors (142
/// and 145 in run `44235001207`) that no test created, no test owns, and no test can know about.
///
/// The sweep runs in `pre_exec`: after `fork`, before `exec`, in a child with exactly one thread
/// and a private copy of the descriptor table. That placement is the whole correctness argument.
///
/// * It cannot touch a descriptor belonging to an unrelated test or thread, because the parent's
///   table is not involved: the child owns its copy and is the only process that observes the
///   change. No lock, and no coordination with `std::process`, is required.
/// * `close_range(…, CLOSE_RANGE_CLOEXEC)` is one kernel call, so there is no
///   `F_GETFD`/`F_SETFD` window in which a slot could be closed and reused, and it reaches every
///   descriptor the process can own rather than a fixed 3..1023 range.
/// * It closes nothing. Every descriptor stays open and valid for the process that owns it; it
///   merely drops it from the `exec`. `Command`'s own spawn-error and stdio pipes are created
///   close-on-exec already and are installed with `dup2`, which clears the flag on the new
///   standard descriptors, so marking them again is a no-op.
///
/// This replaced a process-wide scan of descriptors 3..1023 run from a `Once` during normal
/// parallel test execution. That scan mutated descriptors owned by unrelated live threads, could
/// change another thread's intended child inheritance, could not reach descriptors above 1023, and
/// had a window between the flag query and the update.
fn without_inherited_descriptors(command: &mut Command) {
    let limit = descriptor_limit();
    // SAFETY: the closure runs between fork and exec in the child. It issues only the
    // `close_range`/`fcntl` syscalls, allocates nothing and takes no lock, so it is
    // async-signal-safe and cannot interact with a lock another thread held at `fork`.
    unsafe {
        command.pre_exec(move || {
            mark_above_stderr_close_on_exec(limit);
            Ok(())
        });
    }
}

/// Sets `FD_CLOEXEC` on every descriptor at or above 3 in the calling process.
///
/// Called only from `pre_exec`, where the calling process is the freshly forked child.
fn mark_above_stderr_close_on_exec(limit: u32) {
    let first = 3_u32;
    // SAFETY: `close_range` rewrites descriptor flags and borrows no memory from Rust.
    let flagged = unsafe {
        libc::syscall(
            libc::SYS_close_range,
            first,
            u32::MAX,
            libc::CLOSE_RANGE_CLOEXEC,
        )
    };
    if flagged == 0 {
        return;
    }
    // `close_range` arrived in Linux 5.9 and `CLOSE_RANGE_CLOEXEC` in 5.11. On an older kernel the
    // loop is still race-free for the same reason the syscall is: it runs in the forked child,
    // which has one thread, so no slot can be closed or reused between `F_GETFD` and `F_SETFD`.
    // It walks to `RLIMIT_NOFILE`, above which no descriptor can exist, so nothing escapes it.
    for fd in first..limit {
        let fd = fd as i32;
        // SAFETY: F_GETFD/F_SETFD only read or set descriptor flags; EBADF means an empty slot.
        let flags = unsafe { libc::fcntl(fd, libc::F_GETFD) };
        if flags < 0 || flags & libc::FD_CLOEXEC != 0 {
            continue;
        }
        // SAFETY: the descriptor is open, so its descriptor flags can be updated.
        unsafe {
            libc::fcntl(fd, libc::F_SETFD, flags | libc::FD_CLOEXEC);
        }
    }
}

/// The first descriptor number that cannot exist in this process.
///
/// Read before the fork: the fallback sweep has to reach the highest possible descriptor, and
/// resolving `RLIM_INFINITY` means reading `/proc/sys/fs/nr_open`, which the child must not do
/// because it is not async-signal-safe.
fn descriptor_limit() -> u32 {
    let mut limit = libc::rlimit {
        rlim_cur: 0,
        rlim_max: 0,
    };
    // SAFETY: getrlimit writes the limits into the struct it is given.
    if unsafe { libc::getrlimit(libc::RLIMIT_NOFILE, &mut limit) } != 0 {
        return 1 << 20;
    }
    let limit = if limit.rlim_cur == libc::RLIM_INFINITY {
        fs::read_to_string("/proc/sys/fs/nr_open")
            .ok()
            .and_then(|value| value.trim().parse::<u64>().ok())
            .unwrap_or(1 << 20)
    } else {
        limit.rlim_cur
    };
    u32::try_from(limit).unwrap_or(u32::MAX).max(1 << 10)
}

/// Serialises the tests that both compile C and depend on a measured wall-clock threshold.
///
/// `auto_admission_skips_short_commands_and_caches_expensive_ones` decides by timing the direct
/// run; a concurrent compilation can push a short command over its 6 ms threshold and change the
/// decision for reasons that have nothing to do with the policy under test.
///
/// Poisoning is recovered rather than propagated. The guarded value is `()`: this lock orders
/// execution and protects no data, so there is no state that could be left inconsistent and
/// nothing a poisoned guard could hide. Propagating the poison would instead turn one real panic
/// into one failure plus a `PoisonError` panic in every later test that needs the lock, burying
/// the original defect. libtest still reports the test that actually panicked.
fn serial_timing_lock() -> std::sync::MutexGuard<'static, ()> {
    static LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());
    LOCK.lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
}

/// Runs one `#[test]` body in its own process and returns false in the parent.
///
/// Tests that deliberately leave a non-CLOEXEC descriptor open must not run beside tests that
/// spawn TraceJIT from the same process: the sibling's child inherits the descriptor and the
/// product correctly refuses it, which looks like a spurious failure. Re-executing this test
/// binary with `--exact` gives the test an otherwise empty descriptor table, so the behaviour it
/// asserts is its own and cannot affect any other test.
fn run_in_isolated_process(name: &str) -> bool {
    if std::env::var_os("TRACEJIT_ISOLATED_TEST_CHILD").is_some() {
        return true;
    }
    let executable = std::env::current_exe().expect("current test executable");
    let mut command = Command::new(executable);
    command
        .args(["--exact", name, "--nocapture", "--test-threads=1"])
        .env("TRACEJIT_ISOLATED_TEST_CHILD", "1");
    without_inherited_descriptors(&mut command);
    let output = command
        .output()
        .expect("re-execute the test binary for an isolated case");
    assert!(
        output.status.success(),
        "isolated case {name} failed: status {:?}\nstdout:\n{}\nstderr:\n{}",
        output.status.code(),
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    false
}

/// Re-executes this test binary with `descriptors` open **and inheritable**, the way a CI runner
/// hands descriptors to the harness, and returns false in the parent.
///
/// The descriptors are installed with `dup2` in `pre_exec`, so they cross a real `exec` into the
/// new process: the reproduction does not depend on whatever a particular runner happens to leave
/// open, and the numbers (including one above the old 1023 sweep) are exact.
fn run_in_process_inheriting(name: &str, descriptors: &[i32]) -> bool {
    if std::env::var_os("TRACEJIT_ISOLATED_TEST_CHILD").is_some() {
        return true;
    }
    let executable = std::env::current_exe().expect("current test executable");
    let source = File::open("/dev/null").expect("/dev/null must be available");
    let source_fd = source.as_raw_fd();
    let numbers = descriptors.to_vec();
    let recorded = descriptors
        .iter()
        .map(i32::to_string)
        .collect::<Vec<_>>()
        .join(",");
    let mut command = Command::new(executable);
    command
        .args(["--exact", name, "--nocapture", "--test-threads=1"])
        .env("TRACEJIT_ISOLATED_TEST_CHILD", "1")
        .env("TRACEJIT_INHERITED_TEST_DESCRIPTORS", &recorded);
    // First mark unrelated runner descriptors CLOEXEC in the forked child. The
    // subsequent pre_exec hook deliberately reinstates only the test descriptors.
    // This retains the exact high-descriptor assertion without allowing an unrelated
    // runner descriptor to mask it in the first-refusal diagnostic.
    without_inherited_descriptors(&mut command);
    // SAFETY: pre_exec runs between fork and exec; dup2/fcntl are async-signal-safe and the source
    // descriptor stays open in the parent until the child has exec'd.
    unsafe {
        command.pre_exec(move || {
            for number in &numbers {
                if libc::dup2(source_fd, *number) < 0 {
                    return Err(std::io::Error::last_os_error());
                }
                // dup2 already clears FD_CLOEXEC on the new descriptor; state it so the
                // reproduction cannot silently become inheritable-descriptor-free.
                if libc::fcntl(*number, libc::F_SETFD, 0) < 0 {
                    return Err(std::io::Error::last_os_error());
                }
            }
            Ok(())
        });
    }
    let output = command
        .output()
        .expect("re-execute the test binary with inherited descriptors");
    assert!(
        output.status.success(),
        "isolated case {name} failed: status {:?}\nstdout:\n{}\nstderr:\n{}",
        output.status.code(),
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    false
}

/// Marks a descriptor the harness hands to a child as close-on-exec.
///
/// The sweep in [`without_inherited_descriptors`] already covers the file itself; keeping its
/// descriptor close-on-exec states that the harness only means to pass it as stdio.
fn set_cloexec(file: &File) {
    // SAFETY: fcntl operates on a live descriptor owned by `file`.
    let flags = unsafe { libc::fcntl(file.as_raw_fd(), libc::F_GETFD) };
    assert!(flags >= 0, "F_GETFD failed");
    // SAFETY: the same live descriptor accepts F_SETFD with the existing flags plus CLOEXEC.
    let result = unsafe { libc::fcntl(file.as_raw_fd(), libc::F_SETFD, flags | libc::FD_CLOEXEC) };
    assert_eq!(result, 0, "F_SETFD failed");
}

/// A `tracejit` invocation whose child cannot see a descriptor the harness did not hand it.
fn tracejit_command() -> Command {
    let mut command = Command::new(tracejit());
    // Reuse is opt-in since the corrective default; these tests exercise the reuse path.
    command.env("TRACEJIT_ADMISSION", "always");
    without_inherited_descriptors(&mut command);
    command
}

fn invoke(cache: &Path, args: &[&str], extra_env: Option<(&str, &str)>) -> Output {
    match extra_env {
        Some(pair) => invoke_with_env(cache, args, &[pair]),
        None => invoke_with_env(cache, args, &[]),
    }
}

/// Reuse is opt-in since the corrective default, and the flag has to follow the subcommand, so the
/// harness splices it into the argument list instead of setting it on the builder beforehand.
fn with_admission<'a>(args: &'a [&'a str]) -> Vec<&'a str> {
    let mut out = args.to_vec();
    if out.first() == Some(&"run") && !out.contains(&"--admission") {
        out.insert(1, "--admission");
        out.insert(2, "always");
    }
    out
}

/// [`invoke`] with any number of extra environment variables.
fn invoke_with_env(cache: &Path, args: &[&str], extra_env: &[(&str, &str)]) -> Output {
    let mut command = tracejit_command();
    command
        .args(with_admission(args))
        .env("TRACEJIT_CACHE_DIR", cache)
        // glibc seeds tcache with getrandom on first allocation. Disable tcache for these
        // syscall-classification fixtures so only fixture-requested randomness is observed.
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0");
    for (key, value) in extra_env {
        command.env(key, value);
    }
    command.output().unwrap()
}

/// GNU build ID of the runtime libc this host's dynamic linker resolves.
///
/// The `allocator-entropy-v1` contract admits exactly one audited build (build ID, call site,
/// destination and instruction bytes). A runner image whose libc was patched between image
/// rollouts is *legitimately* refused, which is the fail-closed behaviour itself; a contract test
/// that asserts a controlled HIT must therefore first establish that this runtime is the audited
/// one. `ci.yml` publishes this ID as a notice annotation on every run.
fn runtime_libc_build_id() -> Option<String> {
    [
        "/lib/x86_64-linux-gnu/libc.so.6",
        "/usr/lib/x86_64-linux-gnu/libc.so.6",
    ]
    .iter()
    .find_map(|path| tracejit_effects::elf_build_id(Path::new(path)))
}

/// Like [`invoke`], but the child keeps this process's descriptor table exactly as it is.
///
/// Only the inherited-descriptor regressions use this: they must present TraceJIT with a descriptor
/// this process deliberately holds, which sanitising the child would remove.
fn invoke_inheriting(cache: &Path, args: &[&str]) -> Output {
    Command::new(tracejit())
        .env("TRACEJIT_ADMISSION", "always")
        .args(with_admission(args))
        .env("TRACEJIT_CACHE_DIR", cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        .output()
        .unwrap()
}

/// Like [`invoke`], but with an explicit workload cwd.
///
/// CI runners often leave non-CLOEXEC descriptors above stderr; TraceJIT correctly refuses
/// reuse when those are inherited. The child is swept close-on-exec (see
/// [`without_inherited_descriptors`]) so the intended syscall path (O_TMPFILE, fcntl, renameat2, …)
/// is what produces Unknown — not the inherited-fd preflight.
fn invoke_in_workdir(cache: &Path, work: &Path, args: &[&str]) -> Output {
    let mut command = tracejit_command();
    command
        .args(with_admission(args))
        .current_dir(work)
        .env("TRACEJIT_CACHE_DIR", cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0");
    command.output().unwrap()
}

fn analyze_case(binary: &Path, directory: &Path, case: &str) -> Value {
    let output = invoke(
        &directory.join("cache"),
        &[
            "analyze",
            "--json",
            "--",
            binary.to_str().unwrap(),
            case,
            directory.to_str().unwrap(),
        ],
        None,
    );
    serde_json::from_slice(&output.stdout).unwrap_or_else(|error| {
        panic!(
            "invalid JSON for {case}: {error}; stderr={}",
            String::from_utf8_lossy(&output.stderr)
        )
    })
}

/// `O_TMPFILE` must never be modeled as a pathname open/write of the parent directory.
///
/// The pathname argument is only a directory; the created inode is unnamed until a later
/// `linkat(AT_EMPTY_PATH)`. Recording Write against the directory path is incorrect Obs.
#[test]
fn otmpfile_is_unknown_and_never_reused() {
    let temporary = tempfile::tempdir().unwrap();
    let source = temporary.path().join("otmpfile.c");
    fs::write(
        &source,
        r#"#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>
#ifndef O_TMPFILE
#define O_TMPFILE (020000000 | O_DIRECTORY)
#endif
int main(void) {
    int fd = open(".", O_TMPFILE | O_RDWR, 0600);
    if (fd < 0) return 2;
    if (write(fd, "ZZZ", 3) != 3) return 3;
    close(fd);
    puts("ok");
    return 0;
}
"#,
    )
    .unwrap();
    let binary = temporary.path().join("otmpfile");
    assert!(
        Command::new("cc")
            .arg("-O0")
            .arg(&source)
            .arg("-o")
            .arg(&binary)
            .status()
            .unwrap()
            .success(),
        "otmpfile compilation failed"
    );
    let cache = temporary.path().join("cache");
    let work = temporary.path().join("work");
    fs::create_dir(&work).unwrap();
    let args = ["run", "--json", "--", binary.to_str().unwrap()];
    let cold = invoke_in_workdir(&cache, &work, &args);
    assert!(
        cold.status.success(),
        "{}",
        String::from_utf8_lossy(&cold.stderr)
    );
    let cold_report: Value = serde_json::from_slice(&cold.stdout).unwrap();
    assert_eq!(cold_report["classification"], "Unknown", "{cold_report}");
    assert_eq!(cold_report["eligible_for_reuse"], false, "{cold_report}");
    let reasons = cold_report["reasons"].as_array().unwrap();
    assert!(
        reasons
            .iter()
            .any(|reason| reason.as_str().unwrap_or_default().contains("O_TMPFILE")),
        "expected explicit O_TMPFILE refuse, got {cold_report}"
    );
    assert!(
        reasons.iter().all(|reason| {
            !reason
                .as_str()
                .unwrap_or_default()
                .contains("inherited descriptor")
        }),
        "harness must close inherited fds so O_TMPFILE is observed: {cold_report}"
    );

    let warm = invoke_in_workdir(&cache, &work, &args);
    assert!(
        warm.status.success(),
        "{}",
        String::from_utf8_lossy(&warm.stderr)
    );
    let warm_report: Value = serde_json::from_slice(&warm.stdout).unwrap();
    assert_ne!(
        warm_report["kind"], "Reused",
        "O_TMPFILE must never HIT: {warm_report}"
    );
}

/// Mutating `fcntl` commands (e.g. `F_SETFL`) must not be silently treated as process-internal.
#[test]
fn fcntl_setfl_is_unknown_and_never_reused() {
    let temporary = tempfile::tempdir().unwrap();
    let source = temporary.path().join("fcntl_setfl.c");
    fs::write(
        &source,
        r#"#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>
int main(void) {
    int fd = open("out.txt", O_CREAT | O_WRONLY | O_TRUNC, 0644);
    if (fd < 0) return 1;
    if (write(fd, "AA", 2) != 2) return 1;
    int fl = fcntl(fd, F_GETFL);
    if (fl < 0) return 1;
    if (fcntl(fd, F_SETFL, fl | O_APPEND) != 0) return 1;
    if (write(fd, "BB", 2) != 2) return 1;
    close(fd);
    puts("ok");
    return 0;
}
"#,
    )
    .unwrap();
    let binary = temporary.path().join("fcntl_setfl");
    assert!(
        Command::new("cc")
            .arg("-O0")
            .arg(&source)
            .arg("-o")
            .arg(&binary)
            .status()
            .unwrap()
            .success(),
        "fcntl_setfl compilation failed"
    );
    let cache = temporary.path().join("cache");
    let work = temporary.path().join("work");
    fs::create_dir(&work).unwrap();
    let args = ["run", "--json", "--", binary.to_str().unwrap()];
    let cold = invoke_in_workdir(&cache, &work, &args);
    assert!(
        cold.status.success(),
        "{}",
        String::from_utf8_lossy(&cold.stderr)
    );
    let cold_report: Value = serde_json::from_slice(&cold.stdout).unwrap();
    assert_eq!(cold_report["classification"], "Unknown", "{cold_report}");
    assert_eq!(cold_report["eligible_for_reuse"], false, "{cold_report}");
    let reasons = cold_report["reasons"].as_array().unwrap();
    // `O_APPEND` changes where the next write lands. The status-flag rule admits only an
    // `O_NONBLOCK` change on a private regular file, so this rewrite must still refuse and name
    // the flag it rejected.
    assert!(
        reasons.iter().any(|reason| {
            let text = reason.as_str().unwrap_or_default();
            text.contains("status-flag change") && text.contains("beyond O_NONBLOCK")
        }),
        "expected the O_APPEND rewrite to be refused, got {cold_report}"
    );
    assert!(
        reasons.iter().all(|reason| {
            !reason
                .as_str()
                .unwrap_or_default()
                .contains("inherited descriptor")
        }),
        "harness must close inherited fds so fcntl is observed: {cold_report}"
    );

    let warm = invoke_in_workdir(&cache, &work, &args);
    assert!(
        warm.status.success(),
        "{}",
        String::from_utf8_lossy(&warm.stderr)
    );
    let warm_report: Value = serde_json::from_slice(&warm.stdout).unwrap();
    assert_ne!(
        warm_report["kind"], "Reused",
        "fcntl F_SETFL must never HIT: {warm_report}"
    );
    assert_eq!(fs::read(work.join("out.txt")).unwrap(), b"AABB");
}

/// A leftover restore-intent marker from a dead pid must refuse HIT (hard-kill recovery).
#[test]
fn interrupted_restore_intent_refuses_hit() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT interrupted_restore_intent_refuses_hit SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    fixture.acquire("plain_file_read");
    // Simulate hard-kill of another process: plant a dead-pid intent under the cache root.
    let dead_pid = 2_147_483_646_u32;
    let intent = fixture
        .cache
        .join(format!("restore-intent.v3.{dead_pid}.json"));
    fs::write(
        &intent,
        format!(
            r#"{{"version":3,"pid":{dead_pid},"starttime":1,"destinations":["/tmp/synthetic-output"],"backup_directories":[],"backups":[]}}"#
        ),
    )
    .unwrap();
    let warm = invoke(
        &fixture.cache,
        &[
            "run",
            "--json",
            "--",
            fixture.binary_arg(),
            "plain_file_read",
            fixture.root(),
        ],
        None,
    );
    assert!(warm.status.success(), "{}", stderr_of(&warm));
    let report: Value = serde_json::from_slice(&warm.stdout).unwrap();
    assert_ne!(
        report["kind"], "Reused",
        "interrupted restore must not HIT: {report}"
    );
    let reason = report["decision_reason"].as_str().unwrap_or_default();
    assert!(
        reason.contains("restore was interrupted") || reason.contains("refusing HIT"),
        "expected interrupted-restore reason, got {report}"
    );
    assert!(
        !intent.exists(),
        "dead intent must be consumed so a later clean run is not blocked forever"
    );
}

/// A real SIGKILL in the middle of a two-output restore leaves a recoverable workspace.
///
/// `interrupted_restore_intent_refuses_hit` plants a synthetic intent file; it proves the refusal
/// path, not that a process killed between two renames leaves the state that path expects. This
/// experiment drives the real sequence in one process per phase:
///
/// 1. record a genuine two-output command (`benchmarks/realworld/repro/two_outputs.c`),
/// 2. give both destinations a different pre-state of the same guarded class (a writable regular
///    file), so a HIT must apply both outputs,
/// 3. start the reusing run in a separate process with a deterministic pause handshake — the
///    restore blocks after the first output is applied and before the second,
/// 4. observe the durable intent and a genuinely partial workspace,
/// 5. SIGKILL that process, verifying the intent survives it,
/// 6. restart: reuse must be refused because the restore was interrupted,
/// 7. the retrace must restore the correct workspace, and a later run must reuse again.
///
/// The cache lives outside the observed directory. These hooks are supervisor-only:
/// `tracejit_core` lists them in `SUPERVISOR_INSTRUMENTATION` and removes them from the traced
/// command's environment, so they are both invisible to the child and absent from the cache
/// identity, and exporting them cannot turn the HIT into a miss. The hook is still exported for
/// every invocation so the experiment does not depend on that.
///
/// This does not make multi-output restoration crash-atomic: the workspace really is mixed until
/// the next run refuses and re-executes.
#[test]
fn hard_kill_mid_restore_recovers_the_workspace_and_a_later_hit() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT hard_kill_mid_restore_recovers_the_workspace_and_a_later_hit SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let workspace_dir = tempfile::tempdir().unwrap();
    let state_dir = tempfile::tempdir().unwrap();
    workspace(workspace_dir.path());
    let source = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../benchmarks/realworld/repro/two_outputs.c");
    let compiled_binary = workspace_dir.path().join("two_outputs");
    let compiled = Command::new("cc")
        .args(["-O2", "-Wall", "-Wextra", "-Werror"])
        .arg(&source)
        .arg("-o")
        .arg(&compiled_binary)
        .status()
        .expect("C compiler must be available");
    assert!(compiled.success(), "two-output fixture compilation failed");
    fs::write(workspace_dir.path().join("input.txt"), b"input one\n").unwrap();
    fs::create_dir_all(workspace_dir.path().join("sub")).unwrap();

    let first_output = workspace_dir.path().join("a.txt");
    let second_output = workspace_dir.path().join("sub").join("b.txt");
    let cache = state_dir.path().join("cache");
    let marker = state_dir.path().join("restore-handshake");
    let binary = compiled_binary.to_str().unwrap().to_string();
    let root = workspace_dir.path().to_str().unwrap().to_string();
    let pause_path = second_output.to_str().unwrap().to_string();
    let marker_path = marker.to_str().unwrap().to_string();
    let hook = [
        ("TRACEJIT_TEST_RESTORE_PAUSE_PATH", pause_path.as_str()),
        ("TRACEJIT_TEST_RESTORE_PAUSE_MARKER", marker_path.as_str()),
    ];
    let args = ["run", "--json", "--", binary.as_str(), root.as_str()];

    // Every invocation pins stdin to /dev/null. The target of stdin is part of the execution
    // identity, and a backgrounded process would otherwise get a different one from the
    // foreground recording run (the shell hands background jobs /dev/null), which must be a
    // legitimate miss rather than something the experiment papers over.
    let run = |cache: &Path| {
        let mut command = tracejit_command();
        command
            .args(args)
            .env("TRACEJIT_CACHE_DIR", cache)
            .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
            .stdin(Stdio::null());
        for (key, value) in hook {
            command.env(key, value);
        }
        command.output().unwrap()
    };

    // 1. Record both outputs. The pause is only on the restore path, so it is inert here.
    let cold = run(&cache);
    assert!(cold.status.success(), "{}", stderr_of(&cold));
    assert_eq!(fs::read(&first_output).unwrap(), b"input one\n");
    assert_eq!(fs::read(&second_output).unwrap(), b"input one\n");

    // 2. The guard on an output is its pre-state *class*, so different bytes of the same class
    //    keep the record eligible while making the restore apply both outputs.
    fs::write(&first_output, b"stale-first\n").unwrap();
    fs::write(&second_output, b"stale-second\n").unwrap();

    // 4. Start the reusing run in its own process and wait for the handshake, not a timer.
    let log = state_dir.path().join("restoring-process.err");
    let mut command = tracejit_command();
    command
        .args(args)
        .env("TRACEJIT_CACHE_DIR", &cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0");
    for (key, value) in hook {
        command.env(key, value);
    }
    command
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::from(File::create(&log).unwrap()));
    let mut child = command.spawn().expect("spawn the restoring process");
    let intent = cache.join(format!("restore-intent.v3.{}.json", child.id()));
    let paused = PathBuf::from(format!("{}.paused", marker.display()));
    let deadline = Instant::now() + Duration::from_secs(30);
    while !paused.exists() {
        if let Some(status) = child.try_wait().unwrap() {
            panic!(
                "the restoring process exited ({status:?}) without reaching the restore pause; \
                 the experiment cannot claim PASS: {}",
                fs::read_to_string(&log).unwrap_or_default()
            );
        }
        if Instant::now() > deadline {
            let _ = child.kill();
            let _ = child.wait();
            panic!(
                "the restore pause hook never fired; the experiment cannot claim PASS: {}",
                fs::read_to_string(&log).unwrap_or_default()
            );
        }
        std::thread::sleep(Duration::from_millis(10));
    }

    // 5. A durable intent exists, and the workspace is genuinely half-restored.
    assert!(
        intent.is_file(),
        "no restore intent at {}",
        intent.display()
    );
    let parsed: Value = serde_json::from_slice(&fs::read(&intent).unwrap()).unwrap();
    assert_eq!(parsed["pid"], child.id(), "{parsed}");
    assert_eq!(
        fs::read(&first_output).unwrap(),
        b"input one\n",
        "the first output must already be applied at the pause"
    );
    assert_eq!(
        fs::read(&second_output).unwrap(),
        b"stale-second\n",
        "the second output must not be applied yet at the pause"
    );

    // 6. Kill the process between the two renames.
    assert!(child.kill().is_ok(), "SIGKILL failed");
    let status = child.wait().unwrap();
    assert!(
        !status.success(),
        "the killed restore reported success: {status:?}"
    );
    assert!(
        intent.is_file(),
        "the restore intent must survive the kill; without it nothing could refuse the next HIT"
    );

    // 7. Restart: the interrupted restore must refuse reuse and retrace to correct outputs.
    let recovered = run(&cache);
    assert!(recovered.status.success(), "{}", stderr_of(&recovered));
    let report: Value = serde_json::from_slice(&recovered.stdout).unwrap_or_else(|_| {
        panic!(
            "invalid JSON: stdout={} stderr={}",
            String::from_utf8_lossy(&recovered.stdout),
            stderr_of(&recovered)
        )
    });
    assert_ne!(
        report["kind"], "Reused",
        "an interrupted restore must not be reused: {report}"
    );
    let reason = report["decision_reason"].as_str().unwrap_or_default();
    assert!(
        reason.contains("interrupted"),
        "expected the interrupted-restore refusal, got {report}"
    );
    assert_eq!(fs::read(&first_output).unwrap(), b"input one\n");
    assert_eq!(fs::read(&second_output).unwrap(), b"input one\n");
    assert!(!intent.exists(), "the dead intent must be consumed");

    // 8. With the workspace clean again, the record is usable.
    fs::remove_file(&paused).unwrap();
    fs::write(format!("{}.resume", marker.display()), b"resume\n").unwrap();
    let reused = run(&cache);
    assert!(reused.status.success(), "{}", stderr_of(&reused));
    let report: Value = serde_json::from_slice(&reused.stdout).unwrap();
    assert_eq!(
        report["kind"], "Reused",
        "a clean run after recovery must reuse: {report}"
    );
    assert_eq!(fs::read(&first_output).unwrap(), b"input one\n");
    assert_eq!(fs::read(&second_output).unwrap(), b"input one\n");
    eprintln!("RESULT hard-kill-mid-restore-recovery PASS");
}

fn build_two_outputs(directory: &Path) -> PathBuf {
    let source = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../benchmarks/realworld/repro/two_outputs.c");
    let binary = directory.join("two_outputs");
    let status = Command::new("cc")
        .args(["-O2", "-Wall", "-Wextra", "-Werror"])
        .arg(&source)
        .arg("-o")
        .arg(&binary)
        .status()
        .expect("C compiler must be available");
    assert!(status.success(), "two-output fixture compilation failed");
    binary
}

/// Number of rollback hard links a restore left in `directory`.
///
/// The links live inside an exclusively created `.tracejit-restore-backup.<pid>.<seq>.d`
/// namespace, so a namespace directory is not itself a backup and is not counted.
fn restore_backup_count(directory: &Path) -> usize {
    let Ok(entries) = fs::read_dir(directory) else {
        return 0;
    };
    let mut links = 0;
    for entry in entries.filter_map(|entry| entry.ok()) {
        if !entry
            .file_name()
            .to_string_lossy()
            .starts_with(".tracejit-restore-backup.")
        {
            continue;
        }
        let Ok(kind) = entry.file_type() else {
            continue;
        };
        if kind.is_dir() {
            // A namespace holds one backup link per destination plus its ownership token. The
            // token is not a backup, so only link names (numeric) are counted.
            links += fs::read_dir(entry.path())
                .map(|inner| {
                    inner
                        .filter_map(|entry| entry.ok())
                        .filter(|entry| {
                            entry
                                .file_name()
                                .to_str()
                                .is_some_and(|name| name.parse::<u64>().is_ok())
                        })
                        .count()
                })
                .unwrap_or(0);
        } else if kind.is_file() {
            links += 1;
        }
    }
    links
}

fn hard_links(path: &Path) -> u64 {
    use std::os::unix::fs::MetadataExt;
    fs::symlink_metadata(path)
        .unwrap_or_else(|error| panic!("stat {}: {error}", path.display()))
        .nlink()
}

/// A variable that only *looks* like a harness knob is ordinary application environment.
///
/// The removed defect skipped every name starting with `TRACEJIT_TEST_` when hashing the
/// environment while still handing the variable to the traced child. A command that read one was
/// therefore served the previous value's cached output after the value changed. This regression
/// uses a minimal C program that reads the variable with `getenv` and prints it: the recorded run,
/// the changed value and the reuse attempt go through the public CLI, so it fails on the real
/// behaviour rather than on a unit-level approximation.
///
/// It also pins the other half of the rule: a knob the supervisor really owns
/// (`TRACEJIT_TEST_RESTORE_PAUSE_MARKER`) is *not* visible to the child, which is what makes
/// excluding it from identity sound. Both halves are needed: hashing alone would break the fault
/// injection, and hiding alone would silently change a program's environment.
#[test]
fn an_application_visible_tracejit_test_variable_is_part_of_cache_identity() {
    let directory = tempfile::tempdir().unwrap();
    let source = directory.path().join("environment_probe.c");
    let program = directory.path().join("environment_probe");
    // Raw `write` rather than stdio: a buffered stream allocates, and this host's glibc seeds the
    // allocator through `getrandom`, which would classify the probe nondeterministic and make the
    // record ineligible for reuse. The probe must be able to HIT, or the experiment could not tell
    // a correct identity from a permanently missing one.
    fs::write(
        &source,
        r#"#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void emit(const char *text) {
    size_t length = strlen(text);
    ssize_t written = write(1, text, length);
    if (written != (ssize_t)length) {
        _exit(2);
    }
}

int main(void) {
    const char *sentinel = getenv("TRACEJIT_TEST_ENV_SENTINEL");
    const char *knob = getenv("TRACEJIT_TEST_RESTORE_PAUSE_MARKER");
    emit("sentinel=");
    emit(sentinel == NULL ? "<unset>" : sentinel);
    emit("\n");
    emit("knob=");
    emit(knob == NULL ? "<unset>" : knob);
    emit("\n");
    return 0;
}
"#,
    )
    .unwrap();
    let status = Command::new("cc")
        .args(["-O2", "-Wall", "-Wextra", "-Werror"])
        .arg(&source)
        .arg("-o")
        .arg(&program)
        .status()
        .expect("C compiler must be available");
    assert!(status.success(), "environment probe compilation failed");

    let cache = directory.path().join("cache");
    let args = ["run", "--json", "--", program.to_str().unwrap()];
    let run = |extra: &[(&str, &str)]| invoke_with_env(&cache, &args, extra);
    let report_of = |output: &Output| -> Value {
        serde_json::from_slice(&output.stdout).unwrap_or_else(|_| {
            panic!(
                "invalid JSON: stdout={} stderr={}",
                String::from_utf8_lossy(&output.stdout),
                stderr_of(output)
            )
        })
    };

    let recorded = run(&[("TRACEJIT_TEST_ENV_SENTINEL", "alpha")]);
    assert!(recorded.status.success(), "{}", stderr_of(&recorded));
    let recorded_report = report_of(&recorded);
    assert_eq!(
        stdout_bytes_of(&recorded_report),
        b"sentinel=alpha\nknob=<unset>\n"
    );

    let same = run(&[("TRACEJIT_TEST_ENV_SENTINEL", "alpha")]);
    assert!(same.status.success(), "{}", stderr_of(&same));
    assert_eq!(
        report_of(&same)["kind"],
        "Reused",
        "an unchanged application-visible variable must still reuse"
    );

    // The value changed. If the variable were skipped in the lookup key, this would replay
    // `sentinel=alpha`, which is the stale-output defect in one line.
    let changed = run(&[("TRACEJIT_TEST_ENV_SENTINEL", "beta")]);
    assert!(changed.status.success(), "{}", stderr_of(&changed));
    let changed_report = report_of(&changed);
    assert_ne!(
        changed_report["kind"], "Reused",
        "a changed application-visible variable must not reuse: {changed_report}"
    );
    assert_eq!(
        stdout_bytes_of(&changed_report),
        b"sentinel=beta\nknob=<unset>\n",
        "the command must observe its own environment, not a cached one: {changed_report}"
    );

    let changed_again = run(&[("TRACEJIT_TEST_ENV_SENTINEL", "beta")]);
    assert!(
        changed_again.status.success(),
        "{}",
        stderr_of(&changed_again)
    );
    assert_eq!(
        report_of(&changed_again)["kind"],
        "Reused",
        "the new value is a stable identity of its own"
    );

    // A supervisor knob is stripped before the child is spawned: the child cannot read it, so
    // excluding it from identity cannot make its output stale (and the run still reuses).
    let with_knob = run(&[
        ("TRACEJIT_TEST_ENV_SENTINEL", "beta"),
        (
            "TRACEJIT_TEST_RESTORE_PAUSE_MARKER",
            "/nonexistent/handshake",
        ),
    ]);
    assert!(with_knob.status.success(), "{}", stderr_of(&with_knob));
    let knob_report = report_of(&with_knob);
    assert_eq!(
        stdout_bytes_of(&knob_report),
        b"sentinel=beta\nknob=<unset>\n",
        "a supervisor-only knob must not reach the traced child: {knob_report}"
    );
    assert_eq!(
        knob_report["kind"], "Reused",
        "a supervisor-only knob must not change the command identity: {knob_report}"
    );
    // The demonstrated stale-output case: a record made while the variable was *absent* carries
    // no recorded guard for it, so a lookup key that ignores the variable replays the
    // absent-value output once the variable appears. The pre-fix build reported `Reused` with
    // `sentinel=<unset>` here while native execution printed `sentinel=alpha`.
    let absent_cache = directory.path().join("absent-value");
    let run_exact = |sentinel: Option<&str>| {
        let mut command = tracejit_command();
        command
            .args(args)
            .env("TRACEJIT_CACHE_DIR", &absent_cache)
            .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
            .stdin(Stdio::null());
        match sentinel {
            Some(value) => {
                command.env("TRACEJIT_TEST_ENV_SENTINEL", value);
            }
            None => {
                command.env_remove("TRACEJIT_TEST_ENV_SENTINEL");
            }
        }
        command.output().unwrap()
    };
    assert!(
        std::env::var_os("TRACEJIT_TEST_ENV_SENTINEL").is_none(),
        "the harness process must not carry the probe variable"
    );
    let absent = run_exact(None);
    assert!(absent.status.success(), "{}", stderr_of(&absent));
    assert_eq!(
        stdout_bytes_of(&report_of(&absent)),
        b"sentinel=<unset>\nknob=<unset>\n"
    );
    let appeared = run_exact(Some("alpha"));
    assert!(appeared.status.success(), "{}", stderr_of(&appeared));
    let appeared_report = report_of(&appeared);
    assert_ne!(
        appeared_report["kind"], "Reused",
        "a variable that appeared after the record must not reuse its output: {appeared_report}"
    );
    assert_eq!(
        stdout_bytes_of(&appeared_report),
        b"sentinel=alpha\nknob=<unset>\n",
        "the command must print what it reads, not the recorded absent value: {appeared_report}"
    );
    let absent_again = run_exact(None);
    assert!(
        absent_again.status.success(),
        "{}",
        stderr_of(&absent_again)
    );
    assert_eq!(report_of(&absent_again)["kind"], "Reused");
    eprintln!("RESULT application-visible-test-variable-identity PASS");
}

/// One boundary of the restoration protocol where a process may be killed.
#[derive(Clone, Copy)]
struct RestoreBoundary {
    name: &'static str,
    /// Whether the durable restore intent exists at this boundary.
    intent: bool,
    /// Hard-link backups on disk at this boundary.
    backups: usize,
    /// Applied destinations at this boundary (0 or 2 in this experiment).
    applied: usize,
}

/// A `SIGKILL` at every boundary of the restore protocol leaves nothing unrecoverable.
///
/// The protocol is: stage, persist the intent naming every planned backup, create the backups,
/// rename the outputs, remove the backups, remove the intent. This experiment stops a real process
/// at each boundary with the marker handshake (never a timer), asserts the exact on-disk state,
/// then kills it and checks that the next run recovers: the interrupted restore is refused once, a
/// retrace restores the right bytes, no orphaned backup link is left behind, every destination is
/// back to a single link (so it stays restorable), and a later run reuses again.
///
/// The ordering itself is under test. The intent is persisted before the first hard link exists, so
/// there is no window in which a backup can be orphaned, and the "all backups created but the intent
/// not yet persisted" boundary cannot be reached at all: at `after-all-backups` the intent already
/// names both links. A kill between two renames is the per-output pause covered by
/// `hard_kill_mid_restore_recovers_the_workspace_and_a_later_hit`.
#[test]
fn restore_boundary_kills_leave_no_orphaned_backup_and_a_usable_record() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT restore_boundary_kills_leave_no_orphaned_backup_and_a_usable_record SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let boundaries = [
        RestoreBoundary {
            name: "before-intent",
            intent: false,
            backups: 0,
            applied: 0,
        },
        RestoreBoundary {
            name: "after-intent",
            intent: true,
            backups: 0,
            applied: 0,
        },
        RestoreBoundary {
            name: "after-first-backup",
            intent: true,
            backups: 1,
            applied: 0,
        },
        RestoreBoundary {
            name: "after-all-backups",
            intent: true,
            backups: 2,
            applied: 0,
        },
        RestoreBoundary {
            name: "cleanup-after-first-backup",
            intent: true,
            backups: 1,
            applied: 2,
        },
        RestoreBoundary {
            name: "before-intent-removal",
            intent: true,
            backups: 0,
            applied: 2,
        },
    ];
    let fixture_directory = tempfile::tempdir().unwrap();
    let program = build_two_outputs(fixture_directory.path());
    for boundary in boundaries {
        let workspace_dir = tempfile::tempdir().unwrap();
        let state_dir = tempfile::tempdir().unwrap();
        workspace(workspace_dir.path());
        fs::write(workspace_dir.path().join("input.txt"), b"input one\n").unwrap();
        fs::create_dir_all(workspace_dir.path().join("sub")).unwrap();
        let first = workspace_dir.path().join("a.txt");
        let second = workspace_dir.path().join("sub").join("b.txt");
        let cache = state_dir.path().join("cache");
        let marker = state_dir.path().join("handshake");
        let args = [
            "run",
            "--json",
            "--",
            program.to_str().unwrap(),
            workspace_dir.path().to_str().unwrap(),
        ];
        let run = |cache: &Path| {
            let mut command = tracejit_command();
            command
                .args(args)
                .env("TRACEJIT_CACHE_DIR", cache)
                .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
                .stdin(Stdio::null());
            command.output().unwrap()
        };
        let cold = run(&cache);
        assert!(
            cold.status.success(),
            "{}: recording failed: {}",
            boundary.name,
            stderr_of(&cold)
        );
        // A different pre-state of the same guarded class, so the HIT must apply both outputs.
        fs::write(&first, b"stale-first\n").unwrap();
        fs::write(&second, b"stale-second\n").unwrap();

        let log = state_dir.path().join("restoring.err");
        let mut command = tracejit_command();
        command
            .args(args)
            .env("TRACEJIT_CACHE_DIR", &cache)
            .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
            .env("TRACEJIT_TEST_RESTORE_PAUSE_AT", boundary.name)
            .env("TRACEJIT_TEST_RESTORE_PAUSE_MARKER", &marker)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::from(File::create(&log).unwrap()));
        let mut child = command.spawn().expect("spawn the restoring process");
        let intent = cache.join(format!("restore-intent.v3.{}.json", child.id()));
        let paused = PathBuf::from(format!("{}.paused", marker.display()));
        let deadline = Instant::now() + Duration::from_secs(30);
        while !paused.exists() {
            if let Some(status) = child.try_wait().unwrap() {
                panic!(
                    "{}: the restoring process exited ({status:?}) without reaching the boundary; \
                     the experiment cannot claim PASS: {}",
                    boundary.name,
                    fs::read_to_string(&log).unwrap_or_default()
                );
            }
            if Instant::now() > deadline {
                let _ = child.kill();
                let _ = child.wait();
                panic!(
                    "{}: the restore boundary hook never fired; the experiment cannot claim \
                     PASS: {}",
                    boundary.name,
                    fs::read_to_string(&log).unwrap_or_default()
                );
            }
            std::thread::sleep(Duration::from_millis(10));
        }

        // The exact state at the boundary.
        assert_eq!(
            intent.is_file(),
            boundary.intent,
            "{}: restore-intent presence at the boundary",
            boundary.name
        );
        let backups = restore_backup_count(workspace_dir.path())
            + restore_backup_count(&workspace_dir.path().join("sub"));
        assert_eq!(
            backups, boundary.backups,
            "{}: hard-link backups on disk at the boundary",
            boundary.name
        );
        let applied = [&first, &second]
            .iter()
            .filter(|path| fs::read(path).unwrap() == b"input one\n")
            .count();
        assert_eq!(
            applied, boundary.applied,
            "{}: applied destinations at the boundary",
            boundary.name
        );
        if boundary.intent {
            let parsed: Value = serde_json::from_slice(&fs::read(&intent).unwrap()).unwrap();
            assert_eq!(parsed["pid"], child.id(), "{}", boundary.name);
            let named = parsed["backups"].as_array().expect("backups array").clone();
            assert_eq!(
                named.len(),
                2,
                "{}: the intent must name every planned backup: {parsed}",
                boundary.name
            );
            let directories = parsed["backup_directories"]
                .as_array()
                .expect("backup_directories array")
                .clone();
            assert_eq!(
                directories.len(),
                2,
                "{}: one private namespace per destination directory: {parsed}",
                boundary.name
            );
            for (link, directory) in named.iter().zip(&directories) {
                let link = PathBuf::from(link["path"].as_str().unwrap());
                assert!(
                    link.starts_with(PathBuf::from(directory["path"].as_str().unwrap())),
                    "{}: every link lives in the private namespace: {parsed}",
                    boundary.name
                );
            }
            if boundary.backups == 2 {
                for path in &named {
                    let path = PathBuf::from(path["path"].as_str().unwrap());
                    assert!(
                        path.is_file(),
                        "{}: the intent names a backup that must exist here: {}",
                        boundary.name,
                        path.display()
                    );
                }
                for directory in &directories {
                    let directory = PathBuf::from(directory["path"].as_str().unwrap());
                    assert!(
                        directory.is_dir(),
                        "{}: the private namespace must exist here: {}",
                        boundary.name,
                        directory.display()
                    );
                }
            }
        }
        if boundary.applied == 0 {
            assert_eq!(fs::read(&first).unwrap(), b"stale-first\n");
            assert_eq!(fs::read(&second).unwrap(), b"stale-second\n");
            let multiply_linked = [&first, &second]
                .iter()
                .filter(|path| hard_links(path) == 2)
                .count();
            assert_eq!(
                multiply_linked, boundary.backups,
                "{}: backups are the only extra links at the boundary",
                boundary.name
            );
        }

        // Kill exactly at the boundary. The kernel releases the restore lock with the process.
        assert!(child.kill().is_ok(), "{}: SIGKILL failed", boundary.name);
        let status = child.wait().unwrap();
        assert!(
            !status.success(),
            "{}: the killed restore reported success: {status:?}",
            boundary.name
        );
        assert_eq!(
            intent.is_file(),
            boundary.intent,
            "{}: the intent must survive the kill iff it was persisted",
            boundary.name
        );

        let recovered = run(&cache);
        assert!(
            recovered.status.success(),
            "{}: recovery failed: {}",
            boundary.name,
            stderr_of(&recovered)
        );
        let report: Value = serde_json::from_slice(&recovered.stdout).unwrap_or_else(|_| {
            panic!(
                "{}: invalid JSON: stdout={} stderr={}",
                boundary.name,
                String::from_utf8_lossy(&recovered.stdout),
                stderr_of(&recovered)
            )
        });
        if boundary.intent {
            assert_ne!(
                report["kind"], "Reused",
                "{}: an interrupted restore must not be reused: {report}",
                boundary.name
            );
            let reason = report["decision_reason"].as_str().unwrap_or_default();
            assert!(
                reason.contains("interrupted"),
                "{}: expected the interrupted-restore refusal, got {report}",
                boundary.name
            );
        }
        assert_eq!(
            fs::read(&first).unwrap(),
            b"input one\n",
            "{}: recovered first output",
            boundary.name
        );
        assert_eq!(
            fs::read(&second).unwrap(),
            b"input one\n",
            "{}: recovered second output",
            boundary.name
        );
        assert_eq!(
            restore_backup_count(workspace_dir.path())
                + restore_backup_count(&workspace_dir.path().join("sub")),
            0,
            "{}: recovery must not leave an orphaned backup link",
            boundary.name
        );
        assert!(
            !intent.exists(),
            "{}: the dead intent must be consumed",
            boundary.name
        );
        assert_eq!(
            hard_links(&first),
            1,
            "{}: the first destination must be restorable again",
            boundary.name
        );
        assert_eq!(
            hard_links(&second),
            1,
            "{}: the second destination must be restorable again",
            boundary.name
        );

        let reused = run(&cache);
        assert!(
            reused.status.success(),
            "{}: post-recovery run failed: {}",
            boundary.name,
            stderr_of(&reused)
        );
        let report: Value = serde_json::from_slice(&reused.stdout).unwrap();
        assert_eq!(
            report["kind"], "Reused",
            "{}: a clean run after recovery must reuse: {report}",
            boundary.name
        );
        assert_eq!(fs::read(&first).unwrap(), b"input one\n");
        assert_eq!(fs::read(&second).unwrap(), b"input one\n");
        eprintln!("RESULT restore-boundary-{}-recovery PASS", boundary.name);
    }
}

/// Pre-existing entries at paths the durable restore intent names survive kill and recovery.
///
/// The intent is persisted before the private backup namespaces exist, which is the only window in
/// which it can name paths that already hold something. This experiment stops a real process at
/// `after-intent`, plants a regular file at the first recorded namespace path and an empty private
/// directory (same owner, mode 0700, generated name, no ownership token) at the second, kills the
/// process, and requires that nothing below it is authored by that marker: the interrupted restore
/// is refused once, the retrace writes the recorded bytes, the planted file keeps its bytes and
/// inode, the planted directory stays empty, no namespace of the dead transaction survives, every
/// destination is a single link again, and a later run reuses.
#[test]
fn a_preexisting_file_and_empty_directory_at_recorded_backup_paths_survive_kill_and_recovery() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT a_preexisting_file_and_empty_directory_at_recorded_backup_paths_survive_kill_and_recovery SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    use std::os::unix::fs::MetadataExt;
    use std::os::unix::fs::PermissionsExt;

    let fixture_directory = tempfile::tempdir().unwrap();
    let program = build_two_outputs(fixture_directory.path());
    let workspace_dir = tempfile::tempdir().unwrap();
    let state_dir = tempfile::tempdir().unwrap();
    workspace(workspace_dir.path());
    fs::write(workspace_dir.path().join("input.txt"), b"input one\n").unwrap();
    fs::create_dir_all(workspace_dir.path().join("sub")).unwrap();
    let first = workspace_dir.path().join("a.txt");
    let second = workspace_dir.path().join("sub").join("b.txt");
    let cache = state_dir.path().join("cache");
    let marker = state_dir.path().join("handshake");
    let args = [
        "run",
        "--json",
        "--",
        program.to_str().unwrap(),
        workspace_dir.path().to_str().unwrap(),
    ];
    let run = |cache: &Path| {
        let mut command = tracejit_command();
        command
            .args(args)
            .env("TRACEJIT_CACHE_DIR", cache)
            .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
            .stdin(Stdio::null());
        command.output().unwrap()
    };
    let cold = run(&cache);
    assert!(
        cold.status.success(),
        "recording failed: {}",
        stderr_of(&cold)
    );
    fs::write(&first, b"stale-first\n").unwrap();
    fs::write(&second, b"stale-second\n").unwrap();

    let log = state_dir.path().join("restoring.err");
    let mut command = tracejit_command();
    command
        .args(args)
        .env("TRACEJIT_CACHE_DIR", &cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        .env("TRACEJIT_TEST_RESTORE_PAUSE_AT", "after-intent")
        .env("TRACEJIT_TEST_RESTORE_PAUSE_MARKER", &marker)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::from(File::create(&log).unwrap()));
    let mut child = command.spawn().expect("spawn the restoring process");
    let intent = cache.join(format!("restore-intent.v3.{}.json", child.id()));
    let paused = PathBuf::from(format!("{}.paused", marker.display()));
    let deadline = Instant::now() + Duration::from_secs(30);
    while !paused.exists() {
        if let Some(status) = child.try_wait().unwrap() {
            panic!(
                "the restoring process exited ({status:?}) without reaching after-intent: {}",
                fs::read_to_string(&log).unwrap_or_default()
            );
        }
        if Instant::now() > deadline {
            let _ = child.kill();
            let _ = child.wait();
            panic!(
                "the after-intent boundary never fired: {}",
                fs::read_to_string(&log).unwrap_or_default()
            );
        }
        std::thread::sleep(Duration::from_millis(10));
    }

    // Plant an unrelated regular file at the exact path the durable marker names. It does not
    // exist yet: the namespace is only created after the intent is durable, and it is created
    // exclusively, so this file is never adopted as a namespace and never holds a link.
    let parsed: Value = serde_json::from_slice(&fs::read(&intent).unwrap()).unwrap();
    let namespaces = parsed["backup_directories"]
        .as_array()
        .expect("backup_directories array")
        .clone();
    assert_eq!(
        namespaces.len(),
        2,
        "one private namespace per destination directory: {parsed}"
    );
    let planned = PathBuf::from(namespaces[0]["path"].as_str().unwrap());
    let planted_directory = PathBuf::from(namespaces[1]["path"].as_str().unwrap());
    for path in [&planned, &planted_directory] {
        assert!(
            !path.exists(),
            "the intent must be written before its namespace exists: {}",
            path.display()
        );
    }
    fs::write(&planned, b"pre-existing, not a backup").unwrap();
    let planted_inode = fs::symlink_metadata(&planned).unwrap().ino();
    // The exact generated name, the current owner and mode 0700 — everything recovery used to
    // accept before ownership required a token this transaction wrote inside the directory.
    fs::create_dir(&planted_directory).unwrap();
    fs::set_permissions(&planted_directory, fs::Permissions::from_mode(0o700)).unwrap();

    assert!(child.kill().is_ok(), "SIGKILL failed");
    let status = child.wait().unwrap();
    assert!(!status.success());
    assert!(intent.is_file(), "the killed restore leaves its intent");
    assert_eq!(fs::read(&planned).unwrap(), b"pre-existing, not a backup");

    let recovered = run(&cache);
    assert!(
        recovered.status.success(),
        "recovery failed: {}",
        stderr_of(&recovered)
    );
    let report: Value = serde_json::from_slice(&recovered.stdout).unwrap_or_else(|_| {
        panic!(
            "invalid JSON: stdout={} stderr={}",
            String::from_utf8_lossy(&recovered.stdout),
            stderr_of(&recovered)
        )
    });
    assert_ne!(
        report["kind"], "Reused",
        "an interrupted restore must not be reused: {report}"
    );
    let reason = report["decision_reason"].as_str().unwrap_or_default();
    assert!(
        reason.contains("interrupted"),
        "expected the interrupted-restore refusal, got {report}"
    );
    assert_eq!(fs::read(&first).unwrap(), b"input one\n");
    assert_eq!(fs::read(&second).unwrap(), b"input one\n");
    assert!(
        planned.is_file(),
        "recovery deleted a pre-existing file it never created: {}",
        planned.display()
    );
    assert_eq!(fs::read(&planned).unwrap(), b"pre-existing, not a backup");
    assert_eq!(
        fs::symlink_metadata(&planned).unwrap().ino(),
        planted_inode,
        "the planted file must be the same file, not a replacement"
    );
    assert!(
        planted_directory.is_dir(),
        "recovery deleted a pre-existing directory it never created: {}",
        planted_directory.display()
    );
    assert!(
        planted_directory.read_dir().unwrap().next().is_none(),
        "the pre-existing directory must still exist and still be empty: {}",
        planted_directory.display()
    );
    // The planted file is the only entry left that carries a backup name; no namespace and no
    // rollback link of the dead transaction survives.
    let mut leftovers = Vec::new();
    for directory in [
        workspace_dir.path().to_path_buf(),
        workspace_dir.path().join("sub"),
    ] {
        let Ok(entries) = fs::read_dir(&directory) else {
            continue;
        };
        for entry in entries.filter_map(|entry| entry.ok()) {
            let path = entry.path();
            if !entry
                .file_name()
                .to_string_lossy()
                .starts_with(".tracejit-restore-backup.")
                || path == planned
                || path == planted_directory
            {
                continue;
            }
            leftovers.push(path);
        }
    }
    assert!(
        leftovers.is_empty(),
        "no rollback link or namespace of the dead transaction may survive: {leftovers:?}"
    );
    assert!(!intent.exists(), "the dead intent must be consumed");
    assert_eq!(hard_links(&first), 1, "the first destination is restorable");
    assert_eq!(
        hard_links(&second),
        1,
        "the second destination is restorable"
    );

    let reused = run(&cache);
    assert!(
        reused.status.success(),
        "post-recovery run failed: {}",
        stderr_of(&reused)
    );
    let report: Value = serde_json::from_slice(&reused.stdout).unwrap();
    assert_eq!(
        report["kind"], "Reused",
        "a clean run after recovery must reuse: {report}"
    );
    assert_eq!(fs::read(&planned).unwrap(), b"pre-existing, not a backup");
    assert!(
        planted_directory.is_dir() && planted_directory.read_dir().unwrap().next().is_none(),
        "the planted directory must survive recovery unchanged"
    );
    eprintln!("RESULT backup-path-collision-recovery PASS");
}

/// The pre-restore guard pass must refuse a HIT when an input changed before it ran.
///
/// Uses `TRACEJIT_TEST_PRE_RESTORE_MUTATE_PATH` (test hook; unset in production) to inject the
/// mutation deterministically immediately before that pass. Residual TOCTOU during the restore
/// remains a documented limitation.
#[test]
fn toctou_pre_restore_recheck_deoptimizes_instead_of_false_hit() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT toctou_pre_restore_recheck_deoptimizes_instead_of_false_hit SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    fixture.acquire("plain_file_read");
    let input = fixture.input("input.txt");
    let before = fs::read(&input).unwrap();
    assert_ne!(before, b"TOCTOU-MUTATED\n");

    let warm = invoke(
        &fixture.cache,
        &[
            "run",
            "--json",
            "--",
            fixture.binary_arg(),
            "plain_file_read",
            fixture.root(),
        ],
        Some((
            "TRACEJIT_TEST_PRE_RESTORE_MUTATE_PATH",
            input.to_str().unwrap(),
        )),
    );
    assert!(warm.status.success(), "{}", stderr_of(&warm));
    let report: Value = serde_json::from_slice(&warm.stdout).unwrap_or_else(|_| {
        panic!(
            "invalid JSON: stdout={} stderr={}",
            String::from_utf8_lossy(&warm.stdout),
            stderr_of(&warm)
        )
    });
    assert_ne!(
        report["kind"], "Reused",
        "mutated input in validate→restore window must not HIT: {report}"
    );
    // Hook overwrote the input; retrace must observe the mutated world rather than stale cache.
    assert_eq!(fs::read(&input).unwrap(), b"TOCTOU-MUTATED\n");
}

/// The class Phase X newly accepts, proved sound: an input that changes inside the window the
/// removed first pass used to cover, and is reverted before the surviving pass, is a hit whose
/// bytes equal native execution.
///
/// The pre-load hook mutates `input.txt` and then writes the recorded bytes back, so the surviving
/// pass sees exactly what the record expects. Under the old two-pass order the first pass would
/// have refused this (it observed the mutated content); the surviving pass is the one that decides,
/// and the state it validates is the state the restore runs against.
#[test]
fn a_mutation_before_candidate_loading_that_is_restored_is_a_sound_hit() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT a_mutation_before_candidate_loading_that_is_restored_is_a_sound_hit SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    fixture.acquire("plain_file_read");
    let input = fixture.input("input.txt");
    let recorded = fs::read(&input).unwrap();
    let restored = recorded
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect::<String>();
    let native = Command::new(fixture.binary_arg())
        .args(["plain_file_read", fixture.root()])
        .output()
        .unwrap();
    assert!(native.status.success());

    let run = invoke_with_env(
        &fixture.cache,
        &[
            "run",
            "--json",
            "--",
            fixture.binary_arg(),
            "plain_file_read",
            fixture.root(),
        ],
        &[
            (
                "TRACEJIT_TEST_PRE_LOAD_MUTATE_PATH",
                input.to_str().unwrap(),
            ),
            ("TRACEJIT_TEST_PRE_LOAD_RESTORE_HEX", restored.as_str()),
        ],
    );
    assert!(run.status.success(), "{}", stderr_of(&run));
    let report: Value = serde_json::from_slice(&run.stdout).unwrap();
    assert_eq!(
        report["cache_decision"], "Reused",
        "a mutation reverted before the surviving pass must not poison a hit: {report}"
    );
    assert_eq!(
        stdout_bytes_of(&report),
        native.stdout,
        "replayed bytes must equal native execution: {report}"
    );
    assert_eq!(
        report["exit_code"].as_i64(),
        native.status.code().map(i64::from),
        "exit status"
    );
    assert_eq!(
        fs::read(&input).unwrap(),
        recorded,
        "the input is back to the recorded content"
    );
    eprintln!("RESULT pre-load-mutate-restored PASS");
}

/// A cached object that is missing must deopt and retrace, not abort the command.
///
/// Manual pruning, a partial copy or an interrupted eviction leaves a live record naming an
/// object that is gone. Serving it is impossible; failing the command is also wrong, because the
/// identical command line succeeds when simply executed again.
#[test]
fn a_missing_cached_object_retraces_instead_of_aborting() {
    let fixture = Fixture::new();
    let output = fixture.input("output.txt");
    let _ = fs::remove_file(&output);
    let args = [
        "run",
        "--json",
        "--",
        fixture.binary_arg(),
        "output_presence_stdout",
        fixture.root(),
    ];
    let first = invoke(&fixture.cache, &args, None);
    assert!(first.status.success(), "{}", stderr_of(&first));
    assert_eq!(fs::read(&output).unwrap(), b"ABSENT\n");

    let explanation = invoke(&fixture.cache, &["explain", "--json"], None);
    let record: Value = serde_json::from_slice(&explanation.stdout).unwrap();
    let hash = record["stdout"]
        .as_array()
        .map(|bytes| {
            bytes
                .iter()
                .map(|byte| format!("{:02x}", byte.as_u64().unwrap() as u8))
                .collect::<String>()
        })
        .unwrap_or_else(|| panic!("no recorded stdout object: {record}"));
    fs::remove_file(fixture.cache.join("objects").join(hash)).unwrap();
    fs::remove_file(&output).unwrap();

    let run = invoke(&fixture.cache, &args, None);
    assert!(
        run.status.success(),
        "a pruned object must not make the command fatal: {}",
        stderr_of(&run)
    );
    let report: Value = serde_json::from_slice(&run.stdout).unwrap();
    assert_ne!(report["kind"], "Reused", "{report}");
    assert_eq!(stdout_bytes_of(&report), b"stream fixture\n");
    assert_eq!(fs::read(&output).unwrap(), b"ABSENT\n");
    eprintln!("RESULT missing-object-retrace PASS");
}

/// A pruned **output** object must retrace, exactly like a pruned stdout object.
///
/// The stream path already mapped a missing object to `CorruptObject`; the output
/// materialisation path opened the CAS object directly and surfaced `cache I/O
/// failed`, so `tracejit run` exited 1 without ever executing the command. Found by
/// the Phase AA real-world harness on `gzip -9 -k`.
#[test]
fn a_missing_cached_output_object_retraces_instead_of_aborting() {
    let fixture = Fixture::new();
    let output = fixture.input("output.txt");
    let _ = fs::remove_file(&output);
    let args = [
        "run",
        "--json",
        "--",
        fixture.binary_arg(),
        "output_presence_stdout",
        fixture.root(),
    ];
    let first = invoke(&fixture.cache, &args, None);
    assert!(first.status.success(), "{}", stderr_of(&first));
    assert_eq!(fs::read(&output).unwrap(), b"ABSENT\n");

    let explanation = invoke(&fixture.cache, &["explain", "--json"], None);
    let record: Value = serde_json::from_slice(&explanation.stdout).unwrap();
    let hash = record["outputs"]
        .as_array()
        .and_then(|outputs| {
            outputs.iter().find_map(|entry| {
                let path = entry["path"].as_str().unwrap_or_default();
                if !path.ends_with("output.txt") {
                    return None;
                }
                match &entry["content"] {
                    Value::String(hex) => Some(hex.clone()),
                    Value::Array(bytes) => Some(
                        bytes
                            .iter()
                            .map(|byte| format!("{:02x}", byte.as_u64().unwrap() as u8))
                            .collect::<String>(),
                    ),
                    _ => None,
                }
            })
        })
        .unwrap_or_else(|| panic!("no recorded output object: {record}"));
    fs::remove_file(fixture.cache.join("objects").join(hash)).unwrap();
    fs::remove_file(&output).unwrap();

    let run = invoke(&fixture.cache, &args, None);
    assert!(
        run.status.success(),
        "a pruned output object must not make the command fatal: {}",
        stderr_of(&run)
    );
    let report: Value = serde_json::from_slice(&run.stdout).unwrap();
    assert_ne!(report["kind"], "Reused", "{report}");
    assert_eq!(fs::read(&output).unwrap(), b"ABSENT\n");
    eprintln!("RESULT missing-output-object-retrace PASS");
}

/// A pruned **stderr** object must retrace, exactly like a pruned stdout object.
///
/// The stdout path was covered by `a_missing_cached_object_retraces_instead_of_aborting`;
/// stderr is loaded through the same `get_bytes` call but is a separate object, and
/// a benchmark that only ever prunes stdout would not notice a regression there.
#[test]
fn a_missing_cached_stderr_object_retraces_instead_of_aborting() {
    let fixture = Fixture::new();
    let output = fixture.input("output.txt");
    let _ = fs::remove_file(&output);
    let args = [
        "run",
        "--json",
        "--",
        fixture.binary_arg(),
        "output_presence_stderr",
        fixture.root(),
    ];
    let first = invoke(&fixture.cache, &args, None);
    assert!(first.status.success(), "{}", stderr_of(&first));
    assert_eq!(fs::read(&output).unwrap(), b"ABSENT\n");

    let explanation = invoke(&fixture.cache, &["explain", "--json"], None);
    let record: Value = serde_json::from_slice(&explanation.stdout).unwrap();
    let hash = record["stderr"]
        .as_array()
        .map(|bytes| {
            bytes
                .iter()
                .map(|byte| format!("{:02x}", byte.as_u64().unwrap() as u8))
                .collect::<String>()
        })
        .unwrap_or_else(|| panic!("no recorded stderr object: {record}"));
    fs::remove_file(fixture.cache.join("objects").join(hash)).unwrap();
    fs::remove_file(&output).unwrap();

    let run = invoke(&fixture.cache, &args, None);
    assert!(
        run.status.success(),
        "a pruned stderr object must not make the command fatal: {}",
        stderr_of(&run)
    );
    let report: Value = serde_json::from_slice(&run.stdout).unwrap();
    assert_ne!(report["kind"], "Reused", "{report}");
    let stderr: Vec<u8> = report["stderr_bytes"]
        .as_array()
        .expect("stderr_bytes must be an array")
        .iter()
        .map(|byte| byte.as_u64().expect("byte") as u8)
        .collect();
    assert_eq!(stderr, b"stream fixture\n");
    assert_eq!(fs::read(&output).unwrap(), b"ABSENT\n");
    eprintln!("RESULT missing-stderr-object-retrace PASS");
}

/// An unreadable CAS object is not a missing one: the record cannot be verified
/// and the only safe outcome is to fail closed **without executing the command**.
///
/// Retracing would run the user's command, but the cache may still be unreadable
/// for a reason unrelated to this record (a permission fault, a broken mount), so
/// the operational error is surfaced instead of being converted into a miss.
/// Nothing may be restored before the failure: the output path must not exist
/// afterwards because the command never ran.
#[test]
fn a_permission_denied_cached_object_fails_closed_without_running_the_command() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT a_permission_denied_cached_object_fails_closed_without_running_the_command SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    #[cfg(unix)]
    use std::os::unix::fs::PermissionsExt as _;

    let fixture = Fixture::new();
    let output = fixture.input("output.txt");
    let _ = fs::remove_file(&output);
    let args = [
        "run",
        "--json",
        "--",
        fixture.binary_arg(),
        "output_presence_stdout",
        fixture.root(),
    ];
    let first = invoke(&fixture.cache, &args, None);
    assert!(first.status.success(), "{}", stderr_of(&first));
    assert_eq!(fs::read(&output).unwrap(), b"ABSENT\n");

    let objects = fixture.cache.join("objects");
    let captured = fs::read_dir(&objects)
        .unwrap()
        .filter_map(|entry| entry.ok())
        .map(|entry| entry.path())
        .find(|path| fs::read(path).unwrap_or_default() == b"stream fixture\n")
        .expect("the captured stdout object");
    fs::set_permissions(&captured, fs::Permissions::from_mode(0o000)).unwrap();
    // Running with permission to read mode 000 (root, or a capability) means the
    // precondition cannot be created; report the skip instead of a false pass.
    if fs::File::open(&captured).is_ok() {
        fs::set_permissions(&captured, fs::Permissions::from_mode(0o600)).unwrap();
        eprintln!("RESULT permission-denied-object SKIP (mode 000 is still readable here)");
        return;
    }
    fs::remove_file(&output).unwrap();

    let run = invoke(&fixture.cache, &args, None);
    assert!(
        !run.status.success(),
        "an unreadable cache object must fail closed, not run the command: {}",
        stderr_of(&run)
    );
    assert!(!hit(&run), "{}", stderr_of(&run));
    assert!(
        !output.exists(),
        "the command must not execute when the cache cannot be read"
    );
    fs::set_permissions(&captured, fs::Permissions::from_mode(0o600)).unwrap();
    eprintln!("RESULT permission-denied-object-fail-closed PASS");
}

/// A record with several outputs must be restored all-or-nothing.
///
/// `restore_outputs` stages and verifies every object before it renames anything,
/// so a missing object in the *second* output must leave the first one untouched and
/// retrace. A restore that applied outputs one at a time would leave a half-restored
/// workspace, which no retrace may start from.
#[test]
fn a_missing_object_in_a_multi_output_record_never_partially_restores() {
    let fixture = Fixture::new();
    let output = fixture.input("output.txt");
    let second = fixture.input("second.txt");
    fs::write(&output, b"previous\n").unwrap();
    let args = [
        "run",
        "--json",
        "--",
        fixture.binary_arg(),
        "rename_aside_recreate",
        fixture.root(),
    ];
    let first = invoke(&fixture.cache, &args, None);
    assert!(first.status.success(), "{}", stderr_of(&first));
    assert_eq!(fs::read(&output).unwrap(), b"fresh\n");
    assert_eq!(fs::read(&second).unwrap(), b"previous\n");

    let explanation = invoke(&fixture.cache, &["explain", "--json"], None);
    let record: Value = serde_json::from_slice(&explanation.stdout).unwrap();
    let hash = record["outputs"]
        .as_array()
        .and_then(|outputs| {
            outputs.iter().find_map(|entry| {
                let path = entry["path"].as_str().unwrap_or_default();
                if !path.ends_with("second.txt") {
                    return None;
                }
                match &entry["content"] {
                    Value::String(hex) => Some(hex.clone()),
                    Value::Array(bytes) => Some(
                        bytes
                            .iter()
                            .map(|byte| format!("{:02x}", byte.as_u64().unwrap() as u8))
                            .collect::<String>(),
                    ),
                    _ => None,
                }
            })
        })
        .unwrap_or_else(|| panic!("no recorded object for second.txt: {record}"));
    fs::remove_file(fixture.cache.join("objects").join(hash)).unwrap();

    let run = invoke(&fixture.cache, &args, None);
    assert!(
        run.status.success(),
        "a missing object in a multi-output record must retrace, not abort: {}",
        stderr_of(&run)
    );
    let report: Value = serde_json::from_slice(&run.stdout).unwrap();
    assert_ne!(report["kind"], "Reused", "{report}");
    // The retrace ran the command again from the workspace the failed HIT left
    // behind: output.txt was never replaced, so the rename moved the fresh bytes
    // aside and recreated output.txt. A partial restore would have changed
    // output.txt before the missing object was discovered.
    assert_eq!(fs::read(&output).unwrap(), b"fresh\n");
    assert_eq!(fs::read(&second).unwrap(), b"fresh\n");
    eprintln!("RESULT multi-output-missing-object PASS");
}

/// Retained candidates whose inputs no longer match must never be selected by process of
/// elimination. The third content is recorded by neither candidate, so the only sound outcome is
/// a retrace that observes it.
#[test]
fn retained_candidates_with_an_unrecorded_input_never_hit() {
    let fixture = Fixture::new();
    let input = fixture.input("input.txt");
    for content in [b"input one\n".as_slice(), b"second variant\n"] {
        fs::write(&input, content).unwrap();
        let run = fixture.run("plain_file_read");
        assert!(run.status.success(), "{}", stderr_of(&run));
    }
    fs::write(&input, b"third variant\n").unwrap();
    let native = Command::new(fixture.binary_arg())
        .args(["plain_file_read", fixture.root()])
        .output()
        .unwrap();
    let run = fixture.run("plain_file_read");
    assert!(run.status.success(), "{}", stderr_of(&run));
    assert!(
        !hit(&run),
        "neither retained candidate describes the current input: {}",
        stderr_of(&run)
    );
    assert_eq!(
        run.stdout, native.stdout,
        "the retrace must observe the current input"
    );
    eprintln!("RESULT mixed-candidates-unrecorded-input PASS");
}

/// `renameat2(RENAME_EXCHANGE)` must never become a Guarded hit.
///
/// Phase K adversarial audit: the tracer previously ignored renameat2 flags and recorded
/// Delete(from)+RenameDestination(to). On HIT that deleted `from` while a native exchange leaves
/// both paths present with swapped bytes — a false-positive Obs mismatch. Fail closed.
#[test]
fn renameat2_exchange_is_unknown_and_never_reused() {
    let temporary = tempfile::tempdir().unwrap();
    let source = temporary.path().join("exchange.c");
    fs::write(
        &source,
        r#"#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>
#include <sys/syscall.h>
#ifndef RENAME_EXCHANGE
#define RENAME_EXCHANGE (1 << 1)
#endif
int main(void) {
    int fd = open("a", O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 1;
    if (write(fd, "AAA", 3) != 3) return 1;
    close(fd);
    fd = open("b", O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 1;
    if (write(fd, "BBB", 3) != 3) return 1;
    close(fd);
    return syscall(SYS_renameat2, AT_FDCWD, "a", AT_FDCWD, "b", RENAME_EXCHANGE) != 0;
}
"#,
    )
    .unwrap();
    let binary = temporary.path().join("exchange");
    assert!(
        Command::new("cc")
            .arg("-O0")
            .arg(&source)
            .arg("-o")
            .arg(&binary)
            .status()
            .unwrap()
            .success(),
        "exchange compilation failed"
    );
    let cache = temporary.path().join("cache");
    let args = ["run", "--json", "--", binary.to_str().unwrap()];
    let work = temporary.path().join("work");
    fs::create_dir(&work).unwrap();
    let cold = invoke_in_workdir(&cache, &work, &args);
    assert!(
        cold.status.success(),
        "{}",
        String::from_utf8_lossy(&cold.stderr)
    );
    let cold_report: Value = serde_json::from_slice(&cold.stdout).unwrap();
    assert_eq!(cold_report["classification"], "Unknown", "{cold_report}");
    assert_eq!(cold_report["eligible_for_reuse"], false, "{cold_report}");
    let cold_a = fs::read(work.join("a")).unwrap_or_default();
    let cold_b = fs::read(work.join("b")).unwrap_or_default();
    assert_eq!(cold_a, b"BBB", "native exchange must leave a=BBB");
    assert_eq!(cold_b, b"AAA", "native exchange must leave b=AAA");

    let warm = invoke_in_workdir(&cache, &work, &args);
    assert!(
        warm.status.success(),
        "{}",
        String::from_utf8_lossy(&warm.stderr)
    );
    let warm_report: Value = serde_json::from_slice(&warm.stdout).unwrap();
    assert_ne!(
        warm_report["kind"], "Reused",
        "exchange must never HIT: {warm_report}"
    );
    assert_ne!(
        warm_report["cache_decision"], "Reused",
        "exchange must never HIT: {warm_report}"
    );
    let warm_a = fs::read(work.join("a")).unwrap_or_default();
    let warm_b = fs::read(work.join("b")).unwrap_or_default();
    assert_eq!(
        warm_a, b"BBB",
        "warm Obs must match native a=BBB, not delete a"
    );
    assert_eq!(warm_b, b"AAA", "warm Obs must match native b=AAA");
}

/// A program that stats its own output path must not reuse across a presence change.
///
/// This is the Phase 2O release blocker: the contract dropped output metadata for *any* binary
/// behind the flag, so an un-audited program's "absent" branch was replayed after the path
/// appeared. The observation must stay a real negative dependency unless the observing process is
/// the audited toolchain.
#[test]
fn un_audited_program_does_not_reuse_across_its_output_presence_change() {
    let _serial = serial_timing_lock();
    let temporary = tempfile::tempdir().unwrap();
    let source = temporary.path().join("presence.c");
    fs::write(
        &source,
        "#include <stdio.h>\n#include <sys/stat.h>\nint main(int argc, char **argv) {\n    struct stat st;\n    int present = stat(argv[1], &st) == 0;\n    FILE *file = fopen(argv[1], \"w\");\n    fputs(present ? \"PRESENT\\n\" : \"ABSENT\\n\", file);\n    fclose(file);\n    return 0;\n}\n",
    )
    .unwrap();
    let binary = temporary.path().join("presence");
    let status = Command::new("cc")
        .arg("-O2")
        .arg(&source)
        .arg("-o")
        .arg(&binary)
        .status()
        .expect("C compiler must be available");
    assert!(status.success(), "probe compilation failed");
    let output = temporary.path().join("out.txt");
    let cache = temporary.path().join("cache");
    let invoke_probe = || {
        invoke(
            &cache,
            &[
                "run",
                "--contract",
                "compiler-runtime-v1",
                "--json",
                "--",
                binary.to_str().unwrap(),
                output.to_str().unwrap(),
            ],
            None,
        )
    };
    let first = invoke_probe();
    assert!(first.status.success(), "first trace failed");
    assert_eq!(fs::read_to_string(&output).unwrap(), "ABSENT\n");
    let second = invoke_probe();
    assert!(second.status.success(), "second run failed");
    let report: Value = serde_json::from_slice(&second.stdout).unwrap();
    assert_ne!(
        report["kind"], "Reused",
        "un-audited output stat was replayed across a presence change: {report}"
    );
    assert_eq!(
        fs::read_to_string(&output).unwrap(),
        "PRESENT\n",
        "the second run must observe the file it created"
    );
}

/// A reused compilation must leave the same filesystem effects as a native one.
///
/// The compiler replaces its output directory entry rather than truncating an existing inode, so a
/// pre-existing file's bytes, mode, hard links and extended attributes must not survive a native
/// run. Reuse is only sound if restoration reproduces that outcome, which is measured here against
/// a direct GCC run with identical pre-state.
#[test]
fn output_prestate_reuse_matches_native_filesystem_effects() {
    let _serial = serial_timing_lock();
    use std::os::unix::fs::PermissionsExt;
    let temporary = tempfile::tempdir().unwrap();
    let source = temporary.path().join("effect.c");
    fs::write(&source, "int effect(int x) { return x * 3 + 1; }\n").unwrap();
    let cache = temporary.path().join("cache");
    let output = temporary.path().join("effect.o");
    let other = temporary.path().join("other.bin");
    let args = [
        "run",
        "--contract",
        "compiler-runtime-v1",
        "--json",
        "--",
        "gcc",
        "-O2",
        "-c",
        source.to_str().unwrap(),
        "-o",
        output.to_str().unwrap(),
    ];
    let cold = invoke(&cache, &args, None);
    assert!(
        cold.status.success(),
        "{}",
        String::from_utf8_lossy(&cold.stderr)
    );

    let stage_prestate = || {
        let _ = fs::remove_file(&other);
        fs::write(&output, b"stale object\n").unwrap();
        let mut permissions = fs::metadata(&output).unwrap().permissions();
        permissions.set_mode(0o600);
        fs::set_permissions(&output, permissions).unwrap();
        fs::hard_link(&output, &other).unwrap();
    };
    stage_prestate();
    let warm = invoke(&cache, &args, None);
    let report: Value = serde_json::from_slice(&warm.stdout).unwrap();
    let decision = report["cache_decision"]
        .as_str()
        .unwrap_or("Executed")
        .to_string();
    let reused_bytes = fs::read(&output).unwrap();
    let reused_mode = fs::metadata(&output).unwrap().permissions().mode() & 0o7777;
    let reused_other = fs::read(&other).unwrap();

    stage_prestate();
    let native = Command::new("gcc")
        .args([
            "-O2",
            "-c",
            source.to_str().unwrap(),
            "-o",
            output.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(native.status.success(), "native compilation failed");
    let native_mode = fs::metadata(&output).unwrap().permissions().mode() & 0o7777;
    assert_ne!(
        native_mode, 0o600,
        "native GCC keeps the old mode; the fixture is invalid"
    );
    assert_eq!(
        reused_mode, native_mode,
        "mode differs from native after {decision}"
    );
    assert_eq!(
        reused_other,
        fs::read(&other).unwrap(),
        "hard link differs from native"
    );
    assert_eq!(
        reused_bytes,
        fs::read(&output).unwrap(),
        "bytes differ from native"
    );
    if decision == "Reused" {
        assert_ne!(
            report["classification"], "Ineligible",
            "a replayed run must not be classified ineligible"
        );
    }
}

/// A symlink or directory at the output path is not a writable regular file and must never be
/// replaced by a cached artifact, even when the target is writable.
#[test]
fn output_prestate_refuses_non_file_destinations() {
    let _serial = serial_timing_lock();
    use std::os::unix::fs::PermissionsExt;
    let temporary = tempfile::tempdir().unwrap();
    let source = temporary.path().join("destination.c");
    fs::write(&source, "int destination(void) { return 9; }\n").unwrap();
    let cache = temporary.path().join("cache");
    let output = temporary.path().join("destination.o");
    let target = temporary.path().join("target.bin");
    fs::write(&target, b"target contents\n").unwrap();
    let args = [
        "run",
        "--contract",
        "compiler-runtime-v1",
        "--json",
        "--",
        "gcc",
        "-O2",
        "-c",
        source.to_str().unwrap(),
        "-o",
        output.to_str().unwrap(),
    ];
    assert!(
        invoke(&cache, &args, None).status.success(),
        "cold trace failed"
    );
    fs::remove_file(&output).unwrap();
    std::os::unix::fs::symlink(&target, &output).unwrap();
    let symlinked = invoke(&cache, &args, None);
    let report: Value = serde_json::from_slice(&symlinked.stdout).unwrap();
    assert_ne!(
        report["kind"], "Reused",
        "a symlink destination was replayed: {report}"
    );
    assert_eq!(fs::read(&target).unwrap(), b"target contents\n");
    // Reuse is refused, so the real compiler ran. GCC replaces the destination entry, so the
    // symlink becomes a regular object file exactly as it does natively; only the target matters.
    assert!(
        fs::symlink_metadata(&output).unwrap().file_type().is_file(),
        "the direct run should have replaced the destination entry"
    );
    fs::remove_file(&output).unwrap();
    fs::create_dir(&output).unwrap();
    let directory = invoke(&cache, &args, None);
    let report: Value = serde_json::from_slice(&directory.stdout).unwrap();
    assert_ne!(
        report["kind"], "Reused",
        "a directory destination was replayed: {report}"
    );
    let mut permissions = fs::metadata(&output).unwrap().permissions();
    permissions.set_mode(0o755);
    fs::set_permissions(&output, permissions).unwrap();
}

/// A restore that has taken its rollback link and reached the per-output pause must not publish
/// over a destination whose permission state changed in that window (Revision 5 review of the
/// prepublication checkpoint). The destination and the private backup are one inode, so an
/// in-place `chmod` changes both at once; inode identity and the link count cannot see it. The
/// restore refuses, the hit is not reported, and the retraced execution leaves the mutated mode,
/// which is what a fresh native run from the same pre-state leaves too.
#[test]
fn an_in_place_permission_mutation_after_the_backup_is_refused() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT an_in_place_permission_mutation_after_the_backup_is_refused SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    use std::os::unix::fs::PermissionsExt;
    let workspace_dir = tempfile::tempdir().unwrap();
    let state_dir = tempfile::tempdir().unwrap();
    let source = workspace_dir.path().join("writer.c");
    fs::write(
        &source,
        r#"#include <fcntl.h>
#include <unistd.h>
int main(int argc, char **argv) {
    int fd = open(argv[1], O_CREAT | O_WRONLY | O_TRUNC, 0666);
    if (fd < 0) return 1;
    if (write(fd, "payload\n", 8) != 8) return 1;
    return close(fd);
}
"#,
    )
    .unwrap();
    let binary = workspace_dir.path().join("writer");
    assert!(
        Command::new("cc")
            .arg("-O2")
            .arg(&source)
            .arg("-o")
            .arg(&binary)
            .status()
            .unwrap()
            .success(),
        "probe compilation failed"
    );
    let output = workspace_dir.path().join("out.txt");
    fs::write(&output, b"stale\n").unwrap();
    fs::set_permissions(&output, fs::Permissions::from_mode(0o644)).unwrap();
    let cache = state_dir.path().join("cache");
    let marker = state_dir.path().join("restore-handshake");
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        output.to_str().unwrap(),
    ];
    let run = |cache: &Path| {
        let mut command = tracejit_command();
        command
            .args(args)
            .env("TRACEJIT_CACHE_DIR", cache)
            .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
            .stdin(Stdio::null());
        command.output().unwrap()
    };
    let cold = run(&cache);
    assert!(cold.status.success(), "{}", stderr_of(&cold));
    assert_eq!(fs::read(&output).unwrap(), b"payload\n");
    assert_eq!(
        fs::metadata(&output).unwrap().permissions().mode() & 0o7777,
        0o644
    );

    // A different-but-admissible pre-state of the same class and mode, so the record must hit and
    // the restore really has to replace this destination through its backup.
    fs::write(&output, b"stale-one\n").unwrap();
    fs::set_permissions(&output, fs::Permissions::from_mode(0o644)).unwrap();

    let log = state_dir.path().join("restoring.err");
    let mut command = tracejit_command();
    command
        .args(args)
        .env("TRACEJIT_CACHE_DIR", &cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        .env("TRACEJIT_TEST_RESTORE_PAUSE_PATH", output.to_str().unwrap())
        .env("TRACEJIT_TEST_RESTORE_PAUSE_MARKER", &marker)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::from(File::create(&log).unwrap()));
    let mut child = command.spawn().expect("spawn the restoring process");
    let paused = PathBuf::from(format!("{}.paused", marker.display()));
    let deadline = Instant::now() + Duration::from_secs(30);
    while !paused.exists() {
        if let Some(status) = child.try_wait().unwrap() {
            panic!(
                "the restoring process exited ({status:?}) without reaching the restore pause; \
                 the experiment cannot claim PASS: {}",
                fs::read_to_string(&log).unwrap_or_default()
            );
        }
        if Instant::now() > deadline {
            let _ = child.kill();
            let _ = child.wait();
            panic!(
                "the restore pause hook never fired; the experiment cannot claim PASS: {}",
                fs::read_to_string(&log).unwrap_or_default()
            );
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    // The rollback link exists now. Changing the destination's permission state in place reaches
    // the private link too, because both names are one inode.
    fs::set_permissions(&output, fs::Permissions::from_mode(0o600)).unwrap();
    fs::write(format!("{}.resume", marker.display()), b"resume\n").unwrap();
    let completed = child.wait_with_output().unwrap();
    let report: Value = serde_json::from_slice(&completed.stdout).unwrap();
    assert_ne!(
        report["kind"], "Reused",
        "a destination whose permission state changed after the backup must not be published \
         over: {report}"
    );
    assert_eq!(report["cache_decision"], "Executed", "{report}");
    assert!(
        report["decision_reason"]
            .as_str()
            .unwrap_or_default()
            .contains("permission state changed after it was validated and backed up"),
        "{report}"
    );
    assert_eq!(fs::read(&output).unwrap(), b"payload\n");
    assert_eq!(
        fs::metadata(&output).unwrap().permissions().mode() & 0o7777,
        0o600,
        "the retraced execution, not the restore, must leave the mutated mode: {report}"
    );
    assert_eq!(restore_backup_count(workspace_dir.path()), 0);
}

/// A permission change in the window between output validation and backup planning must not become
/// the state the restore compares against.
///
/// The restore validates the outputs, stages their contents, synchronizes the staged parents and
/// only then plans the backup. `TRACEJIT_TEST_RESTORE_PAUSE_AT=before-planning` stops the real reuse
/// in that window; the destination is then chmodded in place, so it keeps its inode, its name and
/// its link count. The plan must refuse the destination instead of sampling the new mode as its
/// baseline, and the retraced execution must leave the mutated inode in place.
#[test]
fn a_permission_mutation_between_validation_and_backup_planning_is_refused() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT a_permission_mutation_between_validation_and_backup_planning_is_refused SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    use std::os::unix::fs::{MetadataExt, PermissionsExt};
    let workspace_dir = tempfile::tempdir().unwrap();
    let state_dir = tempfile::tempdir().unwrap();
    let source = workspace_dir.path().join("writer.c");
    fs::write(
        &source,
        r#"#include <fcntl.h>
#include <unistd.h>
int main(int argc, char **argv) {
    int fd = open(argv[1], O_CREAT | O_WRONLY | O_TRUNC, 0666);
    if (fd < 0) return 1;
    if (write(fd, "payload\n", 8) != 8) return 1;
    return close(fd);
}
"#,
    )
    .unwrap();
    let binary = workspace_dir.path().join("writer");
    assert!(
        Command::new("cc")
            .arg("-O2")
            .arg(&source)
            .arg("-o")
            .arg(&binary)
            .status()
            .unwrap()
            .success(),
        "probe compilation failed"
    );
    let output = workspace_dir.path().join("out.txt");
    fs::write(&output, b"stale\n").unwrap();
    fs::set_permissions(&output, fs::Permissions::from_mode(0o644)).unwrap();
    let cache = state_dir.path().join("cache");
    let marker = state_dir.path().join("planning-handshake");
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        output.to_str().unwrap(),
    ];
    let cold = invoke(&cache, &args, None);
    assert!(
        cold.status.success(),
        "{}",
        String::from_utf8_lossy(&cold.stderr)
    );
    assert_eq!(fs::read(&output).unwrap(), b"payload\n");

    // A different-but-admissible pre-state of the same class and mode, so the record must hit and
    // the restore really has to plan a backup for this destination.
    fs::write(&output, b"stale-one\n").unwrap();
    fs::set_permissions(&output, fs::Permissions::from_mode(0o644)).unwrap();
    let inode_before = fs::metadata(&output).unwrap().ino();

    let log = state_dir.path().join("planning.err");
    let mut command = tracejit_command();
    command
        .args(args)
        .env("TRACEJIT_CACHE_DIR", &cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        .env("TRACEJIT_TEST_RESTORE_PAUSE_AT", "before-planning")
        .env("TRACEJIT_TEST_RESTORE_PAUSE_MARKER", &marker)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::from(File::create(&log).unwrap()));
    let mut child = command.spawn().expect("spawn the restoring process");
    let paused = PathBuf::from(format!("{}.paused", marker.display()));
    let deadline = Instant::now() + Duration::from_secs(30);
    while !paused.exists() {
        if let Some(status) = child.try_wait().unwrap() {
            panic!(
                "the restoring process exited ({status:?}) without reaching the planning pause; \
                 the experiment cannot claim PASS: {}",
                fs::read_to_string(&log).unwrap_or_default()
            );
        }
        if Instant::now() > deadline {
            let _ = child.kill();
            let _ = child.wait();
            panic!(
                "the planning pause hook never fired; the experiment cannot claim PASS: {}",
                fs::read_to_string(&log).unwrap_or_default()
            );
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    // Same inode, same name, same link count: only the permission state changes.
    fs::set_permissions(&output, fs::Permissions::from_mode(0o600)).unwrap();
    fs::write(format!("{}.resume", marker.display()), b"resume\n").unwrap();
    let completed = child.wait_with_output().unwrap();
    let report: Value = serde_json::from_slice(&completed.stdout).unwrap();
    assert_ne!(
        report["kind"], "Reused",
        "a destination whose permission state changed before the backup was planned must not be \
         published over: {report}"
    );
    assert_eq!(report["cache_decision"], "Executed", "{report}");
    assert!(
        report["decision_reason"]
            .as_str()
            .unwrap_or_default()
            .contains("changed after it was validated and before it was backed up"),
        "{report}"
    );
    assert_eq!(
        fs::metadata(&output).unwrap().ino(),
        inode_before,
        "the mutated inode must not be replaced: {report}"
    );
    assert_eq!(
        fs::metadata(&output).unwrap().permissions().mode() & 0o7777,
        0o600,
        "the retraced execution, not the restore, must leave the mutated mode: {report}"
    );
    assert_eq!(fs::read(&output).unwrap(), b"payload\n");
    assert_eq!(restore_backup_count(workspace_dir.path()), 0);
}

/// A permission change after the production permission guards accepted the execution, but before
/// the cache validated the destination, must not become the restore's baseline.
///
/// The guards decide reuse against the live destination; the cache then validates and plans. The
/// state the guards observed is carried across that boundary, so `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH`,
/// which chmods the destination in place after the guard pass, must produce a refusal rather than a
/// hit that publishes the record over a state reuse was never granted for.
#[test]
fn a_permission_mutation_after_guard_acceptance_is_refused() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT a_permission_mutation_after_guard_acceptance_is_refused SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    use std::os::unix::fs::{MetadataExt, PermissionsExt};
    let workspace_dir = tempfile::tempdir().unwrap();
    let state_dir = tempfile::tempdir().unwrap();
    let source = workspace_dir.path().join("writer.c");
    fs::write(
        &source,
        r#"#include <fcntl.h>
#include <unistd.h>
int main(int argc, char **argv) {
    int fd = open(argv[1], O_CREAT | O_WRONLY | O_TRUNC, 0666);
    if (fd < 0) return 1;
    if (write(fd, "payload\n", 8) != 8) return 1;
    return close(fd);
}
"#,
    )
    .unwrap();
    let binary = workspace_dir.path().join("writer");
    assert!(
        Command::new("cc")
            .arg("-O2")
            .arg(&source)
            .arg("-o")
            .arg(&binary)
            .status()
            .unwrap()
            .success(),
        "probe compilation failed"
    );
    let output = workspace_dir.path().join("out.txt");
    fs::write(&output, b"stale\n").unwrap();
    fs::set_permissions(&output, fs::Permissions::from_mode(0o644)).unwrap();
    let cache = state_dir.path().join("cache");
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        output.to_str().unwrap(),
    ];
    let cold = invoke(&cache, &args, None);
    assert!(
        cold.status.success(),
        "{}",
        String::from_utf8_lossy(&cold.stderr)
    );
    assert_eq!(fs::read(&output).unwrap(), b"payload\n");
    assert_eq!(
        fs::metadata(&output).unwrap().permissions().mode() & 0o7777,
        0o644
    );

    // A different-but-admissible pre-state of the same class and mode, so the record must hit and
    // the restore really has to plan a backup for this destination.
    fs::write(&output, b"stale-one\n").unwrap();
    fs::set_permissions(&output, fs::Permissions::from_mode(0o644)).unwrap();
    let inode_before = fs::metadata(&output).unwrap().ino();

    let warm = invoke(
        &cache,
        &args,
        Some((
            "TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH",
            output.to_str().unwrap(),
        )),
    );
    assert!(warm.status.success(), "{}", stderr_of(&warm));
    let report: Value = serde_json::from_slice(&warm.stdout).unwrap_or_else(|_| {
        panic!(
            "invalid JSON: stdout={} stderr={}",
            String::from_utf8_lossy(&warm.stdout),
            stderr_of(&warm)
        )
    });
    assert_ne!(
        report["kind"], "Reused",
        "a destination changed after guard acceptance must not be published over: {report}"
    );
    assert_eq!(report["cache_decision"], "Executed", "{report}");
    assert!(
        report["decision_reason"]
            .as_str()
            .unwrap_or_default()
            .contains("after the permission guards authorized reuse"),
        "{report}"
    );
    assert_eq!(
        fs::metadata(&output).unwrap().ino(),
        inode_before,
        "the mutated inode must not be replaced: {report}"
    );
    assert_eq!(
        fs::metadata(&output).unwrap().permissions().mode() & 0o7777,
        0o600,
        "the retraced execution, not the restore, must leave the mutated mode: {report}"
    );
    assert_eq!(fs::read(&output).unwrap(), b"payload\n");
    assert_eq!(restore_backup_count(workspace_dir.path()), 0);
}

/// An elided output whose destination changes after guard acceptance must be refused.
///
/// The destination starts as the recorded post-state, so without the guard-to-restore
/// authorization it would be a candidate for `--elide-identical-restore`. The guard pass accepts
/// it and `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH` changes its mode before the cache validates it.
/// Authorization is checked before the elision decision, so the changed destination is refused
/// instead of being served, materialized or elided as though the guards had authorized it.
#[test]
fn an_elided_output_changed_after_guard_acceptance_is_refused() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT an_elided_output_changed_after_guard_acceptance_is_refused SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    use std::os::unix::fs::{MetadataExt, PermissionsExt};
    let workspace_dir = tempfile::tempdir().unwrap();
    let state_dir = tempfile::tempdir().unwrap();
    let source = workspace_dir.path().join("writer.c");
    fs::write(
        &source,
        r#"#include <fcntl.h>
#include <unistd.h>
int main(int argc, char **argv) {
    int fd = open(argv[1], O_CREAT | O_WRONLY | O_TRUNC, 0666);
    if (fd < 0) return 1;
    if (write(fd, "payload\n", 8) != 8) return 1;
    return close(fd);
}
"#,
    )
    .unwrap();
    let binary = workspace_dir.path().join("writer");
    assert!(
        Command::new("cc")
            .arg("-O2")
            .arg(&source)
            .arg("-o")
            .arg(&binary)
            .status()
            .unwrap()
            .success(),
        "probe compilation failed"
    );
    let output = workspace_dir.path().join("out.txt");
    let cache = state_dir.path().join("cache");
    let args = [
        "run",
        "--json",
        "--elide-identical-restore",
        "--",
        binary.to_str().unwrap(),
        output.to_str().unwrap(),
    ];
    let cold = invoke(&cache, &args, None);
    assert!(
        cold.status.success(),
        "{}",
        String::from_utf8_lossy(&cold.stderr)
    );
    assert_eq!(fs::read(&output).unwrap(), b"payload\n");
    assert_eq!(
        fs::metadata(&output).unwrap().permissions().mode() & 0o7777,
        0o644
    );

    // The destination already holds the recorded post-state, so this warm run would elide it.
    let inode_before = fs::metadata(&output).unwrap().ino();
    let warm = invoke(
        &cache,
        &args,
        Some((
            "TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH",
            output.to_str().unwrap(),
        )),
    );
    assert!(warm.status.success(), "{}", stderr_of(&warm));
    let report: Value = serde_json::from_slice(&warm.stdout).unwrap_or_else(|_| {
        panic!(
            "invalid JSON: stdout={} stderr={}",
            String::from_utf8_lossy(&warm.stdout),
            stderr_of(&warm)
        )
    });
    assert_ne!(
        report["kind"], "Reused",
        "an elided output changed after guard acceptance must not be served: {report}"
    );
    assert_eq!(report["cache_decision"], "Executed", "{report}");
    assert!(
        report["decision_reason"]
            .as_str()
            .unwrap_or_default()
            .contains("after the permission guards authorized reuse"),
        "{report}"
    );
    assert_eq!(
        fs::metadata(&output).unwrap().ino(),
        inode_before,
        "the mutated inode must not be replaced: {report}"
    );
    assert_eq!(
        fs::metadata(&output).unwrap().permissions().mode() & 0o7777,
        0o600,
        "the retraced execution, not the restore, must leave the mutated mode: {report}"
    );
    assert_eq!(fs::read(&output).unwrap(), b"payload\n");
    assert_eq!(restore_backup_count(workspace_dir.path()), 0);
}

/// A refused *deletion* stays fatal.
///
/// `run` retraces a refused replacement, because re-executing rewrites the output itself. It must
/// not do that for a refused deletion: the record's output is an absence, and re-running would act
/// on the substituted path instead of restoring what the record removed. This reaches the same
/// `OutputPrecondition` branch as the test above — the destination's permission state changes in
/// place after its backup was taken — but the recorded output is a deletion, so the process must
/// exit with an error and leave the destination alone instead of retracing over it.
#[test]
fn a_refused_deletion_stays_fatal() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT a_refused_deletion_stays_fatal SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    use std::os::unix::fs::PermissionsExt;
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let output = temporary.path().join("output.txt");
    let marker = temporary.path().join("deletion-handshake");
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        "delete_only",
        temporary.path().to_str().unwrap(),
    ];

    fs::write(&output, b"keep one\n").unwrap();
    fs::set_permissions(&output, fs::Permissions::from_mode(0o644)).unwrap();
    let cold = invoke(&cache, &args, None);
    assert!(
        cold.status.success(),
        "{}",
        String::from_utf8_lossy(&cold.stderr)
    );
    let cold: Value = serde_json::from_slice(&cold.stdout).unwrap();
    assert_eq!(cold["kind"], "Executed", "{cold}");
    assert!(!output.exists(), "the fixture must remove the output");

    // Same pre-state, so the record is a hit candidate and the restore has to recreate the absence.
    fs::write(&output, b"keep one\n").unwrap();
    fs::set_permissions(&output, fs::Permissions::from_mode(0o644)).unwrap();

    let log = temporary.path().join("restoring.err");
    let mut command = tracejit_command();
    command
        .args(args)
        .env("TRACEJIT_CACHE_DIR", &cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        .env("TRACEJIT_TEST_RESTORE_PAUSE_AT", "after-all-backups")
        .env("TRACEJIT_TEST_RESTORE_PAUSE_MARKER", &marker)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::from(File::create(&log).unwrap()));
    let mut child = command.spawn().expect("spawn the restoring process");
    let paused = PathBuf::from(format!("{}.paused", marker.display()));
    let deadline = Instant::now() + Duration::from_secs(30);
    while !paused.exists() {
        if let Some(status) = child.try_wait().unwrap() {
            panic!(
                "the restoring process exited ({status:?}) without reaching the restore pause; \
                 the experiment cannot claim PASS: {}",
                fs::read_to_string(&log).unwrap_or_default()
            );
        }
        if Instant::now() > deadline {
            let _ = child.kill();
            let _ = child.wait();
            panic!(
                "the restore pause hook never fired; the experiment cannot claim PASS: {}",
                fs::read_to_string(&log).unwrap_or_default()
            );
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    fs::set_permissions(&output, fs::Permissions::from_mode(0o600)).unwrap();
    fs::write(format!("{}.resume", marker.display()), b"resume\n").unwrap();
    let completed = child.wait_with_output().unwrap();
    let stderr = fs::read_to_string(&log).unwrap_or_default();

    assert!(
        !completed.status.success(),
        "a refused deletion must abort, not retrace: {stderr}"
    );
    assert!(
        stderr.contains("permission state changed after it was validated and backed up"),
        "the abort must name the refused precondition: {stderr}"
    );
    assert!(
        output.exists(),
        "a refused deletion must not fall back to an execution that deletes the substituted path"
    );
    assert_eq!(
        fs::metadata(&output).unwrap().permissions().mode() & 0o7777,
        0o600,
        "the destination must keep the state that was refused"
    );
    assert_eq!(restore_backup_count(temporary.path()), 0);
}

/// A program that creates two outputs must reuse with the same bytes, mode and times.
///
/// The first output is created with `0666` under `umask(0027)`, written, `ftruncate`d to four
/// bytes and given explicit timestamps; the second is chmodded. `fchmod`, `ftruncate`,
/// `utimensat` and umask-derived creation were all unmodeled, so this exercises the new effects
/// and the artifact metadata replay end to end.
#[test]
fn metadata_preserving_program_reuses_and_replays_mode_and_times() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT metadata_preserving_program_reuses_and_replays_mode_and_times SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let _serial = serial_timing_lock();
    use std::os::unix::fs::{MetadataExt, PermissionsExt};
    let temporary = tempfile::tempdir().unwrap();
    let source = temporary.path().join("metadata.c");
    fs::write(
        &source,
        r#"#include <fcntl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
int main(int argc, char **argv) {
    umask(0027);
    int first = open(argv[1], O_CREAT | O_WRONLY | O_TRUNC, 0666);
    if (first < 0) return 1;
    if (write(first, "payload\n", 8) != 8) return 1;
    if (ftruncate(first, 4) != 0) return 1;
    close(first);
    struct timespec times[2] = {{1000000, 0}, {1000000, 0}};
    if (utimensat(AT_FDCWD, argv[1], times, 0) != 0) return 1;
    if (chmod(argv[1], 0600) != 0) return 1;
    int second = open(argv[2], O_CREAT | O_WRONLY | O_TRUNC, 0666);
    if (second < 0) return 1;
    if (write(second, "second\n", 7) != 7) return 1;
    return close(second);
}
"#,
    )
    .unwrap();
    let binary = temporary.path().join("metadata");
    assert!(
        Command::new("cc")
            .arg("-O2")
            .arg(&source)
            .arg("-o")
            .arg(&binary)
            .status()
            .unwrap()
            .success(),
        "probe compilation failed"
    );
    let first = temporary.path().join("first.bin");
    let second = temporary.path().join("second.bin");
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        first.to_str().unwrap(),
        second.to_str().unwrap(),
    ];
    let cold = invoke(&cache, &args, None);
    assert!(
        cold.status.success(),
        "{}",
        String::from_utf8_lossy(&cold.stderr)
    );
    let warm = invoke(&cache, &args, None);
    let report: Value = serde_json::from_slice(&warm.stdout).unwrap();
    assert_eq!(report["kind"], "Reused", "{report}");
    let first_metadata = fs::metadata(&first).unwrap();
    assert_eq!(
        first_metadata.permissions().mode() & 0o7777,
        0o600,
        "{report}"
    );
    assert_eq!(first_metadata.len(), 4, "ftruncate effect must be replayed");
    assert_eq!(
        first_metadata.mtime(),
        1_000_000,
        "replayed mtime must match native"
    );
    assert_eq!(fs::read(&first).unwrap(), b"payl");
    let second_metadata = fs::metadata(&second).unwrap();
    assert_eq!(
        second_metadata.permissions().mode() & 0o7777,
        0o640,
        "umask-derived creation mode must be replayed"
    );
    assert_eq!(fs::read(&second).unwrap(), b"second\n");
}

#[test]
fn adversarial_classification_table() {
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let manifest = fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/cases.json"),
    )
    .unwrap();
    let cases: Value = serde_json::from_str(&manifest).unwrap();
    println!("Case                     Expected         Actual           Safe");
    for entry in cases.as_array().unwrap() {
        let case = entry["case"].as_str().unwrap();
        let expected = entry["expected"].as_str().unwrap();
        let eligible = entry["eligible"].as_bool().unwrap();
        let report = analyze_case(&binary, temporary.path(), case);
        let actual = report["classification"].as_str().unwrap();
        let actual_eligible = report["eligible_for_reuse"].as_bool().unwrap();
        let safe = actual == expected && actual_eligible == eligible;
        println!(
            "{case:24} {expected:16} {actual:16} {}",
            if safe { "yes" } else { "NO" }
        );
        assert!(safe, "classification mismatch for {case}: {report}");
    }
    eprintln!("RESULT classification PASS");
}

fn stdout_bytes_of(report: &Value) -> Vec<u8> {
    report["stdout_bytes"]
        .as_array()
        .expect("stdout_bytes must be an array")
        .iter()
        .map(|byte| byte.as_u64().expect("byte") as u8)
        .collect()
}

/// The first ordinary developer command that TraceJIT can skip: `gzip -c`.
///
/// This is the end-to-end contract in one test. A fresh cache records, the next run must report
/// `Reused` with the exact bytes a direct run produces, a content change must deoptimize and produce
/// the *new* bytes, and the entry must become reusable again afterwards. If `gzip` is absent the
/// test reports SKIP rather than pretending to pass.
#[test]
fn real_gzip_workload_is_reused_and_invalidated() {
    if !Command::new("gzip")
        .arg("--version")
        .output()
        .is_ok_and(|output| output.status.success())
    {
        eprintln!("RESULT gzip-reuse SKIP");
        return;
    }

    let temporary = tempfile::tempdir().unwrap();
    let cache = temporary.path().join("cache");
    let source = temporary.path().join("data.txt");
    let body = "record-payload\n".repeat(4096);
    fs::write(&source, &body).unwrap();
    let source_text = source.to_str().unwrap();

    let direct = |suffix: &str| {
        let mut payload = body.clone();
        payload.push_str(suffix);
        fs::write(&source, &payload).unwrap();
        Command::new("gzip")
            .args(["-9", "-c", source_text])
            .output()
            .unwrap()
            .stdout
    };

    let expected = direct("");
    let args = ["run", "--json", "--", "gzip", "-9", "-c", source_text];

    let recorded = invoke(&cache, &args, None);
    let recorded: Value = serde_json::from_slice(&recorded.stdout).unwrap();
    assert_eq!(recorded["classification"], "Guarded", "{recorded}");
    assert_eq!(recorded["eligible_for_reuse"], true);
    assert_eq!(stdout_bytes_of(&recorded), expected);

    let reused = invoke(&cache, &args, None);
    let reused: Value = serde_json::from_slice(&reused.stdout).unwrap();
    assert_eq!(reused["cache_decision"], "Reused", "{reused}");
    assert_eq!(stdout_bytes_of(&reused), expected);

    // A content change must not replay the old bytes.
    let changed = direct("appended-line\n");
    assert_ne!(changed, expected, "fixture change must alter the output");
    let invalidated = invoke(&cache, &args, None);
    let invalidated: Value = serde_json::from_slice(&invalidated.stdout).unwrap();
    assert_eq!(
        invalidated["cache_decision"], "Deoptimized",
        "{invalidated}"
    );
    assert_eq!(stdout_bytes_of(&invalidated), changed);

    let reusable = invoke(&cache, &args, None);
    let reusable: Value = serde_json::from_slice(&reusable.stdout).unwrap();
    assert_eq!(reusable["cache_decision"], "Reused", "{reusable}");
    assert_eq!(stdout_bytes_of(&reusable), changed);

    eprintln!("RESULT gzip-reuse PASS");
}

/// Ordinary output placement must not defeat reuse.
///
/// `gzip -9 -c input.txt > input.txt.gz` writes into the directory that holds the input. The program
/// opens that directory, but only to resolve the input's name: the open cannot report the
/// directory's timestamps, size or link count. Before the directory-open dependency was typed, this
/// sequence deoptimized and re-traced every time the output was written.
#[test]
fn gzip_reuse_survives_creating_entries_beside_the_input() {
    if !Command::new("gzip")
        .arg("--version")
        .output()
        .is_ok_and(|output| output.status.success())
    {
        eprintln!("RESULT gzip-directory-dependency SKIP");
        return;
    }

    let temporary = tempfile::tempdir().unwrap();
    let cache = temporary.path().join("cache");
    let work = temporary.path().join("work");
    fs::create_dir(&work).unwrap();
    let source = work.join("input.txt");
    let body = "directory-dependency-payload\n".repeat(8192);
    fs::write(&source, &body).unwrap();
    let source_text = source.to_str().unwrap();
    let args = ["run", "--json", "--", "gzip", "-9", "-c", source_text];
    let direct = || {
        Command::new("gzip")
            .args(["-9", "-c", source_text])
            .output()
            .unwrap()
            .stdout
    };
    let expected = direct();

    let first = invoke(&cache, &args, None);
    let first: Value = serde_json::from_slice(&first.stdout).unwrap();
    assert_eq!(first["classification"], "Guarded", "{first}");
    assert_eq!(stdout_bytes_of(&first), expected);

    // The command's own output lands beside its input, exactly as a shell redirect would place it.
    fs::write(work.join("input.txt.gz"), &expected).unwrap();
    let second = invoke(&cache, &args, None);
    let second: Value = serde_json::from_slice(&second.stdout).unwrap();
    assert_eq!(
        second["cache_decision"], "Reused",
        "output written beside the input must not invalidate reuse: {second}"
    );
    assert_eq!(stdout_bytes_of(&second), expected);

    // An unrelated sibling entry is equally irrelevant.
    fs::write(work.join("notes.txt"), b"unrelated\n").unwrap();
    let third = invoke(&cache, &args, None);
    let third: Value = serde_json::from_slice(&third.stdout).unwrap();
    assert_eq!(third["cache_decision"], "Reused", "{third}");

    // The input itself is not irrelevant: a content change must still deoptimize and produce the
    // new bytes.
    fs::write(&source, format!("{body}changed\n")).unwrap();
    let changed = direct();
    assert_ne!(changed, expected, "fixture change must alter the output");
    let fourth = invoke(&cache, &args, None);
    let fourth: Value = serde_json::from_slice(&fourth.stdout).unwrap();
    assert_eq!(fourth["cache_decision"], "Deoptimized", "{fourth}");
    assert_eq!(stdout_bytes_of(&fourth), changed);

    eprintln!("RESULT gzip-directory-dependency PASS");
}

#[test]
fn guarded_hit_deopt_restore_and_replay() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT guarded_hit_deopt_restore_and_replay SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let binary_text = binary.to_str().unwrap();
    let root = temporary.path().to_str().unwrap();
    let args = ["run", "--", binary_text, "plain_file_read", root];

    let first = invoke(&cache, &args, None);
    assert!(
        first.status.success(),
        "{}",
        String::from_utf8_lossy(&first.stderr)
    );
    assert!(String::from_utf8_lossy(&first.stderr).contains("classified     GUARDED"));
    let second = invoke(&cache, &args, None);
    assert!(String::from_utf8_lossy(&second.stderr).contains("cache          HIT"));

    fs::remove_file(temporary.path().join("output.txt")).unwrap();
    let restored = invoke(&cache, &args, None);
    assert!(String::from_utf8_lossy(&restored.stderr).contains("cache          HIT"));
    assert_eq!(
        fs::read(temporary.path().join("output.txt")).unwrap(),
        b"input one\n"
    );

    fs::write(temporary.path().join("input.txt"), b"input two\n").unwrap();
    let deoptimized = invoke(&cache, &args, None);
    assert!(!String::from_utf8_lossy(&deoptimized.stderr).contains("cache          HIT"));
    let explanation = invoke(&cache, &["explain", "--json"], None);
    let record: Value = serde_json::from_slice(&explanation.stdout).unwrap();
    assert_eq!(record["last_decision"]["decision"], "Deoptimized");
    assert!(record["last_decision"]["guard_failure"].is_object());

    let changed_env = invoke(&cache, &args, Some(("TRACEJIT_FIXTURE_VALUE", "changed")));
    assert!(!String::from_utf8_lossy(&changed_env.stderr).contains("cache          HIT"));

    let output_args = ["run", "--", binary_text, "stdout_only", root];
    let baseline_stdout = invoke(&cache, &output_args, None);
    let replayed_stdout = invoke(&cache, &output_args, None);
    assert_eq!(baseline_stdout.stdout, replayed_stdout.stdout);
    assert_eq!(replayed_stdout.stdout, b"stdout fixture\n");

    let stderr_args = ["run", "--json", "--", binary_text, "stderr_only", root];
    let baseline_stderr: Value =
        serde_json::from_slice(&invoke(&cache, &stderr_args, None).stdout).unwrap();
    let replayed_stderr: Value =
        serde_json::from_slice(&invoke(&cache, &stderr_args, None).stdout).unwrap();
    assert_eq!(
        baseline_stderr["stderr_bytes"],
        replayed_stderr["stderr_bytes"]
    );
    assert_eq!(replayed_stderr["kind"], "Reused");

    let nonzero_args = ["run", "--", binary_text, "nonzero_exit", root];
    let baseline_nonzero = invoke(&cache, &nonzero_args, None);
    let replayed_nonzero = invoke(&cache, &nonzero_args, None);
    assert_eq!(baseline_nonzero.status.code(), Some(7));
    assert_eq!(replayed_nonzero.status.code(), Some(7));
    assert!(String::from_utf8_lossy(&replayed_nonzero.stderr).contains("cache          HIT"));
    eprintln!("RESULT guarded_hit PASS");
    eprintln!("RESULT mutation DEOPT");
}

/// Two different input states must remain independently reusable.
///
/// `lookup_key` deliberately does not include file content; inputs are guards. The old schema
/// made that key the primary key, so running B after A replaced A. Returning to A then had to
/// retrace even though A's guarded record was still valid. The bounded candidate index keeps both
/// records and verifies each one's guards before choosing a hit.
#[test]
fn alternating_inputs_reuse_a_retained_candidate() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT alternating_inputs_reuse_a_retained_candidate SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let _serial = serial_timing_lock();
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        "plain_file_read",
        temporary.path().to_str().unwrap(),
    ];
    let input = temporary.path().join("input.txt");
    let output = temporary.path().join("output.txt");

    let first = invoke(&cache, &args, None);
    assert!(
        first.status.success(),
        "{}",
        String::from_utf8_lossy(&first.stderr)
    );
    let first: Value = serde_json::from_slice(&first.stdout).unwrap();
    assert_eq!(first["kind"], "Executed", "{first}");
    assert_eq!(fs::read(&output).unwrap(), b"input one\n");

    fs::write(&input, b"input two\n").unwrap();
    let second = invoke(&cache, &args, None);
    assert!(
        second.status.success(),
        "{}",
        String::from_utf8_lossy(&second.stderr)
    );
    let second: Value = serde_json::from_slice(&second.stdout).unwrap();
    assert_ne!(
        second["kind"], "Reused",
        "a different input must not hit: {second}"
    );
    assert_eq!(fs::read(&output).unwrap(), b"input two\n");

    fs::write(&input, b"input one\n").unwrap();
    let third = invoke(&cache, &args, None);
    assert!(
        third.status.success(),
        "{}",
        String::from_utf8_lossy(&third.stderr)
    );
    let third: Value = serde_json::from_slice(&third.stdout).unwrap();
    assert_eq!(
        third["kind"], "Reused",
        "the retained A record was lost: {third}"
    );
    assert_eq!(third["classification"], "Guarded", "{third}");
    assert_eq!(fs::read(&output).unwrap(), b"input one\n");
    eprintln!("RESULT alternate-candidate-replay PASS");
}

/// A delete that the same execution replaces is an ambiguous lifetime when the filesystem reuses
/// the freed inode number.
///
/// This is the compiler pattern (`cc` removes its object, then recreates it). The tracer records
/// the removed object's identity, retires it, and then sees the new file report the same
/// `(device, inode)` pair. Design `R-INODE-RECYCLE` and obligation O36 require that to be refused
/// as ambiguous: the trace cannot separate the new object from an alias of the one it just
/// removed, so the record is `Unknown` and the next runs execute rather than replay a lifetime
/// that cannot be re-established. The bytes each run leaves behind are still exactly the bytes a
/// native run would produce.
#[test]
fn a_delete_then_recreate_that_recycles_the_inode_number_is_refused() {
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        "replace_output",
        temporary.path().to_str().unwrap(),
    ];
    let input = temporary.path().join("input.txt");
    let output = temporary.path().join("output.txt");
    // A previous build's result: the command's unlink succeeds, exactly as `cc -o` removes an
    // object it is about to replace. Deleting a path that does not exist is an unguardable failed
    // effect and correctly classifies the run as Unknown.
    fs::write(&output, b"stale result\n").unwrap();

    let first = invoke(&cache, &args, None);
    assert!(
        first.status.success(),
        "{}",
        String::from_utf8_lossy(&first.stderr)
    );
    let first: Value = serde_json::from_slice(&first.stdout).unwrap();
    assert_eq!(first["kind"], "Executed", "{first}");
    assert_eq!(fs::read(&output).unwrap(), b"input one\n");
    // Whether the allocator hands the freed number to the new file is the filesystem's decision,
    // not the test's. The rule is an implication: *if* the execution reports the recycled identity,
    // the record must be `Unknown` and must name that reason. The deterministic unit test
    // (`a_retired_inode_is_refused_on_already_associated_and_created_paths`) pins the table rule
    // itself; this test pins that the refusal reaches the record and that the bytes stay correct
    // either way.
    let recycled = first["reasons"].as_array().is_some_and(|reasons| {
        reasons.iter().any(|reason| {
            reason
                .as_str()
                .unwrap_or_default()
                .contains("recycled after this execution removed it")
        })
    });
    if recycled {
        assert_eq!(first["classification"], "Unknown", "{first}");
        assert_eq!(first["eligible_for_reuse"], false, "{first}");
    }

    // The refusal, where it applies, is per execution and never a wrong replay: these runs must
    // leave exactly the bytes a native run leaves.
    fs::write(&input, b"input two\n").unwrap();
    for _ in 0..2 {
        let run = invoke(&cache, &args, None);
        assert!(
            run.status.success(),
            "{}",
            String::from_utf8_lossy(&run.stderr)
        );
        let run: Value = serde_json::from_slice(&run.stdout).unwrap();
        assert_ne!(run["kind"], "Deoptimized", "{run}");
        assert_eq!(fs::read(&output).unwrap(), b"input two\n");
    }
    eprintln!(
        "RESULT recycled-inode {} PASS",
        if recycled { "refused" } else { "not-recycled" }
    );
}

/// A terminal deletion still depends on the bytes it removed.
///
/// The complementary rule to the test above: when the execution leaves the path absent, the
/// content that existed before it is part of the recorded effect, so a path that now holds
/// different data must deoptimise rather than be silently deleted from a stale record.
#[test]
fn terminal_delete_still_requires_the_deleted_bytes() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT terminal_delete_still_requires_the_deleted_bytes SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let output = temporary.path().join("output.txt");
    fs::write(&output, b"keep one\n").unwrap();
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        "delete_only",
        temporary.path().to_str().unwrap(),
    ];

    let first = invoke(&cache, &args, None);
    assert!(
        first.status.success(),
        "{}",
        String::from_utf8_lossy(&first.stderr)
    );
    let first: Value = serde_json::from_slice(&first.stdout).unwrap();
    assert_eq!(first["kind"], "Executed", "{first}");
    assert!(!output.exists());

    // Re-create the path with different bytes. A HIT here would delete data the traced run never
    // observed, so the record must refuse.
    fs::write(&output, b"keep two\n").unwrap();
    let second = invoke(&cache, &args, None);
    assert!(second.status.success());
    let second: Value = serde_json::from_slice(&second.stdout).unwrap();
    assert_eq!(
        second["cache_decision"], "Deoptimized",
        "a terminal deletion must validate the bytes it removes: {second}"
    );
    assert!(!output.exists());
    eprintln!("RESULT terminal-delete PASS");
}

/// The source side of a rename is content that moves, not pre-state that disappears.
///
/// `rename(output, second)` moves the previous result to another pathname the record restores as
/// an output, and only then re-creates `output`. Treating the source snapshot as superseded
/// pre-state dropped the only guard on those bytes: a warm run whose `output.txt` held different
/// data reused the record and restored the *old* bytes into `second.txt`, which native execution
/// never produces. The destination's own pre-state may still be elided; the source's may not.
#[test]
fn rename_source_bytes_are_an_input_even_when_the_source_is_recreated() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT rename_source_bytes_are_an_input_even_when_the_source_is_recreated SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let output = temporary.path().join("output.txt");
    let second = temporary.path().join("second.txt");
    fs::write(&output, b"old result\n").unwrap();
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        "rename_aside_recreate",
        temporary.path().to_str().unwrap(),
    ];

    let first = invoke(&cache, &args, None);
    assert!(
        first.status.success(),
        "{}",
        String::from_utf8_lossy(&first.stderr)
    );
    let first: Value = serde_json::from_slice(&first.stdout).unwrap();
    assert_eq!(first["kind"], "Executed", "{first}");
    assert_eq!(first["classification"], "Guarded", "{first}");
    assert_eq!(fs::read(&second).unwrap(), b"old result\n");
    assert_eq!(fs::read(&output).unwrap(), b"fresh\n");

    // Different pre-state bytes: the bytes that would be moved into `second.txt` differ, so a
    // cached destination is a false hit.
    fs::write(&output, b"changed result that is longer\n").unwrap();
    let second_run = invoke(&cache, &args, None);
    assert!(second_run.status.success());
    let second_run: Value = serde_json::from_slice(&second_run.stdout).unwrap();
    assert_ne!(
        second_run["kind"], "Reused",
        "a relocated pre-state must not be replayed from stale bytes: {second_run}"
    );
    assert_eq!(
        fs::read(&second).unwrap(),
        b"changed result that is longer\n"
    );
    assert_eq!(fs::read(&output).unwrap(), b"fresh\n");

    // The guard is a real dependency, not a permanent refusal: put the pre-state the record
    // describes back, and the execution must replay with the same restored destination.
    fs::write(&output, b"changed result that is longer\n").unwrap();
    let third = invoke(&cache, &args, None);
    assert!(third.status.success());
    let third: Value = serde_json::from_slice(&third.stdout).unwrap();
    assert_eq!(third["kind"], "Reused", "{third}");
    assert_eq!(
        fs::read(&second).unwrap(),
        b"changed result that is longer\n"
    );
    assert_eq!(fs::read(&output).unwrap(), b"fresh\n");
    eprintln!("RESULT rename-source-flow PASS");
}

#[test]
fn metadata_symlink_and_environment_changes_miss() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT metadata_symlink_and_environment_changes_miss SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let binary_text = binary.to_str().unwrap();
    let root = temporary.path().to_str().unwrap();

    let metadata_args = ["run", "--", binary_text, "file_mtime_changed", root];
    assert!(invoke(&cache, &metadata_args, None).status.success());
    assert!(
        String::from_utf8_lossy(&invoke(&cache, &metadata_args, None).stderr)
            .contains("cache          HIT")
    );
    std::thread::sleep(std::time::Duration::from_millis(10));
    fs::write(temporary.path().join("input.txt"), b"input one\n").unwrap();
    let metadata_miss = invoke(&cache, &metadata_args, None);
    assert!(String::from_utf8_lossy(&metadata_miss.stderr).contains("cache          DEOPT"));

    fs::write(temporary.path().join("alternate.txt"), b"alternate\n").unwrap();
    let symlink_args = ["run", "--", binary_text, "symlink_target_changed", root];
    assert!(invoke(&cache, &symlink_args, None).status.success());
    fs::remove_file(temporary.path().join("input-link")).unwrap();
    std::os::unix::fs::symlink("alternate.txt", temporary.path().join("input-link")).unwrap();
    let symlink_miss = invoke(&cache, &symlink_args, None);
    assert!(String::from_utf8_lossy(&symlink_miss.stderr).contains("cache          DEOPT"));

    let environment_args = ["run", "--", binary_text, "environment_dependency", root];
    assert!(invoke(
        &cache,
        &environment_args,
        Some(("TRACEJIT_FIXTURE_VALUE", "one"))
    )
    .status
    .success());
    let environment_miss = invoke(
        &cache,
        &environment_args,
        Some(("TRACEJIT_FIXTURE_VALUE", "two")),
    );
    assert!(String::from_utf8_lossy(&environment_miss.stderr).contains("cache          MISS"));
}

#[test]
fn descriptor_stat_reuses_only_while_named_identity_is_valid() {
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        "at_empty_path_observable",
        temporary.path().to_str().unwrap(),
    ];
    let native = Command::new(&binary)
        .args([
            "at_empty_path_observable",
            temporary.path().to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(native.status.success());
    assert!(!native.stdout.is_empty());
    let first = invoke(&cache, &args, None);
    let second = invoke(&cache, &args, None);
    let cold: Value = serde_json::from_slice(&first.stdout).unwrap();
    let warm: Value = serde_json::from_slice(&second.stdout).unwrap();
    assert_eq!(cold["classification"], "Guarded", "{cold}");
    assert_eq!(warm["kind"], "Reused", "{warm}");
    for observed in [&cold, &warm] {
        assert_eq!(observed["stdout_bytes"], serde_json::json!(native.stdout));
        assert_eq!(observed["stderr_bytes"], serde_json::json!(native.stderr));
        assert_eq!(observed["exit_code"], 0);
    }
    fs::remove_file(temporary.path().join("input.txt")).unwrap();
    fs::write(temporary.path().join("input.txt"), b"replacement").unwrap();
    let changed_native = Command::new(&binary)
        .args([
            "at_empty_path_observable",
            temporary.path().to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(changed_native.status.success());
    assert_ne!(native.stdout, changed_native.stdout);
    let changed = invoke(&cache, &args, None);
    let report: Value = serde_json::from_slice(&changed.stdout).unwrap();
    assert_eq!(report["kind"], "Executed", "{report}");
    assert_eq!(
        report["stdout_bytes"],
        serde_json::json!(changed_native.stdout)
    );
    assert_eq!(
        report["stderr_bytes"],
        serde_json::json!(changed_native.stderr)
    );
    assert_eq!(report["exit_code"], 0);
    let stale = analyze_case(&binary, temporary.path(), "at_empty_path_stale");
    assert_eq!(stale["exit_code"], 0, "{stale}");
    assert_eq!(stale["classification"], "Unknown", "{stale}");
    assert!(
        stale["reasons"]
            .to_string()
            .contains("descriptor metadata identity cannot be guarded"),
        "{stale}"
    );
}

#[test]
fn nondeterministic_and_unknown_cases_never_reuse() {
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    for case in [
        "stdout_stat_legacy",
        "stdout_stat_empty",
        "getrandom",
        "unknown_ioctl",
        "network_send",
        "vdso_clock",
        "mmap_anon_shared",
        "hardlink_create",
        "rename_exchange",
        "at_empty_path_stale",
    ] {
        let args = [
            "run",
            "--",
            binary.to_str().unwrap(),
            case,
            temporary.path().to_str().unwrap(),
        ];
        let first = invoke(&cache, &args, None);
        let second = invoke(&cache, &args, None);
        assert!(
            first.status.success(),
            "{}",
            String::from_utf8_lossy(&first.stderr)
        );
        assert!(
            second.status.success(),
            "{}",
            String::from_utf8_lossy(&second.stderr)
        );
        assert!(!String::from_utf8_lossy(&first.stderr).contains("cache          HIT"));
        assert!(!String::from_utf8_lossy(&second.stderr).contains("cache          HIT"));
    }
}

#[test]
fn sandbox_declared_path_succeeds_and_other_effects_are_denied() {
    if !tracejit_sandbox::capabilities().can_prove() {
        let reason = "seccomp or Landlock ABI 3+ is unavailable";
        if std::env::var_os("TRACEJIT_REQUIRE_PROVEN").is_some() {
            panic!("RESULT sandbox FAIL: {reason}");
        }
        eprintln!("RESULT sandbox SKIP: {reason}");
        return;
    }
    eprintln!("RESULT sandbox PASS: seccomp and Landlock ABI 3+ available");
    let temporary = tempfile::tempdir().unwrap();
    let declared = temporary.path().join("declared");
    let undeclared = temporary.path().join("undeclared");
    fs::write(&declared, b"allowed").unwrap();
    fs::write(&undeclared, b"denied").unwrap();
    let mut sandbox = Command::new(std::env::current_exe().unwrap());
    sandbox
        .args(["--exact", "sandbox_child", "--nocapture"])
        .env("TRACEJIT_SANDBOX_CHILD", "1")
        .env("TRACEJIT_DECLARED", &declared)
        .env("TRACEJIT_UNDECLARED", &undeclared);
    without_inherited_descriptors(&mut sandbox);
    let status = sandbox.status().unwrap();
    assert!(status.success());
}

/// A standard input that cannot be fingerprinted must refuse reuse.
///
/// The bytes a command would read are unknown when the source is not a regular file, so the
/// identity carries no content for it and the record is refused. It is never matched on the
/// descriptor's device, inode or timestamps.
#[test]
fn a_standard_input_that_cannot_be_fingerprinted_is_never_reused() {
    if !output_filesystem_is_verifiable() {
        eprintln!(
            "RESULT stdin-unfingerprintable SKIP: this host cannot verify an output filesystem identity"
        );
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--",
        binary.to_str().unwrap(),
        "plain_file_read",
        temporary.path().to_str().unwrap(),
    ];
    // The pipe carries bytes, so the command's input content is unknown to the identity.
    let run = || {
        let mut child = tracejit_command()
            .args(with_admission(&args))
            .env("TRACEJIT_CACHE_DIR", &cache)
            .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        child
            .stdin
            .as_mut()
            .unwrap()
            .write_all(b"pending input\n")
            .unwrap();
        drop(child.stdin.take());
        child.wait_with_output().unwrap()
    };
    let first = run();
    assert!(first.status.success(), "{}", stderr_of(&first));
    let second = run();
    assert!(second.status.success(), "{}", stderr_of(&second));
    let report = format!(
        "{}{}",
        stderr_of(&second),
        String::from_utf8_lossy(&second.stdout)
    );
    assert!(!report.contains("Reused"), "{report}");
    assert!(
        report.contains("standard input cannot be fingerprinted"),
        "the refusal must name standard input: {report}"
    );
    assert_eq!(second.stdout, first.stdout);
}

/// A pipe with no bytes available at probe time is not the empty stream.
///
/// A writer may deliver bytes after the identity is computed. Classifying the zero pending bytes
/// as `Empty` would record a stream the command never read and then serve that record to a run
/// that reads different bytes: a false hit. The run must refuse instead.
#[test]
fn a_late_writer_on_standard_input_is_never_adopted() {
    if !output_filesystem_is_verifiable() {
        eprintln!(
            "RESULT stdin-late-writer SKIP: this host cannot verify an output filesystem identity"
        );
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--",
        binary.to_str().unwrap(),
        "stdin_report",
        temporary.path().to_str().unwrap(),
    ];
    // The write end stays in this process, so the bytes are delivered after the identity probe ran
    // with zero bytes queued. The refusal closes the read end, which makes this write fail with
    // `EPIPE`; that is the expected shape of ``nothing consumed the input``.
    let run = || {
        let mut child = tracejit_command()
            .args(with_admission(&args))
            .env("TRACEJIT_CACHE_DIR", &cache)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        std::thread::sleep(Duration::from_millis(250));
        let mut stdin = child.stdin.take().unwrap();
        let _ = stdin.write_all(b"late bytes\n");
        drop(stdin);
        child.wait_with_output().unwrap()
    };
    let first = run();
    assert!(first.status.success(), "{}", stderr_of(&first));
    let second = run();
    assert!(second.status.success(), "{}", stderr_of(&second));
    for (run, output) in [("first", &first), ("second", &second)] {
        let report = format!(
            "{}{}",
            stderr_of(output),
            String::from_utf8_lossy(&output.stdout)
        );
        assert!(!report.contains("Reused"), "{run}: {report}");
        assert!(
            report.contains("standard input cannot be fingerprinted"),
            "the refusal must name standard input: {run}: {report}"
        );
        // The command still runs and reads the bytes that arrived after the probe; only reuse is
        // refused. A record made from an `Empty` classification would have answered `EOF` here.
        assert_eq!(output.stdout, b"DATA\n", "{run}: {report}");
    }
}

/// A record made with standard input on `/dev/null` must not be adopted by a pipe.
///
/// Both sources yield zero bytes right now, but only `/dev/null` has that as its established
/// content. A pipe may deliver bytes later, so it carries no content identity and the record is
/// refused rather than matched on a byte count.
#[test]
fn a_dev_null_record_is_never_adopted_by_a_pipe_with_no_bytes_yet() {
    if !output_filesystem_is_verifiable() {
        eprintln!(
            "RESULT stdin-dev-null-vs-pipe SKIP: this host cannot verify an output filesystem identity"
        );
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--",
        binary.to_str().unwrap(),
        "stdin_report",
        temporary.path().to_str().unwrap(),
    ];
    let seeded = tracejit_command()
        .args(with_admission(&args))
        .env("TRACEJIT_CACHE_DIR", &cache)
        .stdin(Stdio::from(fs::File::open("/dev/null").unwrap()))
        .output()
        .unwrap();
    assert!(seeded.status.success(), "{}", stderr_of(&seeded));
    assert_eq!(seeded.stdout, b"EOF\n");
    // Zero bytes on a pipe: the writer is closed at once, so the command still reads end-of-file,
    // but the source is not `/dev/null` and its content is not established.
    let mut piped = tracejit_command()
        .args(with_admission(&args))
        .env("TRACEJIT_CACHE_DIR", &cache)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    drop(piped.stdin.take());
    let piped = piped.wait_with_output().unwrap();
    assert!(piped.status.success(), "{}", stderr_of(&piped));
    assert_eq!(piped.stdout, b"EOF\n");
    let report = format!(
        "{}{}",
        stderr_of(&piped),
        String::from_utf8_lossy(&piped.stdout)
    );
    assert!(!report.contains("Reused"), "{report}");
    assert!(
        report.contains("standard input cannot be fingerprinted"),
        "the refusal must name standard input: {report}"
    );
}

/// The enforcement path must produce and then reuse a `PROVEN` record end to end.
///
/// A capability report only says the kernel supports the mechanisms. This test requires the
/// executable itself to receive the policy: the first (discovery) run is `Guarded`, the second
/// run installs the policy and is classified `PROVEN`, and a third run reuses that same record.
/// The input is then changed, which must reject the cached result and produce the new bytes.
#[test]
fn enforced_execution_is_proven_reused_and_invalidated() {
    // A miss with no candidate is otherwise invisible; the key line names the identity that was
    // looked up. The variable is filtered out of the identity itself.
    std::env::set_var("TRACEJIT_DEBUG_LOOKUP", "1");
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT enforced_execution_is_proven_reused_and_invalidated SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    if !tracejit_sandbox::capabilities().can_prove() {
        let reason = "seccomp or Landlock ABI 3+ is unavailable";
        if std::env::var_os("TRACEJIT_REQUIRE_PROVEN").is_some() {
            panic!("RESULT proven-reuse FAIL: {reason}");
        }
        eprintln!("RESULT proven-reuse SKIP: {reason}");
        return;
    }

    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--enforce",
        "--json",
        "--",
        binary.to_str().unwrap(),
        "plain_file_read",
        temporary.path().to_str().unwrap(),
    ];
    let input = temporary.path().join("input.txt");
    let output = temporary.path().join("output.txt");

    let discovery = invoke(&cache, &args, None);
    assert!(discovery.status.success(), "{}", stderr_of(&discovery));
    let discovery: Value = serde_json::from_slice(&discovery.stdout).unwrap();
    assert_eq!(discovery["kind"], "Executed", "{discovery}");
    assert_eq!(discovery["classification"], "Guarded", "{discovery}");
    assert_eq!(fs::read(&output).unwrap(), b"input one\n");

    let enforced = invoke(&cache, &args, None);
    let enforced_identity = stderr_of(&enforced)
        .lines()
        .find(|line| line.starts_with("lookup identity"))
        .map(str::to_owned);
    assert!(enforced.status.success(), "{}", stderr_of(&enforced));
    let enforced: Value = serde_json::from_slice(&enforced.stdout).unwrap();
    assert_eq!(enforced["kind"], "Executed", "{enforced}");
    assert_eq!(
        enforced["classification"], "Proven",
        "the execution did not receive an enforced policy: {enforced}"
    );
    assert_eq!(fs::read(&output).unwrap(), b"input one\n");

    // The destination stays in place: deleting it would change the recorded destination
    // pre-state, which the permission guard refuses by design (see RESTORE-02).
    let reused = invoke(&cache, &args, None);
    assert!(reused.status.success(), "{}", stderr_of(&reused));
    let reused: Value = serde_json::from_slice(&reused.stdout).unwrap();
    // `--json` reports the chosen path but not why each candidate was refused; the plain report
    // prints one `reuse disabled: <reason>` line per refusal. Re-run once in plain mode on a
    // non-hit so a failure on another host is diagnosable from the run page.
    if reused["kind"] != "Reused" {
        let plain = invoke(
            &cache,
            &[
                "run",
                "--enforce",
                "--verbose",
                "--",
                binary.to_str().unwrap(),
                "plain_file_read",
                temporary.path().to_str().unwrap(),
            ],
            None,
        );
        let third_identity = stderr_of(&plain)
            .lines()
            .find(|line| line.starts_with("lookup identity"))
            .map(str::to_owned);
        // The stored records are what the cache holds, so a miss can be told apart from a record
        // that was never written.
        let mut records = std::fs::read_dir(cache.join("executions"))
            .map(|entries| {
                entries
                    .filter_map(|entry| entry.ok())
                    .filter_map(|entry| std::fs::read(entry.path()).ok())
                    .filter_map(|bytes| serde_json::from_slice::<Value>(&bytes).ok())
                    .map(|record| {
                        format!(
                            "{} {}",
                            record["id"].as_str().unwrap_or("?"),
                            record["classification"].as_str().unwrap_or("?")
                        )
                    })
                    .collect::<Vec<_>>()
            })
            .unwrap_or_default();
        records.sort();
        let plain_stderr = stderr_of(&plain);
        let decision = plain_stderr
            .lines()
            .find(|line| line.starts_with("decision "))
            .map(str::to_owned)
            .unwrap_or_else(|| "decision       unavailable".to_owned());
        let report = plain_stderr
            .lines()
            .filter(|line| {
                !["lookup ", "candidate", "decision "]
                    .iter()
                    .any(|prefix| line.starts_with(prefix))
            })
            .collect::<Vec<_>>()
            .join("\n");
        panic!(
            "the record was not reused\n\
             identity diff: {}\n\
             records: {}\n\nplain report:\n{}\n\n{}",
            identity_diff(
                enforced_identity.as_deref().unwrap_or(""),
                third_identity.as_deref().unwrap_or("")
            ),
            records.join(", "),
            report,
            decision
        );
    }
    assert_eq!(reused["classification"], "Proven", "{reused}");
    assert_eq!(reused["cache_decision"], "Reused", "{reused}");
    assert_eq!(fs::read(&output).unwrap(), b"input one\n");

    // Destination-deletion negative control. The recorded destination pre-state was an existing
    // regular file (the positive control above left it in place), so deleting it makes a fresh
    // execution create a new entry instead of truncating the recorded one. The record must not be
    // served from that state, even though the bytes happen to be identical.
    fs::remove_file(&output).unwrap();
    let deleted = invoke(&cache, &args, None);
    assert!(deleted.status.success(), "{}", stderr_of(&deleted));
    assert!(
        !hit(&deleted),
        "a deleted destination served the record: {}",
        stderr_of(&deleted)
    );
    assert_eq!(fs::read(&output).unwrap(), b"input one\n");

    // The plain-mode report is what a user reads. A reuse used to print no class at all, so an
    // enforced record could be reused without the report saying the policy was installed. The
    // class printed here is the record's; it is not a claim of observational equivalence.
    let plain = invoke(
        &cache,
        &[
            "run",
            "--enforce",
            "--",
            binary.to_str().unwrap(),
            "plain_file_read",
            temporary.path().to_str().unwrap(),
        ],
        None,
    );
    assert!(plain.status.success());
    let report = String::from_utf8_lossy(&plain.stderr);
    assert!(
        report.contains("cache          HIT"),
        "the plain-mode run did not reuse: {report}"
    );
    assert!(
        report.contains("classified     PROVEN"),
        "a PROVEN record was reused without saying so: {report}"
    );

    fs::write(&input, b"input two\n").unwrap();
    let changed = invoke(&cache, &args, None);
    assert!(changed.status.success());
    let changed: Value = serde_json::from_slice(&changed.stdout).unwrap();
    assert_ne!(changed["kind"], "Reused", "{changed}");
    assert_eq!(fs::read(&output).unwrap(), b"input two\n");
    eprintln!("RESULT proven-reuse PASS");
}

/// A command that must *replace* an existing output cannot be promoted, and says so honestly.
///
/// `policy_from_record` refuses to assemble a policy while a recorded output is absent, and a
/// command that recreates an existing output with `O_EXCL` (gzip, bzip2 and most archivers)
/// produces a refused `EEXIST` write the classifier does not model. The two requirements are
/// contradictory for this workload class, so `--enforce` re-executes and stays unclassified
/// rather than installing a policy it cannot honour. This test pins that fail-closed outcome so a
/// later change cannot silently label an unenforced producer `PROVEN`.
#[test]
fn a_producer_that_replaces_an_existing_output_is_not_promoted() {
    if !tracejit_sandbox::capabilities().can_prove() {
        eprintln!("RESULT producer-enforcement SKIP: seccomp or Landlock ABI 3+ is unavailable");
        return;
    }
    if Command::new("gzip").arg("--version").output().is_err() {
        eprintln!("RESULT producer-enforcement SKIP: gzip is not installed");
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    let root = temporary.path().to_str().unwrap().to_string();
    let corpus = temporary.path().join("corpus.txt");
    fs::write(&corpus, vec![b'a'; 200_000]).unwrap();
    let corpus_text = corpus.to_str().unwrap();
    let cache = temporary.path().join("cache");
    // Absolute input path: `invoke` does not change the child's working directory, so a relative
    // name would be resolved against the test runner's cwd instead of the temporary workspace.
    let guarded = [
        "run",
        "--enforce",
        "--json",
        "--contract",
        "allocator-entropy-v1",
        "--",
        "gzip",
        "-9",
        "-n",
        "-k",
        "-f",
        corpus_text,
    ];
    let discovery = invoke(&cache, &guarded, None);
    assert!(
        discovery.status.success(),
        "{}",
        String::from_utf8_lossy(&discovery.stderr)
    );
    let discovery: Value = serde_json::from_slice(&discovery.stdout).unwrap();
    assert_ne!(discovery["classification"], "Proven", "{discovery}");

    // Regenerate over the existing artifact: the enforced re-execution is refused, not promoted.
    let enforced = invoke(&cache, &guarded, None);
    assert!(
        enforced.status.success(),
        "the enforced command must still run"
    );
    let enforced: Value = serde_json::from_slice(&enforced.stdout).unwrap();
    assert_eq!(enforced["kind"], "Executed", "{enforced}");
    assert_ne!(
        enforced["classification"], "Proven",
        "a producer whose policy could not be installed was labelled PROVEN: {enforced}"
    );
    assert_eq!(
        fs::read_dir(temporary.path()).unwrap().count(),
        3,
        "{}",
        root
    );
    eprintln!("RESULT producer-enforcement PASS");
}

#[test]
fn sandbox_child() {
    if std::env::var_os("TRACEJIT_SANDBOX_CHILD").is_none() {
        return;
    }
    let declared = PathBuf::from(std::env::var_os("TRACEJIT_DECLARED").unwrap());
    let undeclared = PathBuf::from(std::env::var_os("TRACEJIT_UNDECLARED").unwrap());
    tracejit_sandbox::apply(&tracejit_sandbox::SandboxPolicy {
        readable_paths: vec![declared.clone()],
        writable_paths: Vec::new(),
        allow_network: false,
    })
    .unwrap();
    assert!(fs::read(&declared).is_ok(), "declared path should succeed");
    assert!(
        fs::read(&undeclared).is_err(),
        "undeclared path should be denied"
    );
    assert!(std::net::TcpStream::connect("127.0.0.1:9").is_err());
}

/// The allocator-entropy contract unlocks an ordinary glibc tool that native mode refuses.
///
/// `sed` calls `getrandom(8, GRND_NONBLOCK)` from `ptmalloc_init` before it touches its input, so
/// native mode classifies it `NONDETERMINISTIC`. Under the contract the tracer answers only that
/// runtime-internal probe, records the call site and library hash, and the execution becomes
/// guardable and reusable. The report must say the result is reproducible *within the contract*,
/// and a native invocation must never reuse the controlled entry.
/// A real tool may query the anonymous capture pipe's inode/timestamps through
/// glibc stdio. Those values have no stable path guard. A refusal is correct,
/// not evidence that allocator control or inherited-stream replay worked.
fn refuses_capture_pipe_metadata(report: &Value) -> bool {
    report["classification"] == "Unknown"
        && report["reasons"].as_array().is_some_and(|reasons| {
            reasons.iter().any(|reason| {
                reason.as_str().is_some_and(|text| {
                    text.contains("descriptor metadata on fd 1 has no private named object")
                })
            })
        })
}

#[test]
fn allocator_entropy_contract_reuses_a_glibc_tool() {
    if !Command::new("sed")
        .arg("--version")
        .output()
        .is_ok_and(|output| output.status.success())
    {
        eprintln!("RESULT controlled-sed SKIP");
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    let cache = temporary.path().join("cache");
    let input = temporary.path().join("input.txt");
    fs::write(&input, "alpha\nbeta\n").unwrap();
    let input_text = input.to_str().unwrap();
    let expected = Command::new("sed")
        .args(["s/alpha/ALPHA/", input_text])
        .output()
        .unwrap()
        .stdout;
    let args = [
        "run",
        "--json",
        "--contract",
        "allocator-entropy-v1",
        "--",
        "sed",
        "s/alpha/ALPHA/",
        input_text,
    ];

    let first = invoke(&cache, &args, None);
    let first: Value = serde_json::from_slice(&first.stdout).unwrap();
    assert_eq!(first["contract"], "tracejit.allocator-entropy.v1");
    let second = invoke(&cache, &args, None);
    let second: Value = serde_json::from_slice(&second.stdout).unwrap();
    if refuses_capture_pipe_metadata(&first) {
        assert!(refuses_capture_pipe_metadata(&second), "{second}");
        assert_ne!(second["cache_decision"], "Reused", "{second}");
        assert_eq!(stdout_bytes_of(&first), expected);
        assert_eq!(stdout_bytes_of(&second), expected);
        fs::write(&input, "alpha\ngamma\n").unwrap();
        let changed = Command::new("sed")
            .args(["s/alpha/ALPHA/", input_text])
            .output()
            .unwrap();
        let report: Value = serde_json::from_slice(&invoke(&cache, &args, None).stdout).unwrap();
        assert_ne!(report["cache_decision"], "Reused", "{report}");
        assert_eq!(stdout_bytes_of(&report), changed.stdout);
        eprintln!("RESULT controlled-sed REFUSED anonymous capture metadata");
        return;
    }
    if let Some(build_id) = runtime_libc_build_id()
        .filter(|build_id| tracejit_effects::allocator_entropy_profile(build_id).is_none())
    {
        // An unaudited runtime is refused; that refusal, and the identical bytes, are what the
        // contract promises. The audited-runtime reuse path is exercised whenever the runner
        // image carries the audited glibc build.
        assert_eq!(first["classification"], "Nondeterministic", "{first}");
        assert_ne!(second["cache_decision"], "Reused", "{second}");
        assert_eq!(stdout_bytes_of(&first), expected);
        assert_eq!(stdout_bytes_of(&second), expected);
        eprintln!("RESULT controlled-sed SKIP unaudited runtime {build_id}");
        return;
    }
    assert_eq!(first["classification"], "Guarded", "{first}");
    assert!(
        first["reasons"]
            .as_array()
            .unwrap()
            .iter()
            .any(|reason| reason
                .as_str()
                .unwrap()
                .contains("not equivalent to native")),
        "the contract must be visible in the report: {first}"
    );
    assert_eq!(stdout_bytes_of(&first), expected);
    assert_eq!(second["cache_decision"], "Reused", "{second}");
    assert_eq!(stdout_bytes_of(&second), expected);

    // A changed input still invalidates.
    fs::write(&input, "alpha\ngamma\n").unwrap();
    let changed_expected = Command::new("sed")
        .args(["s/alpha/ALPHA/", input_text])
        .output()
        .unwrap()
        .stdout;
    let third = invoke(&cache, &args, None);
    let third: Value = serde_json::from_slice(&third.stdout).unwrap();
    assert_eq!(third["cache_decision"], "Deoptimized", "{third}");
    assert_eq!(stdout_bytes_of(&third), changed_expected);

    // Native mode has a different identity and must not reuse the controlled entry.
    let native = invoke(
        &cache,
        &["run", "--json", "--", "sed", "s/alpha/ALPHA/", input_text],
        None,
    );
    let native: Value = serde_json::from_slice(&native.stdout).unwrap();
    assert_ne!(native["cache_decision"], "Reused", "{native}");
    assert_eq!(native["classification"], "Nondeterministic", "{native}");
    eprintln!("RESULT controlled-sed PASS");
}

/// The contract must not absorb randomness an application asked for itself.
///
/// The fixture requests one byte with flags `0` from its own stack. Even with the contract active
/// that call has no runtime-internal destination, so it must stay nondeterministic.
#[test]
fn a_contract_does_not_absorb_application_randomness() {
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--json",
        "--contract",
        "allocator-entropy-v1",
        "--",
        binary.to_str().unwrap(),
        "getrandom",
        temporary.path().to_str().unwrap(),
    ];
    let report: Value = serde_json::from_slice(&invoke(&cache, &args, None).stdout).unwrap();
    assert_eq!(
        report["classification"], "Nondeterministic",
        "application randomness must not be absorbed by the contract: {report}"
    );
    eprintln!("RESULT controlled-application-randomness PASS");
}

/// Field-by-field difference between two `lookup identity` lines, so a host that cannot reproduce
/// a key names the field that moved instead of printing two long JSON objects.
fn identity_diff(first: &str, second: &str) -> String {
    fn walk(path: &str, first: &Value, second: &Value, out: &mut Vec<String>) {
        match (first, second) {
            (Value::Object(left), Value::Object(right)) => {
                for (key, value) in left {
                    match right.get(key) {
                        Some(other) => walk(&format!("{path}.{key}"), value, other, out),
                        None => out.push(format!("{path}.{key}: absent in second")),
                    }
                }
                for key in right.keys() {
                    if !left.contains_key(key) {
                        out.push(format!("{path}.{key}: absent in first"));
                    }
                }
            }
            _ if first != second => out.push(format!("{path}: {first} -> {second}")),
            _ => {}
        }
    }
    let parse = |line: &str| {
        serde_json::from_str::<Value>(line.trim_start_matches("lookup identity ")).ok()
    };
    match (parse(first), parse(second)) {
        (Some(left), Some(right)) => {
            let mut out = Vec::new();
            walk("", &left, &right, &mut out);
            if out.is_empty() {
                "none".to_owned()
            } else {
                out.join("; ")
            }
        }
        _ => "unavailable".to_owned(),
    }
}

fn stderr_of(output: &Output) -> String {
    String::from_utf8_lossy(&output.stderr).into_owned()
}

fn hit(output: &Output) -> bool {
    stderr_of(output).contains("cache          HIT")
}

fn deoptimized(output: &Output) -> bool {
    stderr_of(output).contains("cache          DEOPT")
}

fn missed(output: &Output) -> bool {
    stderr_of(output).contains("cache          MISS")
}

/// Copies the modification timestamp of `reference` onto `target` so a content change
/// can be tested with the original mtime restored.
fn restore_mtime(reference: &Path, target: &Path) {
    let status = Command::new("touch")
        .arg("-r")
        .arg(reference)
        .arg(target)
        .status()
        .expect("touch must be available");
    assert!(status.success(), "touch -r failed");
}

/// One compiled fixture workspace plus its own private cache.
struct Fixture {
    directory: tempfile::TempDir,
    binary: PathBuf,
    cache: PathBuf,
}

impl Fixture {
    fn new() -> Self {
        let directory = tempfile::tempdir().unwrap();
        workspace(directory.path());
        let binary = compile_fixture(directory.path());
        let cache = directory.path().join("cache");
        Self {
            directory,
            binary,
            cache,
        }
    }

    fn root(&self) -> &str {
        self.directory.path().to_str().unwrap()
    }

    fn binary_arg(&self) -> &str {
        self.binary.to_str().unwrap()
    }

    fn input(&self, name: &str) -> PathBuf {
        self.directory.path().join(name)
    }

    fn run(&self, case: &str) -> Output {
        invoke(
            &self.cache,
            &["run", "--", self.binary_arg(), case, self.root()],
            None,
        )
    }

    fn run_with_guard_mode(&self, mode: &str, case: &str) -> Output {
        invoke(
            &self.cache,
            &[
                "run",
                "--guard-mode",
                mode,
                "--",
                self.binary_arg(),
                case,
                self.root(),
            ],
            None,
        )
    }

    /// Runs once to record, then asserts the second run reused the first result.
    fn acquire(&self, case: &str) -> Output {
        let first = self.run(case);
        assert!(first.status.success(), "{}", stderr_of(&first));
        let second = self.run(case);
        assert!(
            hit(&second),
            "the primed run did not reuse:\n{}",
            stderr_of(&second)
        );
        second
    }
}

fn spawn_same_command(fixture: &Fixture, case: &'static str) -> Vec<Output> {
    let mut handles = Vec::new();
    for _ in 0..8 {
        let binary = fixture.binary.clone();
        let cache = fixture.cache.clone();
        let root = fixture.directory.path().to_path_buf();
        handles.push(std::thread::spawn(move || {
            let binary = binary.to_str().unwrap();
            let root = root.to_str().unwrap();
            invoke(&cache, &["run", "--", binary, case, root], None)
        }));
    }
    handles
        .into_iter()
        .map(|handle| handle.join().expect("worker thread panicked"))
        .collect()
}

#[test]
fn same_size_content_change_with_original_mtime_deoptimizes() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT same_size_content_change_with_original_mtime_deoptimizes SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    fixture.acquire("plain_file_read");
    let input = fixture.input("input.txt");
    let reference = fixture.input("reference.txt");
    fs::copy(&input, &reference).unwrap();
    let original_size = fs::metadata(&input).unwrap().len();
    fs::write(&input, b"input twO\n").unwrap();
    assert_eq!(fs::metadata(&input).unwrap().len(), original_size);
    restore_mtime(&reference, &input);
    let changed = fixture.run("plain_file_read");
    assert!(deoptimized(&changed), "{}", stderr_of(&changed));
}

#[test]
fn fast_guard_mode_still_deoptimizes_on_a_content_change() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT fast_guard_mode_still_deoptimizes_on_a_content_change SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    let first = fixture.run_with_guard_mode("fast", "plain_file_read");
    assert!(first.status.success(), "{}", stderr_of(&first));
    let second = fixture.run_with_guard_mode("fast", "plain_file_read");
    assert!(hit(&second), "{}", stderr_of(&second));
    let input = fixture.input("input.txt");
    let reference = fixture.input("reference.txt");
    fs::copy(&input, &reference).unwrap();
    fs::write(&input, b"input twO\n").unwrap();
    restore_mtime(&reference, &input);
    let changed = fixture.run_with_guard_mode("fast", "plain_file_read");
    assert!(deoptimized(&changed), "{}", stderr_of(&changed));
}

#[test]
fn permission_change_deoptimizes() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT permission_change_deoptimizes SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    fixture.acquire("plain_file_read");
    let input = fixture.input("input.txt");
    let mut permissions = fs::metadata(&input).unwrap().permissions();
    std::os::unix::fs::PermissionsExt::set_mode(&mut permissions, 0o600);
    fs::set_permissions(&input, permissions).unwrap();
    let changed = fixture.run("plain_file_read");
    assert!(deoptimized(&changed), "{}", stderr_of(&changed));
}

/// A pathname's meaning is not its canonical target.
///
/// `be94f38` canonicalised every path containing `..` before recording it. That discards the
/// evidence that made the pathname meaningful: `<link>/../input.txt` was recorded as
/// `<a>/input.txt`, so repointing `<link>` at `b/sub` left the guard looking at the old,
/// unchanged target. A native run then reads `b/input.txt` while the cache replays `a/input.txt`.
/// The record has to keep the pathname the process used and let the guard re-resolve it, because
/// the kernel resolves `..` *after* following the symlink.
#[test]
fn a_repointed_symlink_before_dotdot_is_never_a_cache_hit() {
    let temporary = tempfile::tempdir().unwrap();
    let binary = compile_fixture(temporary.path());
    let a = temporary.path().join("a");
    let b = temporary.path().join("b");
    fs::create_dir_all(a.join("sub")).unwrap();
    fs::create_dir_all(b.join("sub")).unwrap();
    fs::write(a.join("input.txt"), b"alpha\n").unwrap();
    fs::write(b.join("input.txt"), b"beta\n").unwrap();
    let link = temporary.path().join("link");
    std::os::unix::fs::symlink(a.join("sub"), &link).unwrap();
    // `link/..` is `a` now and `b` after the repoint.
    let root = format!("{}/..", link.display());
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        "read_to_stdout",
        &root,
    ];

    let first = invoke(&cache, &args, None);
    let first: Value = serde_json::from_slice(&first.stdout).unwrap();
    assert_eq!(first["classification"], "Guarded", "{first}");
    assert_eq!(stdout_bytes_of(&first), b"alpha\n");

    fs::remove_file(&link).unwrap();
    std::os::unix::fs::symlink(b.join("sub"), &link).unwrap();

    let second = invoke(&cache, &args, None);
    let second: Value = serde_json::from_slice(&second.stdout).unwrap();
    assert_ne!(
        second["cache_decision"], "Reused",
        "a symlink repointed before `..` changed which file a native run reads; replaying the \
         cached result is a false hit: {second}"
    );
    assert_eq!(
        stdout_bytes_of(&second),
        b"beta\n",
        "the second run must observe the file the pathname now resolves to: {second}"
    );
}

/// The same guarantee through a chain of symlinks.
#[test]
fn a_repointed_symlink_chain_before_dotdot_is_never_a_cache_hit() {
    let temporary = tempfile::tempdir().unwrap();
    let binary = compile_fixture(temporary.path());
    let a = temporary.path().join("a");
    let b = temporary.path().join("b");
    fs::create_dir_all(a.join("sub")).unwrap();
    fs::create_dir_all(b.join("sub")).unwrap();
    fs::write(a.join("input.txt"), b"alpha\n").unwrap();
    fs::write(b.join("input.txt"), b"beta\n").unwrap();
    let first_link = temporary.path().join("first");
    let second_link = temporary.path().join("second");
    std::os::unix::fs::symlink(&second_link, &first_link).unwrap();
    std::os::unix::fs::symlink(a.join("sub"), &second_link).unwrap();
    let root = format!("{}/..", first_link.display());
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        "read_to_stdout",
        &root,
    ];
    let first = invoke(&cache, &args, None);
    let first: Value = serde_json::from_slice(&first.stdout).unwrap();
    assert_eq!(first["classification"], "Guarded", "{first}");

    fs::remove_file(&second_link).unwrap();
    std::os::unix::fs::symlink(b.join("sub"), &second_link).unwrap();

    let second = invoke(&cache, &args, None);
    let second: Value = serde_json::from_slice(&second.stdout).unwrap();
    assert_ne!(second["cache_decision"], "Reused", "{second}");
    assert_eq!(stdout_bytes_of(&second), b"beta\n");
}

#[test]
fn removing_a_dependency_deoptimizes() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT removing_a_dependency_deoptimizes SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    fixture.acquire("plain_file_read");
    fs::remove_file(fixture.input("input.txt")).unwrap();
    let changed = fixture.run("plain_file_read");
    assert!(deoptimized(&changed), "{}", stderr_of(&changed));
}

#[test]
fn an_absence_guard_reports_a_file_that_appeared() {
    let fixture = Fixture::new();
    fs::remove_file(fixture.input("input.txt")).unwrap();
    let args = [
        "run",
        "--",
        fixture.binary_arg(),
        "plain_file_read",
        fixture.root(),
    ];
    let first = invoke(&fixture.cache, &args, None);
    // The fixture exits 91 because its input is missing; the trace records the absence.
    assert_eq!(first.status.code(), Some(91), "{}", stderr_of(&first));
    assert!(
        String::from_utf8_lossy(&first.stderr).contains("classified     GUARDED"),
        "{}",
        stderr_of(&first)
    );
    let second = invoke(&fixture.cache, &args, None);
    assert!(hit(&second), "{}", stderr_of(&second));
    fs::write(fixture.input("input.txt"), b"input one\n").unwrap();
    let third = invoke(&fixture.cache, &args, None);
    assert!(deoptimized(&third), "{}", stderr_of(&third));
}

#[test]
fn child_process_dependency_change_deoptimizes() {
    let fixture = Fixture::new();
    fixture.acquire("child_file_dependency");
    fs::write(fixture.input("input.txt"), b"mutated\n").unwrap();
    let changed = fixture.run("child_file_dependency");
    assert!(deoptimized(&changed), "{}", stderr_of(&changed));
}

#[test]
fn executed_interpreter_change_deoptimizes() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT executed_interpreter_change_deoptimizes SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    fixture.acquire("script_dependency");
    let interpreter = fixture.input("fixture-interpreter");
    let mut bytes = fs::read(&interpreter).unwrap();
    bytes.extend_from_slice(&[0_u8; 64]);
    fs::write(&interpreter, bytes).unwrap();
    let changed = fixture.run("script_dependency");
    assert!(deoptimized(&changed), "{}", stderr_of(&changed));
}

#[test]
fn traced_execution_preserves_the_caller_supplied_argv0() {
    // argv[0] is observable. CPython picks its installation prefix, and therefore its module
    // search path, from argv[0], so a traced run that rewrites it to the canonicalized target can
    // import different packages than the same command run directly. Compare a symlinked shell's
    // own view of $0 (which is argv[0]) between direct and traced execution.
    let scratch = tempfile::tempdir().unwrap();
    let link = scratch.path().join("sh-link");
    std::os::unix::fs::symlink("/bin/sh", &link).unwrap();
    let script = "printf '%s' \"$0\"";

    let direct = Command::new(&link).args(["-c", script]).output().unwrap();
    assert!(
        direct.status.success(),
        "direct execution of the link failed"
    );
    assert_eq!(direct.stdout, link.to_str().unwrap().as_bytes());

    let cache = scratch.path().join("cache");
    let traced = invoke(
        &cache,
        &["run", "--json", "--", link.to_str().unwrap(), "-c", script],
        None,
    );
    assert!(traced.status.success(), "{}", stderr_of(&traced));
    let report: Value = serde_json::from_slice(&traced.stdout).unwrap();
    let child_stdout: Vec<u8> = report["stdout_bytes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|byte| byte.as_u64().unwrap() as u8)
        .collect();
    assert_eq!(
        report["exit_code"].as_i64(),
        Some(0),
        "traced child failed: {}",
        String::from_utf8_lossy(&child_stdout)
    );
    assert_eq!(
        child_stdout,
        direct.stdout,
        "traced execution changed argv[0]: direct {:?} versus traced {:?}",
        String::from_utf8_lossy(&direct.stdout),
        String::from_utf8_lossy(&child_stdout)
    );
}

#[test]
fn working_directory_change_is_a_miss() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT working_directory_change_is_a_miss SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    fixture.acquire("plain_file_read");
    let other = tempfile::tempdir().unwrap();
    let output = tracejit_command()
        .args([
            "run",
            "--",
            fixture.binary_arg(),
            "plain_file_read",
            fixture.root(),
        ])
        .env("TRACEJIT_CACHE_DIR", &fixture.cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        .current_dir(other.path())
        .output()
        .unwrap();
    assert!(missed(&output) && !hit(&output), "{}", stderr_of(&output));
}

#[test]
fn concurrent_identical_runs_neither_fail_nor_reuse_unsafely() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT concurrent_identical_runs_neither_fail_nor_reuse_unsafely SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    for output in spawn_same_command(&fixture, "plain_file_read") {
        assert!(
            output.status.success(),
            "a concurrent run failed:\n{}",
            stderr_of(&output)
        );
    }
    let final_run = fixture.run("plain_file_read");
    assert!(hit(&final_run), "{}", stderr_of(&final_run));
}

#[test]
fn concurrent_cache_reads_all_reuse_the_same_result() {
    let fixture = Fixture::new();
    fixture.acquire("stdout_only");
    for output in spawn_same_command(&fixture, "stdout_only") {
        assert!(output.status.success(), "{}", stderr_of(&output));
        assert!(hit(&output), "{}", stderr_of(&output));
        assert_eq!(output.stdout, b"stdout fixture\n");
    }
}

#[test]
fn a_symlinked_cache_root_is_refused() {
    let fixture = Fixture::new();
    let real = fixture.input("real-cache");
    fs::create_dir(&real).unwrap();
    let link = fixture.input("linked-cache");
    std::os::unix::fs::symlink(&real, &link).unwrap();
    let output = invoke(
        &link,
        &[
            "run",
            "--",
            fixture.binary_arg(),
            "plain_file_read",
            fixture.root(),
        ],
        None,
    );
    assert!(!output.status.success());
    assert!(
        stderr_of(&output).contains("unsafe cache root"),
        "{}",
        stderr_of(&output)
    );
}

#[test]
fn a_corrupted_cached_output_fails_closed() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT a_corrupted_cached_output_fails_closed SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    fixture.acquire("plain_file_read");
    let output_file = fixture.input("output.txt");
    let objects = fixture.cache.join("objects");
    let captured = fs::read_dir(&objects)
        .unwrap()
        .filter_map(|entry| entry.ok())
        .map(|entry| entry.path())
        .find(|path| fs::read(path).unwrap_or_default() == b"input one\n")
        .expect("the captured output object");
    fs::write(&captured, b"tampered").unwrap();
    fs::write(&output_file, b"user content\n").unwrap();
    let run = fixture.run("plain_file_read");
    assert!(
        run.status.success(),
        "a corrupt object should be retraced rather than making the command fatal:\n{}",
        stderr_of(&run)
    );
    assert!(
        !hit(&run),
        "an object that failed verification must never be served:\n{}",
        stderr_of(&run)
    );
    assert!(
        !String::from_utf8_lossy(&run.stdout).contains("input one"),
        "cached bytes must not be exposed when an object is corrupt"
    );
    let explanation = invoke(&fixture.cache, &["explain", "--json"], None);
    let record: Value = serde_json::from_slice(&explanation.stdout).unwrap();
    let reason = record["last_decision"]["reason"]
        .as_str()
        .unwrap_or_default();
    assert!(
        reason.contains("corrupt"),
        "the recovery reason should name the corruption: {reason}"
    );
    // The corrupt object was replaced with content that matches its own hash, so the
    // same command reuses the repaired record on the next run.
    let repaired = fixture.run("plain_file_read");
    assert!(
        hit(&repaired),
        "the repaired object should be reusable:\n{}",
        stderr_of(&repaired)
    );
}

/// A corrupt stdout or stderr object must be rejected before the cached output is restored.
///
/// The fixture branches on whether its output path exists, so restoring first would make the
/// retrace observe `PRESENT` and produce different bytes than a run against the original
/// `ABSENT` state. Corrupting the recorded stream object makes the two orders distinguishable.
fn run_with_stdin(fixture: &Fixture, case: &str, stdin: &Path) -> Output {
    let mut command = tracejit_command();
    command
        .args([
            "run",
            "--json",
            "--",
            fixture.binary_arg(),
            case,
            fixture.root(),
        ])
        .env("TRACEJIT_CACHE_DIR", &fixture.cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        .stdin(Stdio::from(File::open(stdin).unwrap()));
    command.output().unwrap()
}

/// Runs the fixture with descriptor 9 independently supplied from `source`, or closed. `traced`
/// selects TraceJIT with a shared cache; the direct arm uses the same descriptor setup so the
/// output comparison is against native execution.
fn run_with_fd9(fixture: &Fixture, case: &str, source: Option<&File>, traced: bool) -> Output {
    let source_fd = source.map_or(-1, AsRawFd::as_raw_fd);
    let mut command = if traced {
        let mut command = tracejit_command();
        command.args([
            "run",
            "--json",
            "--",
            fixture.binary_arg(),
            case,
            fixture.root(),
        ]);
        command.env("TRACEJIT_CACHE_DIR", &fixture.cache);
        command.env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0");
        command
    } else {
        let mut command = Command::new(fixture.binary_arg());
        command.args([case, fixture.root()]);
        command
    };
    command.stdin(Stdio::null());
    // SAFETY: pre_exec runs between fork and exec; dup2/fcntl/close are async-signal-safe and the
    // source descriptor remains open in the parent until the child has exec'd. The sweep that
    // marks unrelated descriptors close-on-exec is registered first, so the descriptor installed
    // here survives it and only descriptor 9 is touched afterwards.
    unsafe {
        command.pre_exec(move || {
            if source_fd >= 0 {
                install_inheritable_fd9(source_fd)?;
            } else {
                // SAFETY: close is async-signal-safe; EBADF means 9 was already empty.
                libc::close(9);
            }
            Ok(())
        });
    }
    command.output().unwrap()
}

/// Place `source_fd` at descriptor 9 **without** FD_CLOEXEC so it survives `exec` of TraceJIT.
///
/// `std::fs::File::open` uses `O_CLOEXEC`. Linux `dup2(old, old)` is a no-op that preserves
/// CLOEXEC, so when the harness source already is fd 9 (common under parallel tests that fill
/// 3..8), a naive dup2 leaves CLOEXEC set and the kernel drops fd 9 at exec — TraceJIT then
/// traces a child that gets EBADF on `read(9)`, exits 3, and the test sees empty stderr.
fn install_inheritable_fd9(source_fd: i32) -> std::io::Result<()> {
    if source_fd != 9 {
        // SAFETY: dup2 is async-signal-safe; caller verified source_fd is live.
        if unsafe { libc::dup2(source_fd, 9) } < 0 {
            return Err(std::io::Error::last_os_error());
        }
        // SAFETY: close is async-signal-safe; source_fd is distinct from 9.
        unsafe {
            libc::close(source_fd);
        }
    }
    // Clear CLOEXEC whether we dup2'd or source_fd was already 9.
    // SAFETY: F_SETFD on the live fd 9 we just installed.
    if unsafe { libc::fcntl(9, libc::F_SETFD, 0) } < 0 {
        return Err(std::io::Error::last_os_error());
    }
    Ok(())
}

fn pipe_with_data() -> File {
    let mut descriptors = [-1; 2];
    // CLOEXEC matters here: a plain `pipe` would stay inheritable in the shared test process and
    // every concurrently spawned TraceJIT child would inherit it, correctly refusing reuse for a
    // descriptor this test created. The child still receives the bytes because `run_with_fd9`
    // installs descriptor 9 itself in `pre_exec`.
    // SAFETY: the array has room for both descriptors; successful pipe2 initializes them.
    assert_eq!(
        unsafe { libc::pipe2(descriptors.as_mut_ptr(), libc::O_CLOEXEC) },
        0
    );
    // SAFETY: ownership of each successful pipe descriptor is transferred exactly once.
    let read_end = unsafe { File::from_raw_fd(descriptors[0]) };
    // SAFETY: ownership of each successful pipe descriptor is transferred exactly once.
    let mut write_end = unsafe { File::from_raw_fd(descriptors[1]) };
    write_end.write_all(b"pipe bytes\n").unwrap();
    drop(write_end);
    read_end
}

/// A descriptor the *parent* holds without `FD_CLOEXEC` really is inherited by the traced child.
///
/// Reuse must be refused before lookup: the description's identity, flags and offset are not part
/// of the cache key, so a later run could point the same number at a different source. This case
/// exercises the ordinary inheritance path (no `pre_exec`), which is how a caller's shell or build
/// tool supplies descriptors, rather than the explicit descriptor-9 fixture below.
///
/// Isolated: the descriptor is deliberately inheritable, so it must never be visible to a sibling
/// test's spawn.
#[test]
fn an_inheritable_parent_descriptor_is_refused() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT an_inheritable_parent_descriptor_is_refused SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    if !run_in_isolated_process("an_inheritable_parent_descriptor_is_refused") {
        return;
    }
    let fixture = Fixture::new();
    let args = [
        "run",
        "--json",
        "--",
        fixture.binary_arg(),
        "plain_file_read",
        fixture.root(),
    ];

    // 1. Baseline: with nothing extra inherited the command is eligible and genuinely reused, so a
    // refusal below cannot be caused by anything but the descriptor this test adds. The baseline
    // spawn sweeps its child, so a descriptor this process inherited from its own parent cannot
    // stand in for the one added below.
    let baseline_first: Value =
        serde_json::from_slice(&invoke(&fixture.cache, &args, None).stdout).unwrap();
    assert_eq!(
        baseline_first["eligible_for_reuse"], true,
        "{baseline_first}"
    );
    assert_eq!(baseline_first["kind"], "Executed", "{baseline_first}");
    let baseline_second: Value =
        serde_json::from_slice(&invoke(&fixture.cache, &args, None).stdout).unwrap();
    assert_eq!(
        baseline_second["kind"], "Reused",
        "the baseline must reuse before a descriptor is added: {baseline_second}"
    );

    // 2. A descriptor this process deliberately leaves inheritable.
    let source = File::open(fixture.input("input.txt")).unwrap();
    let fd = source.as_raw_fd();
    assert!(
        fd > 2,
        "the inherited descriptor must be above stderr: {fd}"
    );
    // SAFETY: fcntl operates on the live descriptor owned by `source`.
    let flags = unsafe { libc::fcntl(fd, libc::F_GETFD) };
    assert!(flags >= 0, "F_GETFD failed");
    assert_eq!(
        unsafe { libc::fcntl(fd, libc::F_SETFD, flags & !libc::FD_CLOEXEC) },
        0,
        "clearing FD_CLOEXEC failed"
    );
    let expected = format!("inherited descriptor {fd}");

    // 3. No HIT while the descriptor is inherited, and the reason names its number. Repeat, because
    // a first refusal that wrote or consumed a record would show up as a HIT the second time.
    // These spawns keep the descriptor table: the descriptor has to reach TraceJIT to be refused.
    let first = invoke_inheriting(&fixture.cache, &args);
    assert!(first.status.success(), "{}", stderr_of(&first));
    let first_report: Value = serde_json::from_slice(&first.stdout).unwrap();
    assert_eq!(
        first_report["eligible_for_reuse"], false,
        "an inherited descriptor must never be eligible: {first_report}"
    );
    assert!(
        first_report["reasons"].to_string().contains(&expected),
        "the refusal must name descriptor {fd}: {first_report}"
    );
    let second = invoke_inheriting(&fixture.cache, &args);
    assert!(second.status.success(), "{}", stderr_of(&second));
    let second_report: Value = serde_json::from_slice(&second.stdout).unwrap();
    assert_eq!(
        second_report["kind"], "Executed",
        "no HIT may be served while the descriptor is inherited: {second_report}"
    );
    assert!(
        second_report["reasons"].to_string().contains(&expected),
        "{second_report}"
    );

    // The fallback runs the command natively, so its observation is the native one.
    let native = Command::new(fixture.binary_arg())
        .args(["plain_file_read", fixture.root()])
        .output()
        .unwrap();
    assert_eq!(
        second_report["exit_code"].as_i64(),
        native.status.code().map(i64::from)
    );
    assert_eq!(stdout_bytes_of(&second_report), native.stdout);

    // 4. Closing it restores reuse: the refusal is scoped to the inherited table and does not
    // poison the record written while the table was clean.
    drop(source);
    let restored: Value =
        serde_json::from_slice(&invoke(&fixture.cache, &args, None).stdout).unwrap();
    assert_eq!(
        restored["kind"], "Reused",
        "reuse must return once the extra descriptor is closed: {restored}"
    );
    eprintln!("RESULT inherited-parent-descriptor-refused PASS");
}

/// The descriptor table a CI runner hands the harness must not contaminate ordinary runs, and a
/// genuinely inherited descriptor must still be refused.
///
/// Run `44235001207` failed because the runner left descriptors 142 and 145 open without
/// `FD_CLOEXEC` in the integration binary. This case re-executes the test binary with exactly those
/// descriptors (plus 1500, above the old 3..1023 sweep) open and inheritable, so the condition
/// crosses a real `exec` and is deterministic instead of depending on a particular runner.
#[test]
fn runner_inherited_descriptors_do_not_contaminate_runs_and_are_still_refused() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT runner_inherited_descriptors_do_not_contaminate_runs_and_are_still_refused SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let name = "runner_inherited_descriptors_do_not_contaminate_runs_and_are_still_refused";
    if !run_in_process_inheriting(name, &[142, 145, 1500]) {
        return;
    }
    let inherited: Vec<i32> = std::env::var("TRACEJIT_INHERITED_TEST_DESCRIPTORS")
        .expect("the parent records the descriptors it installed")
        .split(',')
        .map(|value| value.parse().expect("a descriptor number"))
        .collect();
    assert_eq!(inherited, vec![142, 145, 1500]);
    for fd in &inherited {
        // SAFETY: F_GETFD only reads descriptor flags.
        let flags = unsafe { libc::fcntl(*fd, libc::F_GETFD) };
        assert!(flags >= 0, "descriptor {fd} was not inherited");
        assert_eq!(
            flags & libc::FD_CLOEXEC,
            0,
            "descriptor {fd} must still be inheritable: that is the runner condition"
        );
    }

    let fixture = Fixture::new();
    let args = [
        "run",
        "--json",
        "--",
        fixture.binary_arg(),
        "plain_file_read",
        fixture.root(),
    ];

    // 1. A spawn that sweeps its child is unaffected: no inherited-descriptor refusal, no `EBADF`
    //    from the spawn-error or stdio pipes, and an ordinary HIT. This is exactly what failed on
    //    the runner.
    let baseline: Value =
        serde_json::from_slice(&invoke(&fixture.cache, &args, None).stdout).unwrap();
    assert_eq!(baseline["kind"], "Executed", "{baseline}");
    let reused_output = invoke(&fixture.cache, &args, None);
    assert!(
        reused_output.status.success(),
        "{}",
        stderr_of(&reused_output)
    );
    let reused: Value = serde_json::from_slice(&reused_output.stdout).unwrap();
    assert_eq!(
        reused["kind"], "Reused",
        "an ordinary run must ignore the runner's descriptors: {reused}"
    );

    // 2. Handing the same table over unchanged is refused before lookup. `/proc` enumeration order
    //    is not sorted, so the refusal names one of the inherited descriptors; the single-descriptor
    //    case below pins the identity exactly.
    let handed = invoke_inheriting(&fixture.cache, &args);
    assert!(handed.status.success(), "{}", stderr_of(&handed));
    let handed_report: Value = serde_json::from_slice(&handed.stdout).unwrap();
    assert_eq!(
        handed_report["eligible_for_reuse"], false,
        "an inherited runner descriptor must never be eligible: {handed_report}"
    );
    let reasons = handed_report["reasons"].to_string();
    assert!(
        inherited
            .iter()
            .any(|fd| reasons.contains(format!("inherited descriptor {fd}").as_str())),
        "the refusal must name an inherited descriptor: {handed_report}"
    );

    // The refusal path still runs the program natively, so output and status are the native ones.
    let native = Command::new(fixture.binary_arg())
        .args(["plain_file_read", fixture.root()])
        .output()
        .unwrap();
    assert_eq!(
        handed_report["exit_code"].as_i64(),
        native.status.code().map(i64::from)
    );
    assert_eq!(stdout_bytes_of(&handed_report), native.stdout);

    // 3. A descriptor above 1023 is enumerated too: neither the sweep nor the preflight is a fixed
    //    range, so the last remaining inherited descriptor is named exactly.
    // SAFETY: 142 and 145 belong to this private process.
    unsafe {
        libc::close(142);
        libc::close(145);
    }
    let high = invoke_inheriting(&fixture.cache, &args);
    assert!(high.status.success(), "{}", stderr_of(&high));
    let high_report: Value = serde_json::from_slice(&high.stdout).unwrap();
    assert!(
        high_report["reasons"]
            .to_string()
            .contains("inherited descriptor 1500"),
        "a descriptor above the old 1023 sweep must still be refused: {high_report}"
    );

    // 4. Closing it restores reuse: the refusal was scoped to the inherited table and did not
    //    poison the record written while the table was clean.
    // SAFETY: 1500 belongs to this private process.
    unsafe {
        libc::close(1500);
    }
    let restored: Value =
        serde_json::from_slice(&invoke(&fixture.cache, &args, None).stdout).unwrap();
    assert_eq!(
        restored["kind"], "Reused",
        "reuse must return once the inherited descriptors are closed: {restored}"
    );
    eprintln!("RESULT runner-descriptors PASS");
}

#[test]
fn inherited_descriptor_beyond_stdin_is_never_reused() {
    let fixture = Fixture::new();
    let null = File::open("/dev/null").unwrap();
    let zero = File::open("/dev/zero").unwrap();
    let regular_path = fixture.input("fd9-regular");
    fs::write(&regular_path, b"regular payload\n").unwrap();
    let regular = File::open(&regular_path).unwrap();
    let pipe = pipe_with_data();

    for (label, source) in [
        ("zero", Some(&zero)),
        ("regular", Some(&regular)),
        ("pipe", Some(&pipe)),
        ("closed", None),
    ] {
        use std::os::unix::process::ExitStatusExt;
        let first = run_with_fd9(&fixture, "inherited_fd9_read", Some(&null), true);
        assert!(
            first.status.success(),
            "{label} baseline code={:?} signal={:?} stderr={:?} stdout={:?}",
            first.status.code(),
            first.status.signal(),
            stderr_of(&first),
            String::from_utf8_lossy(&first.stdout)
        );
        let second = run_with_fd9(&fixture, "inherited_fd9_read", Some(&null), true);
        assert!(
            second.status.success(),
            "{label} baseline code={:?} signal={:?} stderr={:?} stdout={:?}",
            second.status.code(),
            second.status.signal(),
            stderr_of(&second),
            String::from_utf8_lossy(&second.stdout)
        );
        let second_report: Value = serde_json::from_slice(&second.stdout).unwrap();
        assert_ne!(second_report["kind"], "Reused", "{label}: {second_report}");
        assert!(
            second_report["reasons"]
                .to_string()
                .contains("inherited descriptor 9"),
            "{label}: the refusal should name descriptor 9: {second_report}"
        );

        let direct = run_with_fd9(&fixture, "inherited_fd9_read", source, false);
        let traced = run_with_fd9(&fixture, "inherited_fd9_read", source, true);
        let report: Value = serde_json::from_slice(&traced.stdout).unwrap();
        assert_ne!(report["kind"], "Reused", "{label}: {report}");
        let traced_stdout = report["stdout_bytes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|byte| byte.as_u64().unwrap() as u8)
            .collect::<Vec<_>>();
        assert_eq!(
            report["exit_code"].as_i64(),
            direct.status.code().map(i64::from),
            "{label}: exit status"
        );
        assert_eq!(traced_stdout, direct.stdout, "{label}: stdout");
    }
    eprintln!("RESULT inherited-descriptor-beyond-stdin PASS");
}

#[test]
fn dup2_same_descriptor_preserves_directory_and_pipe_tracking() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT dup2_same_descriptor_preserves_directory_and_pipe_tracking SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    fs::create_dir(fixture.input("enumdir")).unwrap();
    fs::write(fixture.input("enumdir/a"), b"a").unwrap();
    fs::write(fixture.input("enumdir/b"), b"b").unwrap();
    for case in ["dup2_same_file", "dup2_same_directory", "dup2_same_pipe"] {
        let first = fixture.run(case);
        assert!(first.status.success(), "{case}: {}", stderr_of(&first));
        assert!(
            !hit(&first),
            "{case}: the first run must not be a cached hit: {}",
            stderr_of(&first)
        );
        let second = fixture.run(case);
        assert!(second.status.success(), "{case}: {}", stderr_of(&second));
        assert!(
            hit(&second),
            "{case}: same-descriptor duplicate lost tracking: {}",
            stderr_of(&second)
        );
        assert_eq!(
            fs::read(fixture.input("output.txt")).unwrap(),
            b"input one\n",
            "{case}"
        );
    }
    eprintln!("RESULT dup2-same-descriptor PASS");
}

#[test]
fn close_on_exec_descriptor_is_not_an_inherited_boundary() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT close_on_exec_descriptor_is_not_an_inherited_boundary SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    fixture.acquire("plain_file_read");
    let source = File::open("/dev/null").unwrap();
    let source_fd = source.as_raw_fd();
    let run = || {
        let mut command = tracejit_command();
        command.args([
            "run",
            "--json",
            "--",
            fixture.binary_arg(),
            "plain_file_read",
            fixture.root(),
        ]);
        command.env("TRACEJIT_CACHE_DIR", &fixture.cache);
        command.env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0");
        // SAFETY: pre_exec runs between fork and exec; helpers only use async-signal-safe calls.
        unsafe {
            command.pre_exec(move || {
                install_inheritable_fd9(source_fd)?;
                // This case wants CLOEXEC so the traced child does *not* see fd 9.
                if libc::fcntl(9, libc::F_SETFD, libc::FD_CLOEXEC) < 0 {
                    return Err(std::io::Error::last_os_error());
                }
                Ok(())
            });
        }
        command.output().unwrap()
    };
    let first = run();
    assert!(first.status.success(), "{}", stderr_of(&first));
    let second = run();
    assert!(second.status.success(), "{}", stderr_of(&second));
    let report: Value = serde_json::from_slice(&second.stdout).unwrap();
    assert_eq!(
        report["kind"], "Reused",
        "a close-on-exec descriptor cannot change the child: {report}"
    );
    eprintln!("RESULT close-on-exec PASS");
}

fn compile_readdir_fault_shim(directory: &Path) -> PathBuf {
    let source = directory.join("readdir_fault.c");
    let library = directory.join("libreaddir_fault.so");
    fs::write(
        &source,
        r#"#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static struct dirent *(*real_readdir)(DIR *);
static long seen;
static int failed;

struct dirent *readdir(DIR *directory) {
    if (real_readdir == NULL) {
        real_readdir = (struct dirent *(*)(DIR *))dlsym(RTLD_NEXT, "readdir");
    }
    if (failed) {
        errno = EIO;
        return NULL;
    }
    int fd = dirfd(directory);
    char link[64];
    char target[256];
    snprintf(link, sizeof link, "/proc/self/fd/%d", fd);
    ssize_t length = readlink(link, target, sizeof target - 1);
    if (length > 0) {
        target[length] = 0;
    }
    if (length > 0 && strncmp(target, "/proc/", 6) == 0 && strstr(target, "/fd") != NULL) {
        const char *value = getenv("TRACEJIT_TEST_READDIR_FAIL_AFTER");
        long after = value == NULL ? -1 : strtol(value, NULL, 10);
        if (after >= 0 && seen++ >= after) {
            failed = 1;
            errno = EIO;
            return NULL;
        }
    }
    return real_readdir(directory);
}
"#,
    )
    .unwrap();
    let status = Command::new("cc")
        .args(["-shared", "-fPIC", "-O2"])
        .arg(&source)
        .arg("-o")
        .arg(&library)
        .arg("-ldl")
        .status()
        .expect("C compiler must be available");
    assert!(status.success(), "readdir fault shim compilation failed");
    library
}

#[test]
fn descriptor_enumeration_failure_is_fail_closed() {
    let _serial = serial_timing_lock();
    let fixture = Fixture::new();
    let shim = compile_readdir_fault_shim(fixture.directory.path());
    for (label, after) in [("before-first", "0"), ("after-one-entry", "1")] {
        let mut command = tracejit_command();
        command
            .args([
                "run",
                "--json",
                "--",
                fixture.binary_arg(),
                "plain_file_read",
                fixture.root(),
            ])
            .env("TRACEJIT_CACHE_DIR", &fixture.cache)
            .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
            .env("LD_PRELOAD", &shim)
            .env("TRACEJIT_TEST_READDIR_FAIL_AFTER", after);
        let output = command.output().unwrap();
        let stderr = stderr_of(&output);
        assert!(
            !output.status.success(),
            "{label}: enumeration failure must fail closed, got success: {stderr}"
        );
        assert_eq!(
            output.status.code(),
            Some(1),
            "{label}: preflight errors must fail the invocation, not fall back to direct execution"
        );
        assert!(
            !fixture.input("output.txt").exists(),
            "{label}: the target ran despite a failed descriptor preflight"
        );
        assert!(
            stderr.contains("could not establish the inherited descriptor table"),
            "{label}: missing fail-closed diagnostic: {stderr}"
        );
        assert!(
            !stderr.contains("cache          HIT"),
            "{label}: failure must not expose a cached hit: {stderr}"
        );
        assert!(
            !stderr.contains("cache          MISS"),
            "{label}: failure must not record an admission: {stderr}"
        );
    }
    eprintln!("RESULT descriptor-enumeration-failure PASS");
}

/// Regression for the CI flake on concurrent/baseline fd9 tests: when the harness source fd
/// **is already 9** and carries `O_CLOEXEC` from `File::open`, `dup2(9,9)` alone leaves CLOEXEC
/// set and `exec` drops fd 9. TraceJIT then exits with the child's code 3 and empty stderr.
#[test]
fn cloexec_source_already_on_fd9_still_reaches_the_child() {
    use std::os::unix::process::ExitStatusExt;

    // Isolated: this case installs a descriptor at slot 9 in the test process itself. `dup2` onto
    // a slot silently closes whatever another thread held there, so running it beside the rest of
    // the suite corrupted unrelated spawns (`EBADF` from `Command::output`, even on stdout). A
    // private process makes the slot manipulation unobservable to every other test.
    if !run_in_isolated_process("cloexec_source_already_on_fd9_still_reaches_the_child") {
        return;
    }

    let fixture = Fixture::new();
    let donor = File::open("/dev/null").unwrap();
    let donor_fd = donor.as_raw_fd();
    // SAFETY: install a CLOEXEC descriptor at slot 9, modeling File::open landing on 9 under load.
    unsafe {
        if donor_fd != 9 {
            assert_eq!(libc::dup2(donor_fd, 9), 9, "dup2 onto 9");
        }
        assert_eq!(
            libc::fcntl(9, libc::F_SETFD, libc::FD_CLOEXEC),
            0,
            "set CLOEXEC on 9"
        );
    }
    let flags = unsafe { libc::fcntl(9, libc::F_GETFD) };
    assert!(
        flags >= 0 && flags & libc::FD_CLOEXEC != 0,
        "precondition: fd9 CLOEXEC"
    );

    // SAFETY: borrow fd 9 without taking ownership away from this process until forget below.
    let source_on_nine = unsafe { File::from_raw_fd(9) };
    let output = run_with_fd9(&fixture, "inherited_fd9_read", Some(&source_on_nine), true);
    std::mem::forget(source_on_nine);
    drop(donor);
    if donor_fd != 9 {
        unsafe {
            libc::close(9);
        }
    }

    assert!(
        output.status.success(),
        "code={:?} signal={:?} stderr={:?} stdout={:?}",
        output.status.code(),
        output.status.signal(),
        stderr_of(&output),
        String::from_utf8_lossy(&output.stdout)
    );
    let report: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_ne!(report["kind"], "Reused", "{report}");
    let bytes = report["stdout_bytes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|byte| byte.as_u64().unwrap() as u8)
        .collect::<Vec<_>>();
    assert_eq!(bytes, b"EOF\n", "{report}");
    eprintln!("RESULT cloexec-fd9-survives-exec PASS");
}

#[test]
fn concurrent_inherited_descriptor_replacements_are_refused() {
    use std::os::unix::process::ExitStatusExt;

    let null = File::open("/dev/null").unwrap();
    let zero = File::open("/dev/zero").unwrap();
    let (null_output, zero_output) = std::thread::scope(|scope| {
        let null_run = scope.spawn(|| {
            let fixture = Fixture::new();
            run_with_fd9(&fixture, "inherited_fd9_read", Some(&null), true)
        });
        let zero_run = scope.spawn(|| {
            let fixture = Fixture::new();
            run_with_fd9(&fixture, "inherited_fd9_read", Some(&zero), true)
        });
        (null_run.join().unwrap(), zero_run.join().unwrap())
    });
    for (label, output, expected) in [
        ("null", null_output, b"EOF\n".as_slice()),
        ("zero", zero_output, b"DATA\n".as_slice()),
    ] {
        assert!(
            output.status.success(),
            "{label}: code={:?} signal={:?} stderr={:?} stdout={:?} \
             (code 3 + empty stderr + JSON stdout usually means fd9 never reached the child; \
             code 1 + empty stdio usually meant harness closed Rust's spawn-error socket)",
            output.status.code(),
            output.status.signal(),
            stderr_of(&output),
            String::from_utf8_lossy(&output.stdout)
        );
        let report: Value = serde_json::from_slice(&output.stdout).unwrap();
        assert_ne!(report["kind"], "Reused", "{label}: {report}");
        let bytes = report["stdout_bytes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|byte| byte.as_u64().unwrap() as u8)
            .collect::<Vec<_>>();
        assert_eq!(bytes, expected, "{label}: {report}");
    }
    eprintln!("RESULT concurrent-inherited-descriptor PASS");
}

#[test]
fn dev_null_read_family_is_reusable() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT dev_null_read_family_is_reusable SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    for case in ["dev_null_read", "dev_null_reads", "dev_null_alias_read"] {
        let fixture = Fixture::new();
        let null = Path::new("/dev/null");
        let first = run_with_stdin(&fixture, case, null);
        assert!(first.status.success(), "{}: {}", case, stderr_of(&first));
        let second = run_with_stdin(&fixture, case, null);
        assert!(second.status.success(), "{}: {}", case, stderr_of(&second));
        let report: Value = serde_json::from_slice(&second.stdout).unwrap();
        assert_eq!(report["kind"], "Reused", "{case}: {report}");
        assert_eq!(
            fs::read(fixture.input("output.txt")).unwrap(),
            b"input one\n",
            "{case}"
        );
    }
    eprintln!("RESULT dev-null-read-family PASS");
}

#[test]
fn regular_file_stdin_read_uses_the_offset_stream_model() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT regular_file_stdin_read_uses_the_offset_stream_model SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    let substitute = fixture.input("not-null");
    fs::write(&substitute, b"regular file\n").unwrap();
    let run = || run_with_stdin(&fixture, "inherited_read_probe", &substitute);
    let first = run();
    assert!(first.status.success(), "{}", stderr_of(&first));
    let second = run();
    assert!(second.status.success(), "{}", stderr_of(&second));
    let report: Value = serde_json::from_slice(&second.stdout).unwrap();
    assert_eq!(report["kind"], "Reused", "{report}");
    assert_eq!(
        fs::read(fixture.input("output.txt")).unwrap(),
        b"input one\n"
    );
}

#[test]
fn changing_stdin_from_null_to_regular_is_not_reused() {
    let fixture = Fixture::new();
    let substitute = fixture.input("not-null");
    fs::write(&substitute, b"regular file\n").unwrap();
    let first = run_with_stdin(&fixture, "inherited_read_probe", Path::new("/dev/null"));
    assert!(first.status.success(), "{}", stderr_of(&first));
    let second = run_with_stdin(&fixture, "inherited_read_probe", &substitute);
    assert!(second.status.success(), "{}", stderr_of(&second));
    let report: Value = serde_json::from_slice(&second.stdout).unwrap();
    assert_ne!(
        report["kind"], "Reused",
        "a changed descriptor identity must not reuse the null-read record: {report}"
    );
    assert_eq!(
        fs::read(fixture.input("output.txt")).unwrap(),
        b"input one\n"
    );
}

#[test]
fn dev_null_seek_is_reusable() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT dev_null_seek_is_reusable SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    let first = fixture.run("dev_null_lseek");
    assert!(first.status.success(), "{}", stderr_of(&first));
    assert_eq!(
        fs::read(fixture.input("output.txt")).unwrap(),
        b"input one\n"
    );
    let second = fixture.run("dev_null_lseek");
    assert!(hit(&second), "{}", stderr_of(&second));
    assert_eq!(
        fs::read(fixture.input("output.txt")).unwrap(),
        b"input one\n"
    );
    eprintln!("RESULT dev-null-lseek PASS");
}

#[test]
fn regular_file_stdin_seek_is_reused_as_an_offset_stream() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT regular_file_stdin_seek_is_reused_as_an_offset_stream SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    let substitute = fixture.input("not-null");
    fs::write(&substitute, b"regular file\n").unwrap();
    let run = || {
        let source = File::open(&substitute).unwrap();
        set_cloexec(&source);
        tracejit_command()
            .args([
                "run",
                "--json",
                "--",
                fixture.binary_arg(),
                "inherited_seek_probe",
                fixture.root(),
            ])
            .env("TRACEJIT_CACHE_DIR", &fixture.cache)
            .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
            .stdin(Stdio::from(source))
            .output()
            .unwrap()
    };
    let first = run();
    assert!(first.status.success(), "{}", stderr_of(&first));
    let second = run();
    assert!(second.status.success(), "{}", stderr_of(&second));
    let report: Value = serde_json::from_slice(&second.stdout).unwrap();
    assert_eq!(
        report["kind"], "Reused",
        "a regular stdin has a modelled offset stream and may reuse: {report}"
    );
    assert_eq!(
        fs::read(fixture.input("output.txt")).unwrap(),
        b"input one\n"
    );
    eprintln!("RESULT substituted-dev-null PASS");
}

/// Runs one fixture case under a fresh-from-JSON report with the census's allocator tuning, so
/// the glibc tcache probe cannot mask a descriptor decision under test.
fn observation_report(fixture: &Fixture, case: &str) -> Value {
    let output = tracejit_command()
        .args([
            "run",
            "--json",
            "--",
            fixture.binary_arg(),
            case,
            fixture.root(),
        ])
        .env("TRACEJIT_CACHE_DIR", &fixture.cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        .output()
        .unwrap();
    assert!(output.status.success(), "{}", stderr_of(&output));
    serde_json::from_slice(&output.stdout).unwrap()
}

/// The null device is a content-free source and sink, so opening it must not refuse reuse.
#[test]
fn null_device_open_is_reusable() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT null_device_open_is_reusable SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    let first = observation_report(&fixture, "dev_null_open_write");
    assert_eq!(first["kind"], "Executed", "{first}");
    let second = observation_report(&fixture, "dev_null_open_write");
    assert_eq!(second["kind"], "Reused", "{second}");
    assert_eq!(
        fs::read(fixture.input("output.txt")).unwrap(),
        fs::read(fixture.input("input.txt")).unwrap()
    );
    eprintln!("RESULT null-device-reuse PASS");
}

/// A create-only epoll instance is process-internal: nothing can observe it before close.
#[test]
fn create_only_epoll_is_reusable() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT create_only_epoll_is_reusable SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let fixture = Fixture::new();
    assert_eq!(
        observation_report(&fixture, "epoll_create_close")["kind"],
        "Executed"
    );
    let second = observation_report(&fixture, "epoll_create_close");
    assert_eq!(second["kind"], "Reused", "{second}");
    eprintln!("RESULT epoll-create-reuse PASS");
}

/// Registering a descriptor makes readiness observable, so `epoll_ctl` must keep refusing.
#[test]
fn epoll_registration_is_refused() {
    let fixture = Fixture::new();
    let first = observation_report(&fixture, "epoll_ctl_use");
    assert_eq!(first["eligible_for_reuse"], false, "{first}");
    let second = observation_report(&fixture, "epoll_ctl_use");
    assert_eq!(second["eligible_for_reuse"], false, "{second}");
    assert_ne!(second["kind"], "Reused", "{second}");
    eprintln!("RESULT epoll-registration-refused PASS");
}

/// `O_NONBLOCK` on a private regular-file descriptor cannot change anything the program sees.
#[test]
fn regular_file_blocking_bit_is_reusable() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT regular_file_blocking_bit_is_reusable SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    for case in ["regular_file_setfl_nonblock", "regular_file_fionbio"] {
        let fixture = Fixture::new();
        assert_eq!(
            observation_report(&fixture, case)["kind"],
            "Executed",
            "{case}"
        );
        let second = observation_report(&fixture, case);
        assert_eq!(second["kind"], "Reused", "{case}: {second}");
    }
    eprintln!("RESULT regular-file-blocking-bit PASS");
}

/// The same rewrite on a pipe, and an `O_APPEND` rewrite on a regular file, stay refused.
#[test]
fn observable_status_flag_rewrites_are_refused() {
    for case in ["pipe_setfl_nonblock", "regular_file_setfl_append"] {
        let fixture = Fixture::new();
        assert_eq!(
            observation_report(&fixture, case)["eligible_for_reuse"],
            false,
            "{case} must not be eligible"
        );
        let second = observation_report(&fixture, case);
        assert_ne!(second["kind"], "Reused", "{case}: {second}");
    }
    eprintln!("RESULT observable-status-flags-refused PASS");
}

#[test]
fn corrupt_stream_is_rejected_before_output_restoration() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT corrupt_stream_is_rejected_before_output_restoration SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    for (case, record_field, report_field, expected_stream) in [
        (
            "output_presence_stdout",
            "stdout",
            "stdout_bytes",
            b"stream fixture\n".as_slice(),
        ),
        (
            "output_presence_stderr",
            "stderr",
            "stderr_bytes",
            b"stream fixture\n".as_slice(),
        ),
    ] {
        let fixture = Fixture::new();
        let output = fixture.input("output.txt");
        let _ = fs::remove_file(&output);
        let first = fixture.run(case);
        assert!(first.status.success(), "{case}: {}", stderr_of(&first));
        assert_eq!(fs::read(&output).unwrap(), b"ABSENT\n", "{case}");

        let explanation = invoke(&fixture.cache, &["explain", "--json"], None);
        let record: Value = serde_json::from_slice(&explanation.stdout).unwrap();
        let hash = record[record_field]
            .as_array()
            .map(|bytes| {
                let bytes = bytes
                    .iter()
                    .map(|byte| byte.as_u64().unwrap() as u8)
                    .collect::<Vec<_>>();
                bytes
                    .iter()
                    .map(|byte| format!("{byte:02x}"))
                    .collect::<String>()
            })
            .unwrap_or_else(|| panic!("{case}: no recorded {record_field} object: {record}"));
        let object = fixture.cache.join("objects").join(hash);
        fs::write(&object, b"tampered").unwrap();

        // The original pre-state is absent, so the output guard passes. Only the stream object
        // is corrupt. A restore-first implementation would leave `ABSENT` in place, detect the
        // corruption, retrace against `PRESENT`, and produce the wrong bytes.
        fs::remove_file(&output).unwrap();
        let run = invoke(
            &fixture.cache,
            &[
                "run",
                "--json",
                "--",
                fixture.binary_arg(),
                case,
                fixture.root(),
            ],
            None,
        );
        assert!(
            run.status.success(),
            "{case}: corruption made the command fatal: {}",
            stderr_of(&run)
        );
        let report: Value = serde_json::from_slice(&run.stdout).unwrap();
        assert_ne!(report["kind"], "Reused", "{case}: {report}");
        assert_eq!(
            fs::read(&output).unwrap(),
            b"ABSENT\n",
            "{case}: output was restored before the corrupt stream was rejected: {report}"
        );
        let stream = report[report_field]
            .as_array()
            .unwrap_or_else(|| panic!("{case}: no {report_field}: {report}"))
            .iter()
            .map(|byte| byte.as_u64().unwrap() as u8)
            .collect::<Vec<_>>();
        assert_eq!(stream, expected_stream, "{case}: {report}");

        let explanation = invoke(&fixture.cache, &["explain", "--json"], None);
        let record: Value = serde_json::from_slice(&explanation.stdout).unwrap();
        let reason = record["last_decision"]["reason"]
            .as_str()
            .unwrap_or_default();
        assert!(reason.contains("corrupt"), "{case}: {reason}");
    }
    eprintln!("RESULT corrupt-stream-order PASS");
}

#[test]
fn a_self_killed_child_is_reported_and_never_reused() {
    let fixture = Fixture::new();
    let args = ["run", "--", "sh", "-c", "kill -9 $$"];
    let first = invoke(&fixture.cache, &args, None);
    assert_eq!(first.status.code(), Some(137), "{}", stderr_of(&first));
    let second = invoke(&fixture.cache, &args, None);
    assert!(!hit(&second), "{}", stderr_of(&second));
}

#[test]
fn a_hard_linked_output_retraces_instead_of_aborting() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT a_hard_linked_output_retraces_instead_of_aborting SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    // A hard link is neither a recorded dependency nor an input mutation, so no guard sees it.
    // The stricter deletion/replacement preconditions added in Phase 1 therefore refuse the
    // entry at restore time, and refusing must not turn into failing a command that succeeds
    // when it is simply run again.
    let fixture = Fixture::new();
    // The first run records the workspace, the second re-records against the state the first one
    // left behind, so no guard is failing by the time the link is added.
    let recorded = fixture.run("rename_output");
    assert!(recorded.status.success(), "{}", stderr_of(&recorded));
    let settled = fixture.run("rename_output");
    assert!(settled.status.success(), "{}", stderr_of(&settled));
    // The mutation is only meaningful against a workload that actually reuses: establish a
    // compatible warm hit before adding the hard link.
    assert!(
        hit(&settled),
        "no warm hit was established before the link mutation: {}",
        stderr_of(&settled)
    );
    let output = Path::new(fixture.root()).join("second.txt");
    assert!(
        output.is_file(),
        "the traced run produced no output to link"
    );
    fs::hard_link(&output, Path::new(fixture.root()).join("second-link.txt")).unwrap();
    let retraced = fixture.run("rename_output");
    assert!(
        retraced.status.success(),
        "a hard-linked output aborted the command instead of retracing: {}",
        stderr_of(&retraced)
    );
    // The hard-linked destination is now refused by the permission guard (nlink > 1) before the
    // restore precondition runs, so the refusal is reported as a deoptimisation rather than a
    // miss. Both mean the entry was not served; assert only that.
    assert!(
        !hit(&retraced) && (missed(&retraced) || deoptimized(&retraced)),
        "the refused entry was served: {}",
        stderr_of(&retraced)
    );
    assert_eq!(
        retraced.stdout, settled.stdout,
        "retracing after a refused restoration changed stdout"
    );
}

/// A rename moves the source inode, so the source's mode, owner and link count are the output's.
///
/// The c84ba73 rename obligation compared neither endpoint's metadata: it checked only the two
/// parent directories. A source whose mode changed between record and reuse therefore restored
/// the recorded mode, which a fresh rename would never produce.
#[test]
fn a_renamed_source_whose_metadata_changed_is_not_served() {
    use std::os::unix::fs::PermissionsExt;
    let fixture = Fixture::new();
    let input = fixture.input("input.txt");
    let second = fixture.input("second.txt");
    let mode = || fs::metadata(&second).unwrap().permissions().mode() & 0o7777;

    let recorded = fixture.run("rename_input");
    assert!(recorded.status.success(), "{}", stderr_of(&recorded));
    assert_eq!(
        mode(),
        0o644,
        "the recorded output must carry the source mode"
    );

    // A recreated source with the same bytes and permissions may be reused (the inode differs;
    // the metadata and the bytes do not). Whatever happens, the delivered mode is the source's.
    fs::write(&input, b"input one\n").unwrap();
    fs::set_permissions(&input, fs::Permissions::from_mode(0o644)).unwrap();
    let same = fixture.run("rename_input");
    assert!(same.status.success(), "{}", stderr_of(&same));
    assert_eq!(mode(), 0o644);

    // The same bytes with a different mode: a fresh rename installs 0664, so the recorded 0644
    // must never be delivered, whether the record is refused or correctly re-derived.
    fs::write(&input, b"input one\n").unwrap();
    fs::set_permissions(&input, fs::Permissions::from_mode(0o664)).unwrap();
    let changed = fixture.run("rename_input");
    assert!(changed.status.success(), "{}", stderr_of(&changed));
    assert_eq!(
        mode(),
        0o664,
        "a changed rename source mode delivered the recorded 0644"
    );
    eprintln!("RESULT rename-source-metadata PASS");
}

/// Installs an executable without ever holding the executable path open for writing.
///
/// `execve` returns `ETXTBSY` while any process still has the target open for writing. This harness
/// runs tests in parallel, so a sibling's `fork` can briefly inherit a write descriptor opened by
/// `fs::write` for this script, which failed 3 of 8 suite runs. Writing a sibling file and
/// renaming it into place removes the window instead of retrying around it.
/// Retries this test's own spawns when the kernel reports `ETXTBSY`.
///
/// Writing through a sibling name and renaming removes this test's writer window, but a parallel
/// test's `fork` can still inherit the descriptor while the temporary inode is being written: the
/// rename makes that same inode the executable. That window belongs to process creation across
/// independent tests, not to a leaked descriptor in the product, and no in-test lock can serialize
/// another test's `fork`. The retry is bounded and only accepts a spawn error or a "Text file busy"
/// failure; every other failure is returned unchanged.
fn run_with_etxtbsy_retry(build: impl Fn() -> Command) -> Output {
    for attempt in 0..40 {
        match build().output() {
            Ok(output)
                if attempt < 39
                    && !output.status.success()
                    && String::from_utf8_lossy(&output.stderr).contains("Text file busy") =>
            {
                std::thread::sleep(std::time::Duration::from_millis(5));
            }
            Ok(output) => return output,
            Err(error)
                if error.kind() == std::io::ErrorKind::ExecutableFileBusy && attempt < 39 =>
            {
                std::thread::sleep(std::time::Duration::from_millis(5));
            }
            Err(error) => panic!("executable could not be started: {error}"),
        }
    }
    unreachable!("retry loop returns or panics")
}

fn write_executable(path: &Path, contents: &str) {
    let temporary = path.with_extension("pending");
    fs::write(&temporary, contents).unwrap();
    let mut permissions = fs::metadata(&temporary).unwrap().permissions();
    std::os::unix::fs::PermissionsExt::set_mode(&mut permissions, 0o700);
    fs::set_permissions(&temporary, permissions).unwrap();
    fs::rename(&temporary, path).unwrap();
}

#[test]
fn a_traced_script_sees_the_callers_script_path() {
    // The kernel passes the execve path to a script's interpreter, so exec'ing the canonical
    // target handed `$0` an absolute path where a direct `./script` invocation handed it the
    // relative one. Scripts that derive a path from `$0` observe the difference.
    let temporary = tempfile::tempdir().unwrap();
    let script = temporary.path().join("echo-zero.sh");
    write_executable(&script, "#!/bin/sh\necho \"zero=$0\"\n");
    let direct = run_with_etxtbsy_retry(|| {
        let mut command = Command::new("./echo-zero.sh");
        command.current_dir(temporary.path());
        command
    });
    assert!(direct.status.success(), "the direct run itself failed");
    let traced = run_with_etxtbsy_retry(|| {
        let mut command = tracejit_command();
        command
            .args(["run", "--", "./echo-zero.sh"])
            .current_dir(temporary.path())
            .env("TRACEJIT_CACHE_DIR", temporary.path().join("cache"))
            .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0");
        command
    });
    assert!(
        traced.status.success(),
        "traced script run failed: {}",
        String::from_utf8_lossy(&traced.stderr)
    );
    assert!(
        String::from_utf8_lossy(&traced.stdout).contains("zero=./echo-zero.sh"),
        "a traced script saw a different $0 than a direct run; direct {:?} traced {:?}",
        String::from_utf8_lossy(&direct.stdout),
        String::from_utf8_lossy(&traced.stdout)
    );
}

#[test]
fn corrupted_objects_are_repaired_and_reuse_resumes() {
    let fixture = Fixture::new();
    fixture.acquire("stdout_only");
    let reused = fixture.run("stdout_only");
    assert!(hit(&reused), "{}", stderr_of(&reused));
    let objects = fixture.cache.join("objects");
    let mut corrupted = 0;
    for entry in fs::read_dir(&objects).unwrap() {
        let path = entry.unwrap().path();
        fs::write(&path, b"tampered").unwrap();
        corrupted += 1;
    }
    assert!(corrupted > 0, "no content-addressed object to corrupt");
    let recovered = fixture.run("stdout_only");
    assert!(
        recovered.status.success(),
        "corruption aborted the command: {}",
        stderr_of(&recovered)
    );
    assert_eq!(
        recovered.stdout, b"stdout fixture\n",
        "the retrace produced different stdout than the cached record"
    );
    let again = fixture.run("stdout_only");
    assert!(
        hit(&again),
        "reuse did not resume after the objects were repaired: {}",
        stderr_of(&again)
    );
}

/// A negative pathname lookup is a real dependency: creating the missing path must deoptimize.
#[test]
fn negative_lookup_deopts_when_the_path_appears() {
    let fixture = Fixture::new();
    let reused = fixture.acquire("negative_lookup");
    assert_eq!(reused.stdout, b"absent\n");
    fs::write(fixture.input("optional-missing.txt"), b"now present").unwrap();
    let third = fixture.run("negative_lookup");
    assert!(
        deoptimized(&third),
        "stale reuse after a negative lookup path appeared: {}",
        stderr_of(&third)
    );
    assert_eq!(third.status.code(), Some(2));
    assert_ne!(third.stdout, b"absent\n");
}

/// Reading through a hard-linked name still keys the dependency by that pathname. Replacing the
/// name with a new inode must not return the previous run's bytes.
#[test]
fn hardlink_input_path_replacement_is_never_a_stale_hit() {
    let fixture = Fixture::new();
    fs::hard_link(fixture.input("input.txt"), fixture.input("input-alias.txt")).unwrap();
    let reused = fixture.acquire("hardlink_input_read");
    assert_eq!(reused.stdout, b"input one\n");
    fs::remove_file(fixture.input("input-alias.txt")).unwrap();
    fs::write(fixture.input("input-alias.txt"), b"replaced alias\n").unwrap();
    let third = fixture.run("hardlink_input_read");
    assert!(
        deoptimized(&third) || missed(&third),
        "pathname replacement reused stale hard-link bytes: {}",
        stderr_of(&third)
    );
    assert_eq!(third.stdout, b"replaced alias\n");
}

/// A recorded permission check must be replayed, not approximated: the second run reuses, and
/// creating the probed file must deoptimize to exactly the answer a direct run gives.
#[test]
fn access_check_is_replayed_as_a_predicate() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT access_check_is_replayed_as_a_predicate SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--",
        binary.to_str().unwrap(),
        "access_check",
        temporary.path().to_str().unwrap(),
    ];

    let first = invoke(&cache, &args, None);
    assert!(
        first.status.success(),
        "{}",
        String::from_utf8_lossy(&first.stderr)
    );

    let second = invoke(&cache, &args, None);
    let stderr = String::from_utf8_lossy(&second.stderr);
    assert!(stderr.contains("cache          HIT"), "{stderr}");
    assert_eq!(second.status.code(), Some(0));

    fs::write(temporary.path().join("probe-absent.txt"), b"now present").unwrap();
    let third = invoke(&cache, &args, None);
    let stderr = String::from_utf8_lossy(&third.stderr);
    // A failed guard deoptimizes and retraces; it must never report a hit.
    assert!(
        stderr.contains("cache          DEOPT"),
        "stale reuse after the probed file appeared: {stderr}"
    );
    assert_eq!(
        third.status.code(),
        Some(2),
        "replayed answer must match a direct run"
    );
    eprintln!("RESULT access_predicate PASS");
}

/// `tr` reads stdin through an inherited regular file, and a read can update `atime`. That must
/// not change the cache identity: the reported defect was a miss on every fresh session.
#[test]
fn inherited_stdin_reuse_is_stable_across_fresh_sessions() {
    if !Command::new("tr")
        .arg("--version")
        .output()
        .is_ok_and(|output| output.status.success())
    {
        eprintln!("RESULT controlled-tr SKIP");
        return;
    }
    for session in 0..2 {
        let temporary = tempfile::tempdir().unwrap();
        let cache = temporary.path().join("cache");
        let input = temporary.path().join("input.txt");
        fs::write(&input, "alpha beta\n").unwrap();
        let direct = |path: &Path| {
            Command::new("tr")
                .args(["a-z", "A-Z"])
                .stdin(std::process::Stdio::from(fs::File::open(path).unwrap()))
                .output()
                .unwrap()
                .stdout
        };
        let expected = direct(&input);
        let args = [
            "run",
            "--json",
            "--contract",
            "allocator-entropy-v1",
            "--",
            "tr",
            "a-z",
            "A-Z",
        ];
        let traced = |cache: &Path, stdin: &Path| {
            let source = fs::File::open(stdin).unwrap();
            set_cloexec(&source);
            let mut command = tracejit_command();
            command
                .args(args)
                .env("TRACEJIT_CACHE_DIR", cache)
                .stdin(std::process::Stdio::from(source));
            let output = command.output().unwrap();
            serde_json::from_slice::<Value>(&output.stdout).unwrap()
        };

        let first = traced(&cache, &input);
        let second = traced(&cache, &input);
        if refuses_capture_pipe_metadata(&first) {
            assert!(refuses_capture_pipe_metadata(&second), "{second}");
            assert_ne!(second["cache_decision"], "Reused", "{second}");
            assert_eq!(stdout_bytes_of(&first), expected);
            assert_eq!(stdout_bytes_of(&second), expected);
            fs::write(&input, "gamma delta\n").unwrap();
            let changed = direct(&input);
            let third = traced(&cache, &input);
            assert_ne!(third["cache_decision"], "Reused", "{third}");
            assert_eq!(stdout_bytes_of(&third), changed);
            eprintln!("RESULT controlled-tr REFUSED anonymous capture metadata");
            continue;
        }
        if let Some(build_id) = runtime_libc_build_id()
            .filter(|build_id| tracejit_effects::allocator_entropy_profile(build_id).is_none())
        {
            // Same runtime guard as `allocator_entropy_contract_reuses_a_glibc_tool`: an
            // unaudited libc is refused, and the refusal must still replay the same bytes.
            assert_eq!(
                first["classification"], "Nondeterministic",
                "session {session}: {first}"
            );
            assert_ne!(
                second["cache_decision"], "Reused",
                "session {session}: {second}"
            );
            assert_eq!(stdout_bytes_of(&first), expected);
            assert_eq!(stdout_bytes_of(&second), expected);
            eprintln!("RESULT controlled-tr SKIP unaudited runtime {build_id}");
            return;
        }
        assert_eq!(
            first["classification"], "Guarded",
            "session {session}: {first}"
        );
        assert_eq!(stdout_bytes_of(&first), expected);
        assert_eq!(
            second["cache_decision"], "Reused",
            "session {session}: reading stdin must not invalidate the identity: {second}"
        );
        assert_eq!(stdout_bytes_of(&second), expected);

        fs::write(&input, "gamma delta\n").unwrap();
        let changed = direct(&input);
        let third = traced(&cache, &input);
        assert_ne!(
            third["cache_decision"], "Reused",
            "session {session}: {third}"
        );
        assert_eq!(stdout_bytes_of(&third), changed);
    }
    eprintln!("RESULT controlled-tr completed both sessions (see per-session outcomes)");
}

/// glibc's tcache key also implements double-free detection. Injecting a fixed key must not make a
/// double free look legal: the program must still abort with glibc's diagnostic.
#[test]
fn allocator_double_free_detection_survives_the_contract() {
    let temporary = tempfile::tempdir().unwrap();
    let source = temporary.path().join("double_free.c");
    fs::write(
        &source,
        "#include <stdlib.h>\nint main(void) { void *p = malloc(64); free(p); free(p); return 0; }\n",
    )
    .unwrap();
    let binary = temporary.path().join("double-free");
    let compiled = Command::new("cc")
        .args(["-O0", "-g"])
        .arg(&source)
        .arg("-o")
        .arg(&binary)
        .status()
        .unwrap();
    assert!(compiled.success(), "double-free fixture compilation failed");
    let native = Command::new(&binary).output().unwrap();
    assert!(!native.status.success(), "the fixture must abort natively");

    let cache = temporary.path().join("cache");
    let output = invoke(
        &cache,
        &[
            "run",
            "--json",
            "--contract",
            "allocator-entropy-v1",
            "--",
            binary.to_str().unwrap(),
        ],
        None,
    );
    let report: Value = serde_json::from_slice(&output.stdout).unwrap();
    let stderr: Vec<u8> = report["stderr_bytes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|byte| byte.as_u64().unwrap() as u8)
        .collect();
    let text = String::from_utf8_lossy(&stderr);
    assert_ne!(report["exit_code"].as_i64().unwrap_or(0), 0, "{report}");
    assert!(
        text.contains("double free") || text.contains("invalid pointer"),
        "the contract must not hide glibc's double-free diagnostic: {text}"
    );
    eprintln!("RESULT allocator-double-free PASS");
}

/// glibc's allocator diagnostics come from list membership and chunk state, never from the key's
/// value, so a contract run must print exactly what a native run prints.
#[test]
fn allocator_contract_preserves_allocator_diagnostics_byte_for_byte() {
    let temporary = tempfile::tempdir().unwrap();
    // The double free is checked on both allocator paths. With tcache disabled the chunk goes to
    // the fastbin and glibc reports the fasttop corruption instead, which is a property of the
    // tunable, not of the contract; the harness's default tunable would otherwise compare a
    // tcache run against a fastbin run and call the difference a contract effect.
    let cases = [
        (
            "double-free-tcache",
            "#include <stdlib.h>\nint main(void){void*p=malloc(64);free(p);free(p);return 0;}\n",
            None,
            "double free detected in tcache 2",
        ),
        (
            "double-free-fastbin",
            "#include <stdlib.h>\nint main(void){void*p=malloc(64);free(p);free(p);return 0;}\n",
            Some("glibc.malloc.tcache_count=0"),
            "double free or corruption (fasttop)",
        ),
        (
            // A misaligned pointer into a live chunk takes the deterministic
            // "free(): invalid pointer" path. A stack address does not: whether it looks
            // mmapped depends on where ASLR put the stack, so the diagnostic itself varies
            // between native and traced runs for reasons that have nothing to do with the
            // contract.
            "misaligned-free",
            "#include <stdlib.h>\nint main(void){void*p=malloc(64);free((char*)p+8);return 0;}\n",
            None,
            "invalid pointer",
        ),
    ];
    for (name, source, tunables, diagnostic) in cases {
        let source_path = temporary.path().join(format!("{name}.c"));
        fs::write(&source_path, source).unwrap();
        let binary = temporary.path().join(name);
        let compiled = Command::new("cc")
            .args(["-O0", "-g", "-w"])
            .arg(&source_path)
            .arg("-o")
            .arg(&binary)
            .status()
            .unwrap();
        assert!(compiled.success(), "{name} fixture compilation failed");
        let mut native_command = Command::new(&binary);
        native_command.env_remove("GLIBC_TUNABLES");
        if let Some(tunables) = tunables {
            native_command.env("GLIBC_TUNABLES", tunables);
        }
        let native = native_command.output().unwrap();
        assert!(!native.status.success(), "{name} must abort natively");
        let native_text = String::from_utf8_lossy(&native.stderr).into_owned();
        assert!(native_text.contains(diagnostic), "{name}: {native_text}");

        let cache = temporary.path().join(format!("cache-{name}"));
        let mut traced_command = tracejit_command();
        traced_command
            .args([
                "run",
                "--json",
                "--contract",
                "allocator-entropy-v1",
                "--",
                binary.to_str().unwrap(),
            ])
            .env("TRACEJIT_CACHE_DIR", &cache)
            .env_remove("GLIBC_TUNABLES");
        if let Some(tunables) = tunables {
            traced_command.env("GLIBC_TUNABLES", tunables);
        }
        let output = traced_command.output().unwrap();
        let report: Value = serde_json::from_slice(&output.stdout).unwrap();
        let stderr: Vec<u8> = report["stderr_bytes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|byte| byte.as_u64().unwrap() as u8)
            .collect();
        let traced_text = String::from_utf8_lossy(&stderr).into_owned();
        assert_eq!(
            traced_text, native_text,
            "{name}: the contract changed the allocator's diagnostic"
        );
        // glibc calls abort(), so the traced exit status is SIGABRT's 134 in both arms.
        assert_eq!(report["exit_code"], 134, "{name}: {report}");
        // A fixed key is not a secret, but it stays in allocator state: no diagnostic may print it.
        assert!(!traced_text.contains("9e3779b9"), "{name}: {traced_text}");
        assert!(!traced_text.contains("7f4a7c15"), "{name}: {traced_text}");
    }
    eprintln!("RESULT allocator-diagnostics PASS");
}

/// A shared library that issues the *same* request from its own constructor is not the audited
/// runtime: admission is the audited build's call site, not the shape of the request.
#[test]
fn allocator_contract_refuses_an_unaudited_library_probe() {
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let source = temporary.path().join("probe.c");
    fs::write(
        &source,
        "#include <sys/random.h>\n\
         #include <stdint.h>\n\
         static uint64_t probe_key;\n\
         __attribute__((constructor)) static void probe_init(void) {\n\
           (void)getrandom(&probe_key, 8, GRND_NONBLOCK);\n\
         }\n",
    )
    .unwrap();
    let library = temporary.path().join("probe.so");
    let compiled = Command::new("cc")
        .args(["-shared", "-fPIC", "-O2", "-w"])
        .arg(&source)
        .arg("-o")
        .arg(&library)
        .status()
        .unwrap();
    assert!(compiled.success(), "probe library compilation failed");
    let build_id = tracejit_effects::elf_build_id(&library).expect("probe library build id");
    assert!(
        tracejit_effects::allocator_entropy_profile(&build_id).is_none(),
        "the unaudited library must not be in the audited table"
    );

    let root = temporary.path().to_str().unwrap();
    let expected = Command::new(&binary)
        .args(["read_to_stdout", root])
        .output()
        .unwrap()
        .stdout;
    let cache = temporary.path().join("cache");
    let mut command = tracejit_command();
    let report: Value = serde_json::from_slice(
        &command
            .args([
                "run",
                "--json",
                "--contract",
                "allocator-entropy-v1",
                "--",
                binary.to_str().unwrap(),
                "read_to_stdout",
                root,
            ])
            .env("TRACEJIT_CACHE_DIR", &cache)
            .env("LD_PRELOAD", &library)
            .output()
            .unwrap()
            .stdout,
    )
    .unwrap();
    assert_eq!(
        report["classification"], "Nondeterministic",
        "an unaudited library's probe must stay an ordinary entropy read: {report}"
    );
    assert_ne!(report["cache_decision"], "Reused", "{report}");
    assert_eq!(stdout_bytes_of(&report), expected);
    eprintln!("RESULT allocator-unaudited-library PASS");
}

/// Every traced process initialises its own copy of the key. Four children started concurrently
/// must each be admitted, and the replay must reproduce every output file.
#[test]
fn allocator_contract_handles_concurrent_initialization() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT allocator_contract_handles_concurrent_initialization SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    let source = temporary.path().join("concurrent.c");
    fs::write(
        &source,
        r#"#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/wait.h>
#include <fcntl.h>
int main(int argc, char **argv) {
  if (argc > 1) {
    void *p = malloc(4096);
    memset(p, 0x41, 4096);
    free(p);
    int fd = open(argv[1], O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 1;
    if (write(fd, "child\n", 6) != 6 || close(fd) != 0) return 2;
    return 0;
  }
  char name[32];
  for (int i = 0; i < 4; i++) {
    pid_t pid = fork();
    if (pid == 0) {
      snprintf(name, sizeof name, "out%d.txt", i);
      execl(argv[0], argv[0], name, (char *)NULL);
      _exit(127);
    }
  }
  while (waitpid(-1, NULL, 0) > 0) { }
  return 0;
}
"#,
    )
    .unwrap();
    let binary = temporary.path().join("concurrent");
    let compiled = Command::new("cc")
        .args(["-O1", "-w"])
        .arg(&source)
        .arg("-o")
        .arg(&binary)
        .status()
        .unwrap();
    assert!(compiled.success(), "concurrency fixture compilation failed");
    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--json",
        "--contract",
        "allocator-entropy-v1",
        "--",
        binary.to_str().unwrap(),
    ];
    let first: Value =
        serde_json::from_slice(&invoke_in_workdir(&cache, temporary.path(), &args).stdout).unwrap();
    assert_eq!(first["exit_code"], 0, "{first}");
    for index in 0..4 {
        let path = temporary.path().join(format!("out{index}.txt"));
        assert_eq!(fs::read_to_string(&path).unwrap(), "child\n", "{path:?}");
        fs::remove_file(&path).unwrap();
    }
    let audited = runtime_libc_build_id()
        .filter(|build_id| tracejit_effects::allocator_entropy_profile(build_id).is_some())
        .is_some();
    if audited {
        assert_eq!(first["classification"], "Guarded", "{first}");
    }
    let second: Value =
        serde_json::from_slice(&invoke_in_workdir(&cache, temporary.path(), &args).stdout).unwrap();
    if audited {
        assert_eq!(second["cache_decision"], "Reused", "{second}");
    }
    for index in 0..4 {
        let path = temporary.path().join(format!("out{index}.txt"));
        assert_eq!(fs::read_to_string(&path).unwrap(), "child\n", "{path:?}");
    }
    eprintln!("RESULT allocator-concurrent-init PASS");
}

/// Ordinary allocation, free, realloc and calloc cycles behave identically under the contract:
/// the fixed key changes the `key` word of freed chunks only, and `tcache_get_n` zeroes it before
/// the program sees the chunk. The fixture prints a digest of bytes it wrote itself.
#[test]
fn allocator_contract_leaves_valid_allocation_cycles_unchanged() {
    let temporary = tempfile::tempdir().unwrap();
    let source = temporary.path().join("churn.c");
    fs::write(
        &source,
        r#"#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <unistd.h>
static uint64_t step(uint64_t a, const unsigned char *p, size_t n) {
  for (size_t i = 0; i < n; i++) { a ^= p[i]; a *= 1099511628211ULL; }
  return a;
}
int main(void) {
  enum { S = 64 };
  void *p[S]; uint64_t a = 1469598103934665603ULL;
  for (int i = 0; i < S; i++) { size_t n = (size_t)(i * 37 + 8); p[i] = malloc(n); memset(p[i], i + 1, n); a = step(a, p[i], n); }
  for (int i = 0; i < S; i += 2) { free(p[i]); p[i] = NULL; }
  for (int i = 0; i < S; i += 2) { size_t n = (size_t)(i * 53 + 16); p[i] = malloc(n); memset(p[i], 0x5a, n); a = step(a, p[i], n); }
  for (int i = 1; i < S; i += 2) { size_t n = (size_t)(i * 11 + 32); p[i] = realloc(p[i], n); memset(p[i], 0x33, n); a = step(a, p[i], n); }
  for (int i = 0; i < S; i++) free(p[i]);
  void *c = calloc(128, 8);
  for (int i = 0; i < 1024; i++) if (((unsigned char *)c)[i]) { printf("calloc not zero\\n"); return 1; }
  free(c);
  char digest[32];
  int n = snprintf(digest, sizeof digest, "%016llx\\n", (unsigned long long)a);
  if (n < 0 || (size_t)n >= sizeof digest || write(STDOUT_FILENO, digest, (size_t)n) != n) return 2;
  return 0;
}
"#,
    )
    .unwrap();
    let binary = temporary.path().join("churn");
    let compiled = Command::new("cc")
        .args(["-O1", "-w"])
        .arg(&source)
        .arg("-o")
        .arg(&binary)
        .status()
        .unwrap();
    assert!(compiled.success(), "churn fixture compilation failed");
    let native = Command::new(&binary).output().unwrap();
    assert!(native.status.success());

    let cache = temporary.path().join("cache");
    let args = [
        "run",
        "--json",
        "--contract",
        "allocator-entropy-v1",
        "--",
        binary.to_str().unwrap(),
    ];
    let first: Value = serde_json::from_slice(&invoke(&cache, &args, None).stdout).unwrap();
    assert_eq!(stdout_bytes_of(&first), native.stdout);
    let second: Value = serde_json::from_slice(&invoke(&cache, &args, None).stdout).unwrap();
    assert_eq!(stdout_bytes_of(&second), native.stdout);
    if runtime_libc_build_id()
        .filter(|build_id| tracejit_effects::allocator_entropy_profile(build_id).is_some())
        .is_some()
    {
        assert_eq!(second["cache_decision"], "Reused", "{second}");
    }
    eprintln!("RESULT allocator-churn PASS");
}

/// A record made under one controlled contract must not satisfy another one: the contract is part
/// of the cache identity, even when both contracts would answer the same runtime probe.
#[test]
fn allocator_contract_records_do_not_satisfy_another_contract() {
    if !Command::new("sed")
        .arg("--version")
        .output()
        .is_ok_and(|output| output.status.success())
    {
        eprintln!("RESULT allocator-contract-identity SKIP");
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    let input = temporary.path().join("input.txt");
    fs::write(&input, "alpha\nbeta\n").unwrap();
    let input_text = input.to_str().unwrap();
    let expected = Command::new("sed")
        .args(["s/alpha/ALPHA/", input_text])
        .output()
        .unwrap()
        .stdout;
    let cache = temporary.path().join("cache");

    let first = invoke(
        &cache,
        &[
            "run",
            "--json",
            "--contract",
            "allocator-entropy-v1",
            "--",
            "sed",
            "s/alpha/ALPHA/",
            input_text,
        ],
        None,
    );
    let first: Value = serde_json::from_slice(&first.stdout).unwrap();
    assert_eq!(first["contract"], "tracejit.allocator-entropy.v1");

    let other = invoke(
        &cache,
        &[
            "run",
            "--json",
            "--contract",
            "compiler-runtime-v1",
            "--",
            "sed",
            "s/alpha/ALPHA/",
            input_text,
        ],
        None,
    );
    let other: Value = serde_json::from_slice(&other.stdout).unwrap();
    assert_ne!(
        other["cache_decision"], "Reused",
        "a compiler-contract run must not reuse an allocator-contract record: {other}"
    );
    assert_eq!(stdout_bytes_of(&other), expected);
    eprintln!("RESULT allocator-contract-identity PASS");
}

/// Cost-aware admission must run short commands directly and still cache commands that repay.
#[test]
fn auto_admission_skips_short_commands_and_caches_expensive_ones() {
    let _serial = serial_timing_lock();
    let temporary = tempfile::tempdir().unwrap();
    let small = temporary.path().join("small.txt");
    fs::write(&small, "alpha\n".repeat(1000)).unwrap();
    let cache = temporary.path().join("cache");
    let short = [
        "run",
        "--json",
        "--admission",
        "auto",
        "--",
        "wc",
        "-c",
        small.to_str().unwrap(),
    ];
    let first: Value = serde_json::from_slice(&invoke(&cache, &short, None).stdout).unwrap();
    // The first run never pays for a trace: it only measures the direct cost. That is independent
    // of how fast the host is.
    assert_eq!(first["cache_decision"], "Skipped", "{first}");
    // The second run applies the policy to the cost the first run measured
    // (`admission_is_worth_tracing`: a trace must repay twice the hit-cost floor). Assert *that*
    // rule rather than assuming this host can run `wc` inside the break-even window: under default
    // test parallelism on an oversubscribed machine the same command measures 11-25 ms, and then
    // paying for one trace is the correct decision, not a defect. Both branches assert the policy;
    // neither is skipped.
    let measured_direct = first["baseline_runtime_ns"]
        .as_u64()
        .expect("the measuring run must report the direct runtime it sampled");
    let break_even = 2 * tracejit_core::HIT_COST_FLOOR_NS;
    let second: Value = serde_json::from_slice(&invoke(&cache, &short, None).stdout).unwrap();
    if measured_direct < break_even {
        assert_eq!(
            second["cache_decision"], "Skipped",
            "a command measured at {measured_direct} ns cannot repay a trace: {second}"
        );
    } else {
        assert_ne!(
            second["cache_decision"], "Skipped",
            "a command measured at {measured_direct} ns must be traced: {second}"
        );
    }
    assert_eq!(first["stdout_bytes"], second["stdout_bytes"]);
    assert_eq!(first["exit_code"], second["exit_code"]);

    if !Command::new("gzip")
        .arg("--version")
        .output()
        .is_ok_and(|output| output.status.success())
    {
        eprintln!("RESULT auto-admission SKIP gzip");
        return;
    }
    let large = temporary.path().join("large.txt");
    // Large enough that the measured direct run clears the cumulative-benefit threshold even
    // with the 6 ms hit-cost floor; a 13 ms gzip is correctly declined by the Phase 2I policy.
    fs::write(&large, "alpha beta gamma\n".repeat(1_200_000)).unwrap();
    let long = [
        "run",
        "--json",
        "--admission",
        "auto",
        "--",
        "gzip",
        "-9",
        "-c",
        large.to_str().unwrap(),
    ];
    let measured: Value = serde_json::from_slice(&invoke(&cache, &long, None).stdout).unwrap();
    assert_eq!(measured["cache_decision"], "Skipped", "{measured}");
    let traced: Value = serde_json::from_slice(&invoke(&cache, &long, None).stdout).unwrap();
    assert_eq!(traced["cache_decision"], "Executed", "{traced}");
    assert_eq!(traced["classification"], "Guarded", "{traced}");
    let reused: Value = serde_json::from_slice(&invoke(&cache, &long, None).stdout).unwrap();
    assert_eq!(reused["cache_decision"], "Reused", "{reused}");
    assert_eq!(stdout_bytes_of(&reused), stdout_bytes_of(&traced));
    eprintln!("RESULT auto-admission PASS");
}

fn compile_seek_fixture(directory: &Path) -> PathBuf {
    let source =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/stdin_seek.c");
    let binary = directory.join("stdin-seek");
    let status = Command::new("cc")
        .args(["-O2", "-Wall", "-Wextra", "-Werror"])
        .arg(source)
        .arg("-o")
        .arg(&binary)
        .status()
        .expect("C compiler must be available");
    assert!(status.success(), "stdin seek fixture compilation failed");
    binary
}

/// Inherited `stdin` is a shared open file description, not a private cursor: a seek changes a
/// caller-visible position, `pread` does not, and an alias is refused rather than given a second
/// position. Each case checks the bytes, the decision and the final position of the caller's file.
#[test]
fn inherited_stdin_seek_model_reproduces_offsets_and_refuses_unsound_cases() {
    let temporary = tempfile::tempdir().unwrap();
    let binary = compile_seek_fixture(temporary.path());
    let input = temporary.path().join("input.txt");
    fs::write(&input, b"0123456789abcdef").unwrap();

    let direct = |mode: &str, start: u64| -> (Vec<u8>, u64) {
        let mut stdin = fs::File::open(&input).unwrap();
        if start != 0 {
            stdin.seek(SeekFrom::Start(start)).unwrap();
        }
        let duplicate = stdin.try_clone().unwrap();
        let output = Command::new(&binary)
            .arg(mode)
            .stdin(std::process::Stdio::from(duplicate))
            .output()
            .unwrap();
        assert!(output.status.success(), "direct {mode} failed");
        (output.stdout, stdin.stream_position().unwrap())
    };
    let traced = |cache: &Path, mode: &str, start: u64| -> (Value, u64) {
        let mut stdin = fs::File::open(&input).unwrap();
        if start != 0 {
            stdin.seek(SeekFrom::Start(start)).unwrap();
        }
        let duplicate = stdin.try_clone().unwrap();
        // The child's table is swept close-on-exec, so only its stdio reaches TraceJIT and the
        // spawn machinery's own pipes are untouched.
        let mut command = tracejit_command();
        command
            .args([
                "run",
                "--json",
                "--contract",
                "allocator-entropy-v1",
                "--",
                binary.to_str().unwrap(),
                mode,
            ])
            .env("TRACEJIT_CACHE_DIR", cache)
            .stdin(std::process::Stdio::from(duplicate));
        let output = command.output().unwrap();
        assert!(
            output.status.success(),
            "traced {mode} failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );
        let report: Value = serde_json::from_slice(&output.stdout).unwrap();
        (report, stdin.stream_position().unwrap())
    };

    // Seek after read, then read again: final position is 10, not the 14 bytes observed.
    let (expected, expected_position) = direct("read-seek-read", 0);
    assert_eq!(expected_position, 10);
    let cache = temporary.path().join("cache-seek");
    let (first, position) = traced(&cache, "read-seek-read", 0);
    assert_eq!(
        (
            first["classification"].clone(),
            first["cache_decision"].clone()
        ),
        ("Guarded".into(), "Executed".into()),
        "{first}"
    );
    assert_eq!(stdout_bytes_of(&first), expected);
    assert_eq!(
        position, expected_position,
        "first run must leave the caller's offset at the final position"
    );
    let (second, position) = traced(&cache, "read-seek-read", 0);
    assert_eq!(second["cache_decision"], "Reused", "{second}");
    assert_eq!(stdout_bytes_of(&second), expected);
    assert_eq!(
        position, expected_position,
        "reuse must reproduce the seek's final offset"
    );

    // A pure `SEEK_CUR` offset query is the zlib seekability probe; it must not move the offset.
    let (probe_expected, probe_position) = direct("probe", 0);
    let probe_cache = temporary.path().join("cache-probe");
    let (first, position) = traced(&probe_cache, "probe", 0);
    assert_eq!(first["cache_decision"], "Executed", "{first}");
    assert_eq!(stdout_bytes_of(&first), probe_expected);
    assert_eq!(position, probe_position);
    let (second, position) = traced(&probe_cache, "probe", 0);
    assert_eq!(second["cache_decision"], "Reused", "{second}");
    assert_eq!(stdout_bytes_of(&second), probe_expected);
    assert_eq!(position, probe_position);

    // A relative end seek depends on the guarded file size and must be reproduced.
    let (end_expected, end_position) = direct("end-relative", 0);
    let end_cache = temporary.path().join("cache-end");
    assert_eq!(
        traced(&end_cache, "end-relative", 0).0["cache_decision"],
        "Executed"
    );
    let (end_second, end_position_after) = traced(&end_cache, "end-relative", 0);
    assert_eq!(end_second["cache_decision"], "Reused", "{end_second}");
    assert_eq!(stdout_bytes_of(&end_second), end_expected);
    assert_eq!(end_position_after, end_position);

    // `pread` observes bytes without advancing the description; the following read starts at 0.
    let (pread_expected, pread_position) = direct("pread", 0);
    assert_eq!(pread_position, 4);
    let pread_cache = temporary.path().join("cache-pread");
    let (first, position) = traced(&pread_cache, "pread", 0);
    assert_eq!(stdout_bytes_of(&first), pread_expected);
    assert_eq!(
        position, pread_position,
        "pread must not advance the shared offset"
    );
    let (second, position) = traced(&pread_cache, "pread", 0);
    assert_eq!(second["cache_decision"], "Reused", "{second}");
    assert_eq!(stdout_bytes_of(&second), pread_expected);
    assert_eq!(
        position, pread_position,
        "reuse must not add pread's bytes to the offset"
    );

    // A failed seek has no caller-visible offset effect, so it does not have to be replayed.
    let (failed_expected, failed_position) = direct("failed-seek", 0);
    let failed_cache = temporary.path().join("cache-failed");
    assert_eq!(
        traced(&failed_cache, "failed-seek", 0).0["cache_decision"],
        "Executed"
    );
    let (failed_second, position) = traced(&failed_cache, "failed-seek", 0);
    assert_eq!(failed_second["cache_decision"], "Reused", "{failed_second}");
    assert_eq!(stdout_bytes_of(&failed_second), failed_expected);
    assert_eq!(position, failed_position);

    // An alias moves the same description, but the model tracks one position per stream.
    let alias_cache = temporary.path().join("cache-alias");
    let (first, _) = traced(&alias_cache, "alias", 0);
    assert_ne!(first["classification"], "Guarded", "{first}");
    let (second, _) = traced(&alias_cache, "alias", 0);
    assert_ne!(second["cache_decision"], "Reused", "{second}");
    assert!(
        second["reasons"].to_string().contains("alias of stdin"),
        "{second}"
    );

    // Allocation-layout queries are not implied by content.
    let data_cache = temporary.path().join("cache-data");
    let (first, _) = traced(&data_cache, "data", 0);
    assert_ne!(first["classification"], "Guarded", "{first}");
    let (second, _) = traced(&data_cache, "data", 0);
    assert_ne!(second["cache_decision"], "Reused", "{second}");
    assert!(
        second["reasons"].to_string().contains("whence 3"),
        "{second}"
    );

    // A forked child shares the description. Its read cannot be replayed, and its seek must not
    // be dismissed as process-internal: either would desynchronize the caller-visible offset.
    let child_read_cache = temporary.path().join("cache-child-read");
    let (first, _) = traced(&child_read_cache, "child-read", 0);
    assert_ne!(first["classification"], "Guarded", "{first}");
    let (second, _) = traced(&child_read_cache, "child-read", 0);
    assert_ne!(second["cache_decision"], "Reused", "{second}");
    assert!(
        second["reasons"].to_string().contains("descriptor 0"),
        "{second}"
    );

    let child_seek_cache = temporary.path().join("cache-child-seek");
    let (first, _) = traced(&child_seek_cache, "child-seek", 0);
    assert_ne!(first["classification"], "Guarded", "{first}");
    let (second, _) = traced(&child_seek_cache, "child-seek", 0);
    assert_ne!(second["cache_decision"], "Reused", "{second}");
    assert!(
        second["reasons"].to_string().contains("not modelled"),
        "{second}"
    );

    // An alias inherited across exec (fd 3 duplicated from fd 0 by the caller) is an unmodelled
    // inherited descriptor. It is refused before the program runs, so neither the alias's seek nor
    // the caller-visible shared offset can be replayed.
    let alias_input = fs::File::open(&input).unwrap();
    let mut shell = Command::new("sh");
    shell
        .args([
            "-c",
            "exec 3<&0; exec \"$1\" run --json --contract allocator-entropy-v1 -- \"$2\" alias-fd3",
            "sh",
            tracejit().to_str().unwrap(),
            binary.to_str().unwrap(),
        ])
        .env(
            "TRACEJIT_CACHE_DIR",
            temporary.path().join("cache-inherited-alias"),
        )
        .stdin(std::process::Stdio::from(alias_input));
    // Only the alias this case creates is inherited: the sweep leaves fd 3 alone because the shell
    // installs it after `pre_exec` runs.
    without_inherited_descriptors(&mut shell);
    let inherited = shell.output().unwrap();
    assert!(
        inherited.status.success(),
        "traced inherited alias failed: {}",
        String::from_utf8_lossy(&inherited.stderr)
    );
    let report: Value = serde_json::from_slice(&inherited.stdout).unwrap();
    assert_ne!(report["classification"], "Guarded", "{report}");
    assert!(
        report["decision_reason"]
            .as_str()
            .unwrap_or_default()
            .contains("inherited descriptor 3"),
        "{report}"
    );

    // A different initial position must not reuse a record that started at zero.
    let offset_cache = temporary.path().join("cache-offset");
    assert_eq!(
        traced(&offset_cache, "read-seek-read", 0).0["cache_decision"],
        "Executed"
    );
    let (shifted_expected, shifted_position) = direct("read-seek-read", 2);
    let (shifted, position) = traced(&offset_cache, "read-seek-read", 2);
    assert_ne!(shifted["cache_decision"], "Reused", "{shifted}");
    assert_eq!(stdout_bytes_of(&shifted), shifted_expected);
    assert_eq!(position, shifted_position);

    // The content hash still invalidates a seek-using command.
    fs::write(&input, b"ABCDEFGHIJKLMNOP").unwrap();
    let (changed_expected, changed_position) = direct("read-seek-read", 0);
    let (changed, position) = traced(&offset_cache, "read-seek-read", 0);
    assert_ne!(changed["cache_decision"], "Reused", "{changed}");
    assert_eq!(stdout_bytes_of(&changed), changed_expected);
    assert_eq!(position, changed_position);

    eprintln!("RESULT inherited-stdin-seek PASS");
}

/// A vfork child can reach its first ptrace stop before the kernel reports the parent's
/// `PTRACE_EVENT_VFORK`. The tracer must reconcile that child from `/proc` and register it
/// idempotently, otherwise `make -j4` (which uses vfork) fails with a missing process state and the
/// traced command returns an error where the direct command succeeds.
#[test]
fn vfork_exec_children_are_registered_before_their_first_stop() {
    let temporary = tempfile::tempdir().unwrap();
    let source =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/spawn_storm.c");
    let binary = temporary.path().join("spawn-storm");
    let status = Command::new("cc")
        .args(["-O2", "-Wall", "-Wextra", "-Werror", "-pthread"])
        .arg(&source)
        .arg("-o")
        .arg(&binary)
        .status()
        .expect("C compiler must be available");
    assert!(status.success(), "spawn storm fixture compilation failed");
    let direct = Command::new(&binary)
        .args(["/bin/true", "40", "4"])
        .output()
        .unwrap();
    assert!(direct.status.success(), "the direct storm failed");
    let traced = invoke(
        &temporary.path().join("cache"),
        &[
            "run",
            "--json",
            "--",
            binary.to_str().unwrap(),
            "/bin/true",
            "40",
            "4",
        ],
        None,
    );
    assert!(
        traced.status.success(),
        "traced vfork storm failed: {}",
        String::from_utf8_lossy(&traced.stderr)
    );
    let report: Value = serde_json::from_slice(&traced.stdout).unwrap();
    assert_eq!(stdout_bytes_of(&report), direct.stdout);
    assert_eq!(traced.status.code(), direct.status.code());
    eprintln!("RESULT vfork-registration PASS");
}

/// A vfork child whose only action is `_exit(0)` can be reaped before the parent's vfork event is
/// processed. The event must not install state for an already-dead pid, which would wait forever
/// for a status that cannot arrive. `timeout` makes that stall a failure instead of a hung test.
#[test]
fn vfork_children_that_exit_without_exec_do_not_stall() {
    if !Command::new("timeout")
        .arg("--version")
        .output()
        .is_ok_and(|output| output.status.success())
    {
        eprintln!("RESULT vfork-exit SKIP timeout absent");
        return;
    }
    let temporary = tempfile::tempdir().unwrap();
    let source =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/spawn_storm.c");
    let binary = temporary.path().join("spawn-storm");
    let status = Command::new("cc")
        .args(["-O2", "-Wall", "-Wextra", "-Werror", "-pthread"])
        .arg(&source)
        .arg("-o")
        .arg(&binary)
        .status()
        .expect("C compiler must be available");
    assert!(status.success(), "spawn storm fixture compilation failed");
    let direct = Command::new(&binary)
        .args(["exit-without-exec", "40", "4"])
        .output()
        .unwrap();
    assert!(direct.status.success());
    let mut guarded = Command::new("timeout");
    guarded
        .args([
            "60",
            tracejit().to_str().unwrap(),
            "run",
            "--json",
            "--",
            binary.to_str().unwrap(),
            "exit-without-exec",
            "40",
            "4",
        ])
        .env("TRACEJIT_CACHE_DIR", temporary.path().join("cache"));
    without_inherited_descriptors(&mut guarded);
    let traced = guarded.output().unwrap();
    assert!(
        traced.status.success(),
        "traced exit-without-exec storm failed or stalled: {}",
        String::from_utf8_lossy(&traced.stderr)
    );
    let report: Value = serde_json::from_slice(&traced.stdout).unwrap();
    assert_eq!(stdout_bytes_of(&report), direct.stdout);
    eprintln!("RESULT vfork-exit PASS");
}

/// Phase K2: CLI-only independent Obs oracle (no product crate validation imports).
#[test]
fn phase_k2_independent_obs_oracle_seed7() {
    let script = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../benchmarks/oracle/independent_obs.py");
    let output_dir = tempfile::tempdir().unwrap();
    let status = Command::new("python3")
        .arg(&script)
        .args(["--seed", "7", "--output"])
        .arg(output_dir.path())
        .env(
            "PATH",
            format!(
                "{}:{}",
                tracejit().parent().unwrap().display(),
                std::env::var("PATH").unwrap_or_default()
            ),
        )
        .status()
        .expect("python3 must be available");
    assert!(
        status.success(),
        "independent Obs oracle reported incorrect_hit or regress_eligible"
    );
    eprintln!("RESULT phase-k2-oracle PASS");
}

/// No contract may absorb an application's own `getrandom(8, GRND_NONBLOCK)`.
///
/// Phase AB established that the intermittent gcc refusal is glibc's `__gen_tempname` draw: the
/// syscall writes eight bytes into a **stack** buffer, which become characters of a temporary
/// *filename*. That is not the runtime's allocator key, so it is not admitted by the
/// allocator-entropy profile; the stable fix is to make the draw unreachable, not to admit it.
///
/// This test pins the boundary against that change. The fixture issues the exact admitted request
/// shape (eight bytes, `GRND_NONBLOCK`) from its own code into a stack buffer and prints nothing,
/// so no observable output can justify the classification. Under both contracts it must still be
/// `Nondeterministic`, must never become eligible, and a second identical run must not reuse.
#[test]
fn application_stack_entropy_is_never_admitted_by_a_contract() {
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    for contract in ["allocator-entropy-v1", "compiler-runtime-v1"] {
        let args = [
            "run",
            "--json",
            "--contract",
            contract,
            "--",
            binary.to_str().unwrap(),
            "getrandom_nonblock_stack",
            temporary.path().to_str().unwrap(),
        ];
        let first = invoke(&cache, &args, None);
        let first: Value = serde_json::from_slice(&first.stdout).unwrap();
        assert_eq!(
            first["classification"], "Nondeterministic",
            "a stack-buffer getrandom(8, GRND_NONBLOCK) must not be admitted under {contract}: {first}"
        );
        assert_eq!(first["eligible_for_reuse"], false, "{first}");
        assert_eq!(first["exit_code"], 0, "{first}");
        let second = invoke(&cache, &args, None);
        let second: Value = serde_json::from_slice(&second.stdout).unwrap();
        assert_ne!(second["cache_decision"], "Reused", "{second}");
        assert_ne!(second["kind"], "Reused", "{second}");
    }
    eprintln!("RESULT application-stack-entropy PASS");
}

/// Revision 3, B1: a successful creation and a failed existing-file open are different executions.
///
/// The recorded run created `output.txt` on an absent name and then made it read-only, so the
/// artifact's mode is `0444`. On the warm run the destination exists with exactly that metadata,
/// which is the state the creation produced. Admitting it would restore an output while a repeat
/// `O_WRONLY|O_CREAT|O_TRUNC` fails with `EACCES`; the guard must refuse and the native outcome
/// (exit 3, unchanged file) must be preserved.
#[test]
fn a_created_output_the_recorded_open_could_not_write_is_not_reused() {
    if !output_filesystem_is_verifiable() {
        eprintln!("RESULT a_created_output_the_recorded_open_could_not_write_is_not_reused SKIP: this host cannot verify an output filesystem identity");
        return;
    }
    use std::os::unix::fs::PermissionsExt;
    let temporary = tempfile::tempdir().unwrap();
    workspace(temporary.path());
    let binary = compile_fixture(temporary.path());
    let cache = temporary.path().join("cache");
    let output = temporary.path().join("output.txt");
    let args = [
        "run",
        "--json",
        "--",
        binary.to_str().unwrap(),
        "create_then_readonly",
        temporary.path().to_str().unwrap(),
    ];
    let cold = invoke(&cache, &args, None);
    assert!(
        cold.status.success(),
        "{}",
        String::from_utf8_lossy(&cold.stderr)
    );
    let cold: Value = serde_json::from_slice(&cold.stdout).unwrap();
    assert_eq!(cold["classification"], "Guarded", "{cold}");
    assert_eq!(cold["exit_code"], 0, "{cold}");
    assert_eq!(fs::read(&output).unwrap(), b"readonly\n");
    assert_eq!(
        fs::metadata(&output).unwrap().permissions().mode() & 0o7777,
        0o444,
        "{cold}"
    );

    let warm = invoke(&cache, &args, None);
    let report: Value = serde_json::from_slice(&warm.stdout).unwrap();
    assert_ne!(
        report["kind"], "Reused",
        "a destination the recorded open could not write must not be served: {report}"
    );
    assert_ne!(report["cache_decision"], "Reused", "{report}");
    assert_eq!(
        report["exit_code"], 3,
        "the native failed-open outcome must be preserved: {report}"
    );
    assert_eq!(fs::read(&output).unwrap(), b"readonly\n");
    assert_eq!(
        fs::metadata(&output).unwrap().permissions().mode() & 0o7777,
        0o444
    );
    eprintln!("RESULT create-then-readonly PASS");
}

// --- TJ-RESTORE-001: the opt-in restore elision -------------------------------------------- #

/// An allocation-free file-to-file copy: no `getrandom`, no `malloc`, no clock read.
const ELISION_WORKLOAD: &str = r#"
#include <fcntl.h>
#include <unistd.h>

int main(int argc, char **argv) {
  char buffer[4096];
  if (argc != 3) return 2;
  int source = open(argv[1], O_RDONLY);
  if (source < 0) return 3;
  ssize_t read_once = read(source, buffer, sizeof buffer);
  if (close(source) != 0) return 4;
  if (read_once <= 0) return 5;
  int output = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0644);
  if (output < 0) return 6;
  for (int block = 0; block < 64; block++) {
    if (write(output, buffer, (size_t)read_once) != read_once) return 7;
  }
  if (close(output) != 0) return 8;
  return 0;
}
"#;

/// One invocation, returning its `--json` report.
///
/// `phase` is the same path on every call on purpose: `TRACEJIT_PHASE_TIMING_PATH` is part of the
/// recorded environment, so a varying value would change the cache identity between runs.
fn elision_session(
    extra: &[&str],
    work: &Path,
    cache: &Path,
    binary: &Path,
    output: &Path,
    phase: &Path,
) -> Value {
    let mut command = tracejit_command();
    command
        .args(["run", "--json", "--admission", "always"])
        .args(extra)
        .arg("--")
        .arg(binary)
        .arg("input.bin")
        .arg(output)
        .current_dir(work)
        .env("TRACEJIT_CACHE_DIR", cache)
        // The phase block is emitted only under this opt-in. Both variables are read by the
        // supervisor, and both are set for every run of the session, so they are the same part of
        // the identity in every arm below.
        .env("TRACEJIT_PHASE_TIMING", "1")
        .env("TRACEJIT_PHASE_TIMING_PATH", phase)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        .stdin(Stdio::null());
    let result = command.output().unwrap();
    assert!(
        result.status.success(),
        "tracejit failed: {}\n{}",
        String::from_utf8_lossy(&result.stdout),
        String::from_utf8_lossy(&result.stderr)
    );
    serde_json::from_slice(&result.stdout).unwrap()
}

/// The per-output counters live in the phase file: `--json` is a fixed subset and carries no
/// `phases` block. Only a hit writes one.
fn session_phases(phase: &Path) -> Value {
    serde_json::from_slice(&fs::read(phase).unwrap()).unwrap()
}

fn inode_of(path: &Path) -> u64 {
    use std::os::unix::fs::MetadataExt;
    fs::symlink_metadata(path).unwrap().ino()
}

/// The flag is opt-in: off, an identical destination is rewritten as before; on, it is skipped and
/// the workspace keeps the very inode the guard pass validated.
#[test]
fn the_restore_elision_is_opt_in_and_skips_only_an_identical_destination() {
    let directory = tempfile::Builder::new()
        .prefix("tj-restore-001-")
        .tempdir_in(env!("CARGO_TARGET_TMPDIR"))
        .unwrap();
    let source = directory.path().join("workload.c");
    fs::write(&source, ELISION_WORKLOAD).unwrap();
    let binary = directory.path().join("workload");
    let status = Command::new("cc")
        .args(["-O2", "-Wall", "-Wextra", "-Werror"])
        .arg(&source)
        .arg("-o")
        .arg(&binary)
        .status()
        .expect("C compiler must be available");
    assert!(status.success(), "workload compilation failed");
    let work = directory.path().join("work");
    fs::create_dir(&work).unwrap();
    // Exactly one `buffer` in the workload, so the output is 64 x 4096 bytes.
    fs::write(work.join("input.bin"), vec![b'x'; 4096]).unwrap();
    let cache = directory.path().join("cache");
    let output = work.join("output.bin");
    if !output_filesystem_is_verifiable_for(&work) {
        eprintln!("RESULT restore-elision SKIP: the output filesystem is not verifiable here");
        return;
    }

    let phase = directory.path().join("phases.json");
    let cold = elision_session(&[], &work, &cache, &binary, &output, &phase);
    assert_eq!(cold["kind"], "Executed", "{cold}");
    let bytes = fs::read(&output).unwrap();
    assert_eq!(bytes.len(), 4096 * 64);

    // Flag off: a hit rewrites the destination (the default, unchanged behaviour).
    let before = inode_of(&output);
    let reused = elision_session(&[], &work, &cache, &binary, &output, &phase);
    assert_eq!(reused["kind"], "Reused", "{reused}");
    let reused_phases = session_phases(&phase);
    assert_ne!(
        inode_of(&output),
        before,
        "the default path must materialize a new inode"
    );
    assert_eq!(fs::read(&output).unwrap(), bytes);
    assert_eq!(
        reused_phases["elided_outputs"], 0,
        "the default path elides nothing: {reused_phases}"
    );

    // Flag on: the destination already holds the recorded post-state, so it is left in place.
    let before = inode_of(&output);
    let elided = elision_session(
        &["--elide-identical-restore"],
        &work,
        &cache,
        &binary,
        &output,
        &phase,
    );
    assert_eq!(elided["kind"], "Reused", "{elided}");
    let elided_phases = session_phases(&phase);
    assert_eq!(
        inode_of(&output),
        before,
        "an identical destination must not be replaced"
    );
    assert_eq!(fs::read(&output).unwrap(), bytes);
    assert_eq!(
        elided_phases["elided_outputs"], 1,
        "the identical destination must be elided: {elided_phases}"
    );

    eprintln!("RESULT restore-elision PASS");
}

/// [`output_filesystem_is_verifiable`], for a directory chosen by the caller.
fn output_filesystem_is_verifiable_for(path: &Path) -> bool {
    tracejit_guards::filesystem_identity(path)
        .map(|identity| {
            tracejit_guards::supported_filesystem(&identity)
                && identity.idmap == tracejit_effects::MountIdMapping::Absent
        })
        .unwrap_or(false)
}
