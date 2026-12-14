#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
//! Adaptive admission (`--admission adaptive`) is opt-in, economic, and output-preserving.
//!
//! The rule decides only whether to pay for a trace. These tests pin three properties:
//!
//! * the default policy is unchanged: without the flag nothing is traced;
//! * a cheap command is refused (its predicted hit is dearer than running it) and every
//!   invocation still produces exactly the native bytes;
//! * an expensive repeated command is admitted, then reused, and its stdout, stderr, exit status
//!   and output file are byte-identical to direct execution;
//! * the restored output file itself is byte-identical, with the same mode, and the restored
//!   stderr is identical, on a hit that has to restore both.
//!
//! A host that cannot verify an output's filesystem identity never admits an output-file record
//! (the guard refuses it, which is the fail-closed contract), so the five output-file tests report
//! `RESULT <test> SKIP` there. The stdout-only tests run on such a host unchanged.

use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

mod support;

/// `(hits, pending)` for the whole cache, read from the database another process wrote.
///
/// A test that talks about "the record was served" must read the counter the cache keeps, not
/// only the report of the invocation that asked. The connection is read-only so it cannot change
/// what it measures.
fn admission_counts(cache: &Path) -> (i64, i64) {
    let connection = rusqlite::Connection::open_with_flags(
        cache.join("db.sqlite3"),
        rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
    )
    .expect("open cache database");
    let hits: i64 = connection
        .query_row("SELECT COALESCE(SUM(hits), 0) FROM admission", [], |row| {
            row.get(0)
        })
        .expect("read hits");
    let pending: i64 = connection
        .query_row("SELECT COUNT(*) FROM admission_pending", [], |row| {
            row.get(0)
        })
        .expect("read pending evaluations");
    (hits, pending)
}

/// Writes an abandonment stamp without a CLI path, so a policy can be tested against it.
fn stamp_abandonment(cache: &Path) {
    let connection = rusqlite::Connection::open(cache.join("db.sqlite3")).expect("open database");
    let lookup_key: String = connection
        .query_row("SELECT lookup_key FROM executions LIMIT 1", [], |row| {
            row.get(0)
        })
        .expect("a recorded execution");
    connection
        .execute(
            "INSERT INTO admission
                 (lookup_key, direct_ns, hit_ns, cold_ns, hits, skips, deopts,
                  abandoned_unix_ms, updated_unix_ms)
             VALUES (?1, 0, 0, 0, 0, 0, 0, 1, '1')
             ON CONFLICT(lookup_key) DO UPDATE SET abandoned_unix_ms = 1",
            [&lookup_key],
        )
        .expect("stamp the record");
}

const SOURCE: &str = r#"
#include <fcntl.h>
#include <unistd.h>

static const char digits[] = "0123456789abcdef";

/* Allocation-free on purpose: on glibc 2.39 the malloc path reads getrandom, which makes a
 * program Nondeterministic and therefore ineligible for reuse. */
int main(void) {
    unsigned long long x = 1469598103934665603ULL;
    for (unsigned long long i = 0; i < 800000000ULL; i++) {
        x = x * 1099511628211ULL;
        __asm__ volatile("" : "+r"(x));
    }
    char out[17];
    for (int i = 15; i >= 0; i--) {
        out[i] = digits[x & 0xf];
        x >>= 4;
    }
    out[16] = '\n';
    if (write(1, out, 17) != 17) {
        return 3;
    }
    return 0;
}
"#;

fn tracejit() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

/// A scratch directory on the workspace filesystem. `std::env::temp_dir()` is often an overlayfs,
/// which the output-filesystem allowlist refuses, so a test that needs a recorded output file must
/// keep its workspace where TraceJIT can restore to it.
fn scratch_on_workspace(name: &str) -> PathBuf {
    let path = PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join(format!(
        "tracejit-adaptive-{name}-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .expect("clock")
            .as_nanos()
    ));
    fs::create_dir_all(&path).expect("scratch dir");
    path
}

fn scratch(name: &str) -> PathBuf {
    let path = std::env::temp_dir().join(format!(
        "tracejit-adaptive-{name}-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .expect("clock")
            .as_nanos()
    ));
    fs::create_dir_all(&path).expect("scratch dir");
    path
}

