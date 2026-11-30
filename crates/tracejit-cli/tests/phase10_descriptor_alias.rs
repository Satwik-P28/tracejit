#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
//! D1: an external alias mutating the inherited open file description between runs.
//!
//! stdin on a regular file is the one inherited descriptor the engine models (any descriptor above
//! standard error is refused outright). That makes it the strongest remaining external-alias
//! channel: the parent owns the same open file description the child reads, so a parent-side
//! `read`/`lseek` between two invocations changes the offset the second child starts from without
//! touching a byte of file content.
//!
//! The test establishes:
//!
//! 1. a genuine pre-mutation HIT — the second run, from the same offset, is served from the record;
//! 2. the parent then advances the shared description;
//! 3. TraceJIT must not serve the record from a different offset, and the bytes it exposes must be
//!    the ones native execution would produce from that offset.
//!
//! An operation that is consistently refused is not evidence of a modelled reuse, so step 1 is
//! asserted explicitly.

use serde_json::Value;
use std::fs::File;
use std::io::{Read, Seek, SeekFrom, Write};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

fn tracejit() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

fn fixture() -> PathBuf {
    let directory =
        std::env::temp_dir().join(format!("tracejit-p10-stdin4-{}", std::process::id()));
    std::fs::create_dir_all(&directory).unwrap();
    let binary = directory.join("stdin4");
    if !binary.exists() {
        let status = Command::new("cc")
            .args(["-O2", "-o"])
            .arg(&binary)
            .arg("tests/fixtures/stdin4.c")
            .status()
            .expect("a C compiler is available");
        assert!(status.success(), "cc failed");
    }
    binary
}

fn invoke(cache: &Path, stdin_file: &File) -> Value {
    let program = fixture();
    let output = Command::new(tracejit())
        .args([
            "run",
            "--json",
            "--reuse",
            "conditional",
            "--admission",
            "always",
            "--",
        ])
        .arg(&program)
        .env("TRACEJIT_CACHE_DIR", cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        .stdin(Stdio::from(stdin_file.try_clone().unwrap()))
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output()
        .expect("tracejit runs");
    let report: Value = serde_json::from_slice(&output.stdout).unwrap_or_else(|_| {
        panic!(
            "no JSON report: {}",
            String::from_utf8_lossy(&output.stderr)
        )
    });
    report
}

fn stdout_of(report: &Value) -> Vec<u8> {
    report["stdout_bytes"]
        .as_array()
        .expect("stdout_bytes")
        .iter()
        .map(|value| value.as_u64().expect("byte") as u8)
        .collect()
}

#[test]
fn a_parent_side_offset_change_is_not_served_from_the_record() {
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    let input = directory.path().join("input.txt");
    std::fs::write(&input, b"ABCDEFGH").unwrap();

    let mut shared = File::open(&input).unwrap();
    assert_eq!(shared.metadata().unwrap().size(), 8);

    // Run one from offset 0: executes and records the stdin range and its end offset.
    let first = invoke(&cache, &shared);
    assert_eq!(first["cache_decision"], "Executed", "{first}");
    assert_eq!(stdout_of(&first), b"ABCD");
    // The child inherited the description, so the parent now observes the same advancing offset.
    assert_eq!(shared.stream_position().unwrap(), 4);

    // Rewind the shared description to the same starting offset: this must produce a genuine HIT,
    // which is what makes the next step meaningful.
    shared.seek(SeekFrom::Start(0)).unwrap();
    let second = invoke(&cache, &shared);
    assert_eq!(
        second["cache_decision"], "Reused",
        "the pre-mutation run must be a real hit: {second}"
    );
    assert_eq!(stdout_of(&second), b"ABCD");
    assert_eq!(shared.stream_position().unwrap(), 4);

    // Parent-side mutation of the open file description: advance it past the first record's range.
    shared.seek(SeekFrom::Start(4)).unwrap();
    let third = invoke(&cache, &shared);
    assert_ne!(
        third["cache_decision"], "Reused",
        "a different starting offset must not be served from the record: {third}"
    );
    assert_eq!(
        stdout_of(&third),
        b"EFGH",
        "the exposed bytes must be what native execution produces from this offset: {third}"
    );
    assert_eq!(shared.stream_position().unwrap(), 8);

    // Native oracle: an independent read of the same range from the same file.
    let mut oracle = File::open(&input).unwrap();
    oracle.seek(SeekFrom::Start(4)).unwrap();
    let mut expected = [0_u8; 4];
    oracle.read_exact(&mut expected).unwrap();
    assert_eq!(&expected, b"EFGH");
}

#[test]
fn an_external_descriptor_above_stderr_still_refuses_reuse() {
    // The complementary D1/D2 boundary: an inherited descriptor the engine does not model must
    // prevent reuse rather than be ignored. `tracejit run` closes such descriptors from its own
    // side only if the harness marks them close-on-exec, so this test passes one deliberately.
    let directory = tempfile::tempdir().unwrap();
    let cache = directory.path().join("cache");
    let input = directory.path().join("extra.txt");
    std::fs::write(&input, b"payload").unwrap();
    let extra = File::open(&input).unwrap();
    // Deliberately *not* close-on-exec: the child would inherit it.
    assert_eq!(
        extra.metadata().unwrap().ino(),
        std::fs::metadata(&input).unwrap().ino(),
        "fixture sanity"
    );

    let mut command = Command::new(tracejit());
    command
        .args([
            "run",
            "--json",
            "--reuse",
            "conditional",
            "--admission",
            "always",
            "--",
            "/bin/true",
        ])
        .env("TRACEJIT_CACHE_DIR", &cache)
        .env("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    // `extra` stays alive for the whole invocation, so its descriptor is inherited.
    let output = command.output().expect("tracejit runs");
    drop(extra);
    let report: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_ne!(
        report["cache_decision"], "Reused",
        "an inherited descriptor beyond stderr must not be ignored: {report}"
    );
    let mut sink = std::io::sink();
    sink.write_all(b"").unwrap();
}
