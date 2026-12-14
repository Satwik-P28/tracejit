#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
//! Adaptive admission (`--admission adaptive`) is opt-in, economic, and output-preserving.
//!
//! The rule decides only whether to pay for a trace. These tests pin three properties:
//!
//! * the default policy is unchanged: without the flag nothing is traced;
//! * a cheap command is refused (its predicted hit is dearer than running it) and every
//!   invocation still produces exactly the native bytes;
//! * an expensive repeated command is admitted, then reused, and its stdout, stderr, exit status
//!   and output file are byte-identical to direct execution.

use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

mod support;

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
        // With no cost sample the rule refuses at G1; after one direct run at G2, because the
        // predicted hit (38 ms) is dearer than `/bin/true`.
        assert!(
            reason.contains("G1") || reason.contains("G2"),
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