fn run_report(cache: &Path, directory: &Path, policy: Option<&str>) -> Value {
    let mut command = Command::new(tracejit());
    command.current_dir(directory).args(["run", "--json"]);
    if let Some(policy) = policy {
        command.args(["--admission", policy]);
    }
    command.args(["--", "/bin/true"]);
    let output = support::isolated(command)
        .env("TRACEJIT_CACHE_DIR", cache)
        .stdin(Stdio::null())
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
fn the_default_policy_is_unchanged() {
    let cache = scratch("default");
    let report = run_report(&cache, &cache, None);
    assert_eq!(report["cache_decision"], "Skipped", "{report}");
    assert_eq!(report["kind"], "Executed", "{report}");
}

#[test]
fn a_cheap_command_is_refused_and_still_runs_natively() {
    let cache = scratch("cheap");
    let first = run_report(&cache, &cache, Some("adaptive"));
    let second = run_report(&cache, &cache, Some("adaptive"));
    for report in [&first, &second] {
        assert_eq!(report["cache_decision"], "Skipped", "{report}");
        let reason = report["decision_reason"].as_str().unwrap_or_default();
        assert!(
            reason.contains("adaptive admission refused"),
            "expected a stated refusal, got {reason:?}"
        );
        // Which cost gate refuses this command depends on what the host measured. With no sample
        // the rule refuses at G1. With a sample, `/bin/true` is normally refused at G2, because a
        // hit cannot be cheaper than a run this short. On a loaded host the measured run can pass
        // the 0.919 ms hit minimum, and the refusal is then G5: the trace cannot repay itself
        // within ten reuses. All three are refusals by this rule; the property under test is that
        // the command runs natively and no trace is bought, not which gate said so. The old
        // assertion accepted only G1/G2 and failed 2 of 5 file runs at `cf41fe4` (B21). The floor
        // is not widened: a measured run below it is still refused at G2.
        assert!(
            ["G1", "G2", "G5"].iter().any(|gate| reason.contains(gate)),
            "unexpected gate in {reason:?}"
        );
    }
}

#[test]
fn an_expensive_repeated_command_is_admitted_then_reused_with_identical_output() {
    let directory = scratch("expensive");
    fs::write(directory.join("main.c"), SOURCE).expect("write source");
    let compiled = Command::new("cc")
        .current_dir(&directory)
        .args(["-O2", "-o", "spin", "main.c"])
        .status()
        .expect("cc runs");
    assert!(compiled.success(), "cc failed");

    let native = Command::new("./spin")
        .current_dir(&directory)
        .stdin(Stdio::null())
        .output()
        .expect("native run");
    assert!(native.status.success());
    assert!(!native.stdout.is_empty());

    let cache = scratch("expensive-cache");
    let mut reports = Vec::new();
    for _ in 0..3 {
        let output = support::isolated(Command::new(tracejit()))
            .current_dir(&directory)
            .args(["run", "--json", "--admission", "adaptive", "--", "./spin"])
            .env("TRACEJIT_CACHE_DIR", &cache)
            .stdin(Stdio::null())
            .output()
            .expect("tracejit runs");
        assert!(
            output.status.success(),
            "tracejit failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );
        reports.push(serde_json::from_slice::<Value>(&output.stdout).expect("JSON report"));
    }

    assert_eq!(reports[0]["cache_decision"], "Skipped", "{}", reports[0]);
    // The rule admitted the second invocation, so it was traced and recorded rather than run
    // directly. The trace report explains the missing record, not the admission decision.
    assert_eq!(reports[1]["cache_decision"], "Executed", "{}", reports[1]);
    assert_eq!(reports[2]["cache_decision"], "Reused", "{}", reports[2]);

    for report in &reports {
        let bytes = report["stdout_bytes"]
            .as_array()
            .expect("stdout bytes")
            .iter()
            .map(|value| value.as_u64().expect("byte") as u8)
            .collect::<Vec<u8>>();
        assert_eq!(bytes, native.stdout, "stdout differs: {report}");
        assert_eq!(
            report["exit_code"],
            native.status.code().unwrap_or(1),
            "exit status differs: {report}"
        );
    }

    let _ = fs::remove_dir_all(&directory);
    let _ = fs::remove_dir_all(&cache);
}

/// B10: a completed native run keeps its result when bookkeeping fails.
///
/// The cache refuses every admission write (`TRACEJIT_TEST_ADMISSION_FAIL`). The policy still
/// refuses this command (it is too short to repay a hit), so it runs natively, and the refusal path
/// writes the cost history. The child's stdout, stderr and exit status must survive that failure,
/// and the failure must be stated on the report and nowhere else.
#[test]
fn an_admission_write_failure_keeps_the_completed_native_result() {
    let directory = scratch("bookkeeping");
    let cache = scratch("bookkeeping-cache");
    let script = directory.join("child.sh");
    fs::write(
        &script,
        "#!/bin/sh\nprintf 'native-output'\nprintf 'native-error\\n' >&2\nexit 7\n",
    )
    .expect("write script");
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&script, fs::Permissions::from_mode(0o755)).expect("chmod");
    }

    let mut reports = Vec::new();
    for _ in 0..2 {
        let output = support::isolated(Command::new(tracejit()))
            .current_dir(&directory)
            .args([
                "run",
                "--json",
                "--admission",
                "adaptive",
                "--",
                "./child.sh",
            ])
            .env("TRACEJIT_CACHE_DIR", &cache)
            .env("TRACEJIT_TEST_ADMISSION_FAIL", "1")
            .stdin(Stdio::null())
            .output()
            .expect("tracejit runs");
        assert_eq!(
            output.status.code(),
            Some(7),
            "the child's exit status must survive: {}",
            String::from_utf8_lossy(&output.stderr)
        );
        let report = serde_json::from_slice::<Value>(&output.stdout).expect("JSON report");
        assert_eq!(report["cache_decision"], "Skipped", "{report}");
        assert_eq!(report["exit_code"], 7, "{report}");
        assert_eq!(
            bytes_of(&report, "stdout_bytes"),
            b"native-output",
            "{report}"
        );
        assert_eq!(
            bytes_of(&report, "stderr_bytes"),
            b"native-error\n",
            "{report}"
        );
        let reason = report["decision_reason"].as_str().unwrap_or_default();
        assert!(
            reason.contains("admission cost history was not recorded"),
            "the bookkeeping failure must be recorded: {reason:?}"
        );
        reports.push(report);
    }
    // The refused write leaves no sample behind, so both invocations are refused at G1. That is the
    // stated consequence: the policy loses its measurement, never the user's result.
    for report in &reports {
        let reason = report["decision_reason"].as_str().unwrap_or_default();
        assert!(reason.contains("G1"), "{reason}");
    }

    let _ = fs::remove_dir_all(&directory);
    let _ = fs::remove_dir_all(&cache);
}

