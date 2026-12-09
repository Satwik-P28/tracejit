//! Phase K4: run the restore fault-injection harness.

#![cfg(all(target_os = "linux", target_arch = "x86_64"))]

use std::path::PathBuf;
use std::process::Command;

#[test]
fn phase_k4_restore_fault_harness_passes() {
    let script =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../scripts/phase_k4_restore_fault.sh");
    let binary = PathBuf::from(env!("CARGO_BIN_EXE_tracejit"));
    let output = Command::new("bash")
        .arg(&script)
        .arg(&binary)
        .output()
        .expect("bash must be available");
    let stdout = String::from_utf8_lossy(&output.stdout);
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        output.status.success(),
        "phase_k4 harness failed: stdout={stdout} stderr={stderr}"
    );
    // The harness reports SKIP, not PASS, on a host that cannot verify an output filesystem
    // identity: the classifier then reports UNKNOWN and no record is admissible, which is the
    // documented fail-closed contract. A marker must still be present exactly once.
    for marker in ["phase-k4-soft-fail-retrace", "phase-k4-hard-kill-recovery"] {
        let passed = stdout.contains(&format!("RESULT {marker} PASS"));
        let skipped = stdout.contains(&format!("RESULT {marker} SKIP"));
        assert!(
            passed != skipped,
            "expected exactly one {marker} PASS or SKIP marker: {stdout}"
        );
        if skipped {
            eprintln!("RESULT {marker} SKIP on this host");
        }
    }
}
