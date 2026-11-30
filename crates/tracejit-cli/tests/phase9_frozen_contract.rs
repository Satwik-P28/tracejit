#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
//! The narrow contract, end to end: freeze a candidate, reuse under it, and refuse once a declared
//! identity changes.
//!
//! The properties under test are exactly the ones the contract claims — not determinism:
//!   * under an intact contract the second run reuses,
//!   * a same-size content change makes both `contract verify` and `run --frozen` refuse, without
//!     executing the command,
//!   * a command that does not match the declared argv is refused,
//!   * a hand-edited contract file is refused.

use serde_json::Value;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

fn tracejit() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

fn scratch(name: &str) -> PathBuf {
    let directory = std::env::temp_dir().join(format!(
        "tracejit-phase9-contract-{name}-{}",
        std::process::id()
    ));
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("scratch directory");
    directory
}

fn freeze(input: &Path, contract: &Path) -> Output {
    Command::new(tracejit())
        .args(["contract", "freeze", "--input"])
        .arg(input)
        .arg("--out")
        .arg(contract)
        .args(["--", "gzip", "-c"])
        .arg(input)
        .output()
        .expect("freeze runs")
}

fn run_frozen(directory: &Path, input: &Path, contract: &Path) -> Output {
    Command::new(tracejit())
        .args(["run", "--json", "--frozen"])
        .arg(contract)
        .args(["--", "gzip", "-c"])
        .arg(input)
        .env("TRACEJIT_CACHE_DIR", directory.join("cache"))
        .output()
        .expect("run runs")
}

fn decision(output: &Output) -> Value {
    serde_json::from_slice(&output.stdout).expect("JSON report")
}

#[test]
fn a_frozen_contract_gates_reuse_on_the_declared_inputs() {
    let directory = scratch("gate");
    let input = directory.join("input.bin");
    let bytes: Vec<u8> = (0..200_000_u32).map(|value| (value % 251) as u8).collect();
    std::fs::write(&input, &bytes).expect("input");
    let contract = directory.join("contract.json");

    assert!(freeze(&input, &contract).status.success());

    let first = run_frozen(&directory, &input, &contract);
    assert!(first.status.success());
    assert_eq!(decision(&first)["cache_decision"], "Executed");

    let second = run_frozen(&directory, &input, &contract);
    assert!(second.status.success());
    assert_eq!(
        decision(&second)["cache_decision"],
        "Reused",
        "an intact contract must still allow reuse"
    );
    assert_eq!(
        decision(&second)["reuse_mode"],
        "conditional",
        "a frozen contract is a conditional basis, never a certified one"
    );

    // Same length, different content: a size heuristic would miss it.
    let mut mutated = bytes.clone();
    mutated[0] ^= 0xff;
    std::fs::write(&input, &mutated).expect("mutate");

    let verify = Command::new(tracejit())
        .args(["contract", "verify"])
        .arg(&contract)
        .output()
        .expect("verify runs");
    assert_eq!(verify.status.code(), Some(2), "verify must refuse");

    let refused = run_frozen(&directory, &input, &contract);
    assert_eq!(refused.status.code(), Some(2), "run must refuse");
    assert!(
        refused.stdout.is_empty(),
        "a refused run executes nothing and prints no report"
    );
}

#[test]
fn an_unrelated_command_or_an_edited_contract_is_refused() {
    let directory = scratch("mismatch");
    let input = directory.join("input.bin");
    std::fs::write(&input, b"contract payload").expect("input");
    let contract = directory.join("contract.json");
    assert!(freeze(&input, &contract).status.success());

    let other = Command::new(tracejit())
        .args(["run", "--json", "--frozen"])
        .arg(&contract)
        .args(["--", "gzip", "-9", "-c"])
        .arg(&input)
        .env("TRACEJIT_CACHE_DIR", directory.join("cache"))
        .output()
        .expect("run runs");
    assert!(
        !other.status.success(),
        "an argv mismatch must fail, not run something else"
    );

    let mut body: Value =
        serde_json::from_slice(&std::fs::read(&contract).expect("read")).expect("json");
    body["outputs"] = serde_json::json!(["/tmp/injected"]);
    std::fs::write(&contract, serde_json::to_vec_pretty(&body).unwrap()).expect("edit");
    let verify = Command::new(tracejit())
        .args(["contract", "verify"])
        .arg(&contract)
        .output()
        .expect("verify runs");
    assert!(
        !verify.status.success(),
        "a contract whose body changed must not validate: {}",
        String::from_utf8_lossy(&verify.stderr)
    );
}