const WRITER_SOURCE: &str = r#"
#include <fcntl.h>
#include <unistd.h>

/* Allocation-free on purpose (the glibc malloc path reads getrandom). Writes a 4 MiB output file,
 * one line to stderr and one to stdout, so a restored hit has to reproduce all three. */
static unsigned char buffer[65536];

int main(void) {
    for (unsigned long long i = 0; i < 60000000ULL; i++) {
        __asm__ volatile("" ::: "memory");
    }
    int fd = open("out.bin", O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) {
        return 2;
    }
    for (int block = 0; block < 64; block++) {
        for (int i = 0; i < 65536; i++) {
            buffer[i] = (unsigned char)(block * 31 + i * 7);
        }
        ssize_t written = 0;
        while (written < 65536) {
            ssize_t count = write(fd, buffer + written, 65536 - written);
            if (count <= 0) {
                return 3;
            }
            written += count;
        }
    }
    if (close(fd) != 0) {
        return 4;
    }
    if (write(2, "writer: 4 MiB written\n", 22) != 22) {
        return 5;
    }
    return write(1, "ok\n", 3) == 3 ? 0 : 6;
}
"#;

fn bytes_of(report: &Value, key: &str) -> Vec<u8> {
    report[key]
        .as_array()
        .unwrap_or_else(|| panic!("missing {key} array in {report}"))
        .iter()
        .map(|value| value.as_u64().expect("byte") as u8)
        .collect()
}

/// Whether this host lets the classifier verify an output's filesystem identity.
///
/// Recorded output reuse needs an allowlisted filesystem type and a readable mount id mapping.
/// A kernel that cannot answer the id-mapping question at all refuses the output, so the record
/// stays `UNKNOWN` and no adaptive hit over an output file can exist. That is the documented
/// fail-closed refusal, not a defect: the question is asked of the directory the test writes to,
/// and a test that asserts such a hit has nothing to assert there.
fn output_filesystem_is_verifiable_for(path: &Path) -> bool {
    tracejit_guards::filesystem_identity(path)
        .map(|identity| {
            tracejit_guards::supported_filesystem(&identity)
                && identity.idmap == tracejit_effects::MountIdMapping::Absent
        })
        .unwrap_or(false)
}

/// Reports SKIP when this host cannot verify the filesystem identity of `path`'s outputs.
fn require_verifiable_output_filesystem(test: &str, path: &Path) -> bool {
    if output_filesystem_is_verifiable_for(path) {
        return true;
    }
    eprintln!("RESULT {test} SKIP: this host cannot verify an output filesystem identity");
    false
}

fn mode_of(path: &Path) -> u32 {
    use std::os::unix::fs::PermissionsExt;
    fs::metadata(path)
        .expect("output metadata")
        .permissions()
        .mode()
        & 0o7777
}

#[test]
fn a_restored_output_file_and_stderr_match_direct_execution() {
    let directory = scratch_on_workspace("restore");
    if !require_verifiable_output_filesystem(
        "a_restored_output_file_and_stderr_match_direct_execution",
        &directory,
    ) {
        return;
    }
    fs::write(directory.join("writer.c"), WRITER_SOURCE).expect("write source");
    let compiled = Command::new("cc")
        .current_dir(&directory)
        .args(["-O2", "-o", "writer", "writer.c"])
        .status()
        .expect("cc runs");
    assert!(compiled.success(), "cc failed");

    // The native run defines what the program produces, and it is the pre-state every hit starts
    // from: the output is removed before each invocation, so the hit has to restore it.
    let native = Command::new("./writer")
        .current_dir(&directory)
        .stdin(Stdio::null())
        .output()
        .expect("native run");
    assert!(native.status.success());
    let expected_bytes = fs::read(directory.join("out.bin")).expect("native output file");
    let expected_mode = mode_of(&directory.join("out.bin"));
    assert_eq!(expected_bytes.len(), 4 * 1024 * 1024);

    let cache = scratch_on_workspace("restore-cache");
    let mut reports = Vec::new();
    for invocation in 0..3 {
        let output_path = directory.join("out.bin");
        if output_path.exists() {
            fs::remove_file(&output_path).expect("remove output before the invocation");
        }
        let output = support::isolated(Command::new(tracejit()))
            .current_dir(&directory)
            .args(["run", "--json", "--admission", "adaptive", "--", "./writer"])
            .env("TRACEJIT_CACHE_DIR", &cache)
            .stdin(Stdio::null())
            .output()
            .expect("tracejit runs");
        assert!(
            output.status.success(),
            "tracejit failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );
        let report = serde_json::from_slice::<Value>(&output.stdout).expect("JSON report");
        assert_eq!(
            fs::read(&output_path).expect("output file after the invocation"),
            expected_bytes,
            "invocation {invocation}: the output file differs from direct execution"
        );
        assert_eq!(
            mode_of(&output_path),
            expected_mode,
            "invocation {invocation}: the output file mode differs from direct execution"
        );
        assert_eq!(
            bytes_of(&report, "stderr_bytes"),
            native.stderr,
            "invocation {invocation}: stderr differs from direct execution"
        );
        assert_eq!(
            bytes_of(&report, "stdout_bytes"),
            native.stdout,
            "invocation {invocation}: stdout differs from direct execution"
        );
        assert_eq!(
            report["exit_code"],
            native.status.code().unwrap_or(1),
            "invocation {invocation}: exit status differs"
        );
        reports.push(report);
    }

    assert_eq!(reports[0]["cache_decision"], "Skipped", "{}", reports[0]);
    assert_eq!(reports[1]["cache_decision"], "Executed", "{}", reports[1]);
    // The third invocation is the restored hit: it restores the 4 MiB file and the stderr line.
    assert_eq!(reports[2]["cache_decision"], "Reused", "{}", reports[2]);

    let _ = fs::remove_dir_all(&directory);
    let _ = fs::remove_dir_all(&cache);
}

/// B22: a refused record write keeps a restored hit.
///
/// The third invocation is the first hit after the trace. It restores the 4 MiB file and the stderr
/// line, and then updates the record's decision; the cache refuses that write
/// (`TRACEJIT_TEST_RECORD_FAIL`). Before revision 4 the hit exited 1 with no output and no report,
/// although the workspace already held the canonical bytes. The result must be reported, and the
/// failure stated on it.
#[test]
fn a_record_write_failure_keeps_the_restored_hit() {
    let directory = scratch_on_workspace("record-fail");
    if !require_verifiable_output_filesystem(
        "a_record_write_failure_keeps_the_restored_hit",
        &directory,
    ) {
        return;
    }
    fs::write(directory.join("writer.c"), WRITER_SOURCE).expect("write source");
    let compiled = Command::new("cc")
        .current_dir(&directory)
        .args(["-O2", "-o", "writer", "writer.c"])
        .status()
        .expect("cc runs");
    assert!(compiled.success(), "cc failed");

    let native = Command::new("./writer")
        .current_dir(&directory)
        .stdin(Stdio::null())
        .output()
        .expect("native run");
    assert!(native.status.success());
    let expected_bytes = fs::read(directory.join("out.bin")).expect("native output file");
    assert_eq!(expected_bytes.len(), 4 * 1024 * 1024);

    let cache = scratch_on_workspace("record-fail-cache");
    let mut last = Value::Null;
    for invocation in 0..3 {
        let output_path = directory.join("out.bin");
        if output_path.exists() {
            fs::remove_file(&output_path).expect("remove output before the invocation");
        }
        let mut command = Command::new(tracejit());
        command.current_dir(&directory).args([
            "run",
            "--json",
            "--admission",
            "adaptive",
            "--",
            "./writer",
        ]);
        if invocation == 2 {
            command.env("TRACEJIT_TEST_RECORD_FAIL", "1");
        }
        let output = support::isolated(command)
            .env("TRACEJIT_CACHE_DIR", &cache)
            .stdin(Stdio::null())
            .output()
            .expect("tracejit runs");
        assert!(
            output.status.success(),
            "invocation {invocation}: a refused record write must not change the exit status: {}",
            String::from_utf8_lossy(&output.stderr)
        );
        assert!(
            !output.stdout.is_empty(),
            "invocation {invocation}: the report must still be printed"
        );
        let report = serde_json::from_slice::<Value>(&output.stdout).expect("JSON report");
        assert_eq!(
            fs::read(&output_path).expect("output file after the invocation"),
            expected_bytes,
            "invocation {invocation}: the output file differs from direct execution"
        );
        assert_eq!(
            bytes_of(&report, "stdout_bytes"),
            native.stdout,
            "invocation {invocation}: stdout differs"
        );
        assert_eq!(
            bytes_of(&report, "stderr_bytes"),
            native.stderr,
            "invocation {invocation}: stderr differs"
        );
        assert_eq!(
            report["exit_code"],
            native.status.code().unwrap_or(1),
            "invocation {invocation}: exit status differs"
        );
        last = report;
    }

    assert_eq!(last["cache_decision"], "Reused", "{last}");
    assert_eq!(last["kind"], "Reused", "{last}");
    let decision_reason = last["decision_reason"].as_str().unwrap_or_default();
    assert!(
        decision_reason.contains("all guards passed and cached outputs were restored"),
        "the hit must still be reported as a hit: {decision_reason:?}"
    );
    let reasons = last["reasons"].as_array().expect("reasons array");
    assert!(
        reasons.iter().any(|reason| reason
            .as_str()
            .unwrap_or_default()
            .contains("the execution record was not persisted")),
        "the refused write must be stated: {last}"
    );

    let _ = fs::remove_dir_all(&directory);
    let _ = fs::remove_dir_all(&cache);
}

/// Compiles the writer and returns the bytes a direct run produces on stdout and stderr.
fn build_writer(directory: &Path) -> (Vec<u8>, Vec<u8>) {
    fs::write(directory.join("writer.c"), WRITER_SOURCE).expect("write source");
    let compiled = Command::new("cc")
        .current_dir(directory)
        .args(["-O2", "-o", "writer", "writer.c"])
        .status()
        .expect("cc runs");
    assert!(compiled.success(), "cc failed");
    let native = Command::new("./writer")
        .current_dir(directory)
        .stdin(Stdio::null())
        .output()
        .expect("native run");
    assert!(native.status.success());
    (native.stdout, native.stderr)
}

/// One `tracejit run` in its own process, against the shared cache.
fn writer_report(
    cache: &Path,
    directory: &Path,
    policy: &str,
    environment: &[(&str, &str)],
) -> Value {
    let output_path = directory.join("out.bin");
    if output_path.exists() {
        fs::remove_file(&output_path).expect("remove the output before the invocation");
    }
    let mut command = Command::new(tracejit());
    command
        .current_dir(directory)
        .args(["run", "--json", "--admission", policy, "--", "./writer"]);
    for (name, value) in environment {
        command.env(name, value);
    }
    let output = support::isolated(command)
        .env("TRACEJIT_CACHE_DIR", cache)
        .stdin(Stdio::null())
        .output()
        .expect("tracejit runs");
    assert!(
        output.status.success(),
        "a tracejit run must not fail: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    let report = serde_json::from_slice::<Value>(&output.stdout).expect("JSON report");
    assert!(
        output_path.exists(),
        "the invocation must leave its output file: {report}"
    );
    report
}

/// B19: a pending evaluation that cannot be written runs natively, in five separate processes.
///
/// `tracejit run` is one process per command, so an in-memory refusal bounds nothing. Before an
/// adaptive hit is served, the claim that authorises it must be durable; if it cannot be written
/// the hit is not served and the command runs directly. The hit counter must not move, and the
/// child's bytes must be the native bytes in every invocation.
#[test]
fn an_unrecordable_pending_evaluation_runs_natively() {
    let directory = scratch_on_workspace("pending-unwritable");
    if !require_verifiable_output_filesystem(
        "an_unrecordable_pending_evaluation_runs_natively",
        &directory,
    ) {
        return;
    }
    let (native_stdout, native_stderr) = build_writer(&directory);
    let cache = scratch_on_workspace("pending-unwritable-cache");

    // `always` writes the record; `auto` serves the recorded hit, so the counter starts at one.
    assert_eq!(
        writer_report(&cache, &directory, "always", &[])["cache_decision"],
        "Executed"
    );
    assert_eq!(
        writer_report(&cache, &directory, "auto", &[])["cache_decision"],
        "Reused"
    );
    assert_eq!(admission_counts(&cache), (1, 0));

    for invocation in 0..5 {
        let report = writer_report(
            &cache,
            &directory,
            "adaptive",
            &[("TRACEJIT_TEST_PENDING_FAIL", "1")],
        );
        assert_eq!(
            report["cache_decision"], "Skipped",
            "invocation {invocation}: a hit must not be served: {report}"
        );
        assert_eq!(report["kind"], "Executed", "{report}");
        let reason = report["decision_reason"].as_str().unwrap_or_default();
        assert!(
            reason.contains("could not record the pending evaluation"),
            "invocation {invocation}: the refusal must be stated: {reason:?}"
        );
        assert_eq!(
            bytes_of(&report, "stdout_bytes"),
            native_stdout,
            "invocation {invocation}: stdout differs from direct execution"
        );
        assert_eq!(
            bytes_of(&report, "stderr_bytes"),
            native_stderr,
            "invocation {invocation}: stderr differs from direct execution"
        );
        assert_eq!(report["exit_code"], 0, "{report}");
    }
    assert_eq!(
        admission_counts(&cache),
        (1, 0),
        "no invocation may be counted as a hit, and a refused claim leaves no row behind"
    );

    let _ = fs::remove_dir_all(&directory);
    let _ = fs::remove_dir_all(&cache);
}

/// B19: a claim that cannot be cleared is never reused, across invocations and after the write
/// path that failed is restored.
///
/// The third invocation is served, but its cost history cannot be written, so the decision that
/// authorises reuse is not recorded. The claim therefore stays in the cache database, and every
/// later process must run natively instead of judging the record again. Invocations 4 to 8 have
/// write access restored and still must not reuse it.
#[test]
fn an_uncleared_pending_evaluation_is_never_reused() {
    let directory = scratch_on_workspace("pending-uncleared");
    if !require_verifiable_output_filesystem(
        "an_uncleared_pending_evaluation_is_never_reused",
        &directory,
    ) {
        return;
    }
    let (native_stdout, native_stderr) = build_writer(&directory);
    let cache = scratch_on_workspace("pending-uncleared-cache");

    assert_eq!(
        writer_report(&cache, &directory, "always", &[])["cache_decision"],
        "Executed"
    );
    assert_eq!(
        writer_report(&cache, &directory, "auto", &[])["cache_decision"],
        "Reused"
    );
    assert_eq!(admission_counts(&cache), (1, 0));

    let served = writer_report(
        &cache,
        &directory,
        "adaptive",
        &[("TRACEJIT_TEST_ADMISSION_FAIL", "1")],
    );
    assert_eq!(
        served["cache_decision"], "Reused",
        "the hit itself must be served: {served}"
    );
    assert_eq!(
        bytes_of(&served, "stdout_bytes"),
        native_stdout,
        "the served hit must keep its bytes: {served}"
    );
    let reasons = served["reasons"].as_array().expect("reasons array");
    assert!(
        reasons.iter().any(|reason| reason
            .as_str()
            .unwrap_or_default()
            .contains("admission cost history was not recorded")),
        "the refused decision write must be stated: {served}"
    );
    assert_eq!(
        admission_counts(&cache),
        (1, 1),
        "the claim must stay when its decision was not recorded"
    );

    for invocation in 0..5 {
        let report = writer_report(&cache, &directory, "adaptive", &[]);
        assert_eq!(
            report["cache_decision"], "Skipped",
            "invocation {invocation}: the record was readmitted: {report}"
        );
        let reason = report["decision_reason"].as_str().unwrap_or_default();
        assert!(
            reason.contains("pending admission evaluation for this identity was never cleared"),
            "invocation {invocation}: the refusal must be stated: {reason:?}"
        );
        assert_eq!(
            bytes_of(&report, "stdout_bytes"),
            native_stdout,
            "invocation {invocation}: stdout differs from direct execution"
        );
        assert_eq!(
            bytes_of(&report, "stderr_bytes"),
            native_stderr,
            "invocation {invocation}: stderr differs from direct execution"
        );
        assert_eq!(report["exit_code"], 0, "{report}");
    }
    assert_eq!(
        admission_counts(&cache),
        (1, 1),
        "the record must not be readmitted after write access is restored"
    );

    let _ = fs::remove_dir_all(&directory);
    let _ = fs::remove_dir_all(&cache);
}

/// B28: `always` does not consult measured cost, so \"Trace and cache every invocation\" is true.
///
/// The abandonment stamp is written by the measuring policies. `always` never reads it: it is the
/// policy that pays for a trace on every invocation and reuses whenever the guards pass. The
/// measuring policy on the same stamped record must run natively, which is the contrast the record
/// describes in §13.3 and §14.1.
#[test]
fn always_does_not_consult_the_abandonment_stamp() {
    let directory = scratch_on_workspace("stamp-always");
    if !require_verifiable_output_filesystem(
        "always_does_not_consult_the_abandonment_stamp",
        &directory,
    ) {
        return;
    }
    let (native_stdout, _) = build_writer(&directory);
    let cache = scratch_on_workspace("stamp-always-cache");

    assert_eq!(
        writer_report(&cache, &directory, "always", &[])["cache_decision"],
        "Executed"
    );
    assert_eq!(
        writer_report(&cache, &directory, "auto", &[])["cache_decision"],
        "Reused"
    );
    stamp_abandonment(&cache);

    let always = writer_report(&cache, &directory, "always", &[]);
    assert_eq!(
        always["cache_decision"], "Reused",
        "always must keep its documented behaviour: {always}"
    );
    assert_eq!(bytes_of(&always, "stdout_bytes"), native_stdout, "{always}");

    let measured = writer_report(&cache, &directory, "auto", &[]);
    assert_eq!(
        measured["cache_decision"], "Skipped",
        "a measuring policy must honour the stamp: {measured}"
    );
    let reason = measured["decision_reason"].as_str().unwrap_or_default();
    assert!(
        reason.contains("the admission policy abandoned this identity"),
        "{reason:?}"
    );
    assert_eq!(admission_counts(&cache).0, 1, "the stamp refuses every hit");

    let _ = fs::remove_dir_all(&directory);
    let _ = fs::remove_dir_all(&cache);
}

const READER_SOURCE: &str = r#"
#include <fcntl.h>
#include <unistd.h>

/* Allocation-free on purpose (the glibc malloc path reads getrandom). Reads data.txt and writes it
 * to stdout, so the record guards a regular-file dependency whose content can change without the
 * lookup key changing. */
static char buffer[65536];

int main(void) {
    int fd = open("data.txt", O_RDONLY);
    if (fd < 0) {
        return 2;
    }
    long total = 0;
    for (;;) {
        long room = (long)sizeof(buffer) - total;
        if (room == 0) {
            break;
        }
        ssize_t count = read(fd, buffer + total, (size_t)room);
        if (count < 0) {
            return 3;
        }
        if (count == 0) {
            break;
        }
        total += count;
    }
    if (close(fd) != 0) {
        return 4;
    }
    return write(1, buffer, (size_t)total) == total ? 0 : 5;
}
"#;

/// B29: a refused record write before an enforced retrace keeps the run.
///
/// The record is `Guarded`, and an enforced run reuses only a `Proven` record, so the candidate is
/// kept for re-execution under a policy compiled from its guards. Its guards then fail, because the
/// input changed. The deoptimisation is written to the record, and the cache refuses that write.
/// Before this fix the refusal aborted the run before the command started: no execution, no
/// report. The retraced result must survive and state the refused write.
#[test]
fn a_refused_record_write_before_an_enforced_retrace_keeps_the_run() {
    let directory = scratch_on_workspace("enforce-deopt");
    let cache = scratch_on_workspace("enforce-deopt-cache");
    fs::write(directory.join("reader.c"), READER_SOURCE).expect("write source");
    let compiled = Command::new("cc")
        .current_dir(&directory)
        .args(["-O2", "-o", "reader", "reader.c"])
        .status()
        .expect("cc runs");
    assert!(compiled.success(), "cc failed");
    fs::write(directory.join("data.txt"), b"recorded-state\n").expect("write input");

    let run = |arguments: &[&str], environment: &[(&str, &str)]| {
        let mut command = Command::new(tracejit());
        command.current_dir(&directory).args(arguments);
        for (name, value) in environment {
            command.env(name, value);
        }
        support::isolated(command)
            .env("TRACEJIT_CACHE_DIR", &cache)
            .stdin(Stdio::null())
            .output()
            .expect("tracejit runs")
    };

    let first = run(
        &["run", "--json", "--admission", "always", "--", "./reader"],
        &[],
    );
    assert!(
        first.status.success(),
        "first run failed: {}",
        String::from_utf8_lossy(&first.stderr)
    );
    let first = serde_json::from_slice::<Value>(&first.stdout).expect("JSON report");
    assert_eq!(first["cache_decision"], "Executed", "{first}");
    assert_eq!(first["classification"], "Guarded", "{first}");

    // The content changes without the lookup key changing: the recorded guard now fails.
    fs::write(directory.join("data.txt"), b"retraced-state\n").expect("change input");
    let native = Command::new("./reader")
        .current_dir(&directory)
        .stdin(Stdio::null())
        .output()
        .expect("native run");
    assert!(native.status.success());
    assert_eq!(native.stdout, b"retraced-state\n");

    let second = run(
        &[
            "run",
            "--json",
            "--admission",
            "always",
            "--enforce",
            "--",
            "./reader",
        ],
        &[("TRACEJIT_TEST_RECORD_FAIL", "1")],
    );
    assert!(
        second.status.success(),
        "a refused record write must not change the exit status: {}",
        String::from_utf8_lossy(&second.stderr)
    );
    assert!(
        !second.stdout.is_empty(),
        "the retraced run must still print its report"
    );
    let second = serde_json::from_slice::<Value>(&second.stdout).expect("JSON report");
    assert_eq!(
        second["cache_decision"], "Deoptimized",
        "the command must be retraced, not aborted: {second}"
    );
    assert_eq!(bytes_of(&second, "stdout_bytes"), native.stdout, "{second}");
    assert_eq!(second["exit_code"], 0, "{second}");
    let reason = second["decision_reason"].as_str().unwrap_or_default();
    assert!(
        reason.contains("cached execution deoptimized before enforcement"),
        "the deoptimisation must be stated: {reason:?}"
    );
    assert!(
        reason.contains("the deoptimised record was not persisted"),
        "the refused record write must be stated: {reason:?}"
    );

    let _ = fs::remove_dir_all(&directory);
    let _ = fs::remove_dir_all(&cache);
}
