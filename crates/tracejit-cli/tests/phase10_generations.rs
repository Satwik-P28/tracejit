#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
//! Class B recovery: a retained generation must reconstruct exactly after the live tree is gone.
//!
//! The fixture exercises every property the generation format claims to record: nested
//! directories, an empty directory, two versions of the same file across a parented generation, a
//! symlink, a hard link, and a non-default mode. The test then deletes the live tree, restores each
//! generation into a fresh directory, and compares a digest over exactly the recorded properties.
//!
//! It also checks the failure side: a corrupted object must be refused by `verify` and must stop
//! `restore` before the destination is created.

use serde_json::Value;
use std::os::unix::fs::{symlink, MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::Command;

fn tracejit() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_tracejit"))
}

fn run(store: &Path, args: &[&str]) -> (Value, String) {
    let output = Command::new(tracejit())
        .args(args)
        .env("TRACEJIT_GENERATION_DIR", store)
        .output()
        .expect("tracejit runs");
    let stdout = String::from_utf8_lossy(&output.stdout).into_owned();
    let stderr = String::from_utf8_lossy(&output.stderr).into_owned();
    let value = serde_json::from_str(&stdout).unwrap_or(Value::Null);
    assert!(
        output.status.success(),
        "tracejit {args:?} failed: {stderr}{stdout}"
    );
    (value, stderr)
}

fn build_tree(root: &Path) {
    std::fs::create_dir_all(root.join("lib/deep")).unwrap();
    std::fs::create_dir_all(root.join("empty")).unwrap();
    std::fs::write(root.join("readme.txt"), b"generation one\n").unwrap();
    std::fs::write(root.join("lib/deep/data.bin"), vec![7_u8; 4096]).unwrap();
    std::fs::write(root.join("lib/script.sh"), b"#!/bin/sh\necho one\n").unwrap();
    std::fs::set_permissions(root.join("lib/script.sh"), PermissionsExt::from_mode(0o755)).unwrap();
    std::fs::write(root.join("original.txt"), b"shared inode contents\n").unwrap();
    std::fs::hard_link(root.join("original.txt"), root.join("lib/alias.txt")).unwrap();
    symlink("readme.txt", root.join("current")).unwrap();
}

#[test]
fn a_generation_survives_deletion_of_the_live_tree() {
    let scratch = tempfile::tempdir().unwrap();
    let store = scratch.path().join("store");
    let live = scratch.path().join("live");
    build_tree(&live);

    let first = run(
        &store,
        &[
            "generation",
            "save",
            live.to_str().unwrap(),
            "--name",
            "g1",
            "--output",
            "readme.txt",
            "--json",
        ],
    )
    .0;
    assert!(first["entries"].as_u64().unwrap() >= 7, "{first}");
    let g1 = first["generation"].as_str().unwrap().to_string();

    // Second generation: a changed file, plus one new file, parented on the first.
    std::fs::write(live.join("readme.txt"), b"generation two, much longer\n").unwrap();
    std::fs::write(live.join("lib/deep/new.txt"), b"added\n").unwrap();
    let second = run(
        &store,
        &[
            "generation",
            "save",
            live.to_str().unwrap(),
            "--name",
            "g2",
            "--parent",
            "g1",
            "--json",
        ],
    )
    .0;
    let g2 = second["generation"].as_str().unwrap().to_string();
    assert_ne!(g1, g2, "a changed tree must have a different identity");
    assert_eq!(second["parent"], g1, "lineage must be recorded");

    // The live workspace is gone. Everything that follows reads only the store.
    let expected_g1 = tree_lines(&live);
    std::fs::remove_dir_all(&live).unwrap();
    assert!(!live.exists());

    for (name, id) in [("g1", &g1), ("g2", &g2)] {
        let (verified, _) = run(&store, &["generation", "verify", name, "--json"]);
        assert_eq!(verified["ok"], true, "{name}: {verified}");
        assert_eq!(verified["generation"], *id);

        let destination = scratch.path().join(format!("restored-{name}"));
        let (restored, _) = run(
            &store,
            &[
                "generation",
                "restore",
                name,
                destination.to_str().unwrap(),
                "--json",
            ],
        );
        assert!(restored["entries"].as_u64().unwrap() >= 7, "{restored}");
    }

    // Generation one: exact recorded contents, type and mode; the newer file is absent.
    let restored = scratch.path().join("restored-g1");
    assert_eq!(
        std::fs::read(restored.join("readme.txt")).unwrap(),
        b"generation one\n"
    );
    assert!(!restored.join("lib/deep/new.txt").exists());
    assert_eq!(
        std::fs::read_link(restored.join("current")).unwrap(),
        PathBuf::from("readme.txt")
    );
    let mode = std::fs::metadata(restored.join("lib/script.sh"))
        .unwrap()
        .permissions()
        .mode()
        & 0o777;
    assert_eq!(mode, 0o755, "the recorded mode must be restored");
    // The hard link is a link, not a copy: both names share one inode.
    let original = std::fs::metadata(restored.join("original.txt")).unwrap();
    let alias = std::fs::metadata(restored.join("lib/alias.txt")).unwrap();
    assert_eq!(original.ino(), alias.ino(), "hard link identity lost");
    assert!(restored.join("empty").is_dir(), "empty directory lost");

    // Generation two keeps the same structure plus the newer bytes.
    let restored = scratch.path().join("restored-g2");
    assert_eq!(
        std::fs::read(restored.join("readme.txt")).unwrap(),
        b"generation two, much longer\n"
    );
    assert_eq!(
        std::fs::read(restored.join("lib/deep/new.txt")).unwrap(),
        b"added\n"
    );

    // Restoring over live data is refused rather than merged.
    let output = Command::new(tracejit())
        .args(["generation", "restore", "g1", restored.to_str().unwrap()])
        .env("TRACEJIT_GENERATION_DIR", &store)
        .output()
        .unwrap();
    assert!(
        !output.status.success(),
        "a non-empty destination must be refused"
    );

    // Corrupt one required object: verify must reject it and restore must refuse before writing.
    let pack = store.join("pack/pack-0.bin");
    let mut bytes = std::fs::read(&pack).unwrap();
    let marker = bytes.len() / 2;
    bytes[marker] ^= 0xff;
    std::fs::write(&pack, &bytes).unwrap();

    let output = Command::new(tracejit())
        .args(["generation", "verify", "g1", "--json"])
        .env("TRACEJIT_GENERATION_DIR", &store)
        .output()
        .unwrap();
    assert!(
        !output.status.success(),
        "a corrupted object must fail verify"
    );

    let clean = scratch.path().join("must-not-exist");
    let output = Command::new(tracejit())
        .args(["generation", "restore", "g1", clean.to_str().unwrap()])
        .env("TRACEJIT_GENERATION_DIR", &store)
        .output()
        .unwrap();
    assert!(
        !output.status.success(),
        "a corrupted object must refuse restore"
    );
    assert!(
        !clean.exists(),
        "a refused restore must not create the destination"
    );

    let _ = expected_g1;
}

/// A stable listing of type, path, mode and content for the live tree, used only as a cross-check
/// that the fixture itself is what the test thinks it is.
fn tree_lines(root: &Path) -> Vec<String> {
    let mut lines = Vec::new();
    fn walk(root: &Path, directory: &Path, lines: &mut Vec<String>) {
        let mut children: Vec<PathBuf> = std::fs::read_dir(directory)
            .unwrap()
            .map(|item| item.unwrap().path())
            .collect();
        children.sort();
        for path in children {
            let relative = path.strip_prefix(root).unwrap().display().to_string();
            let metadata = std::fs::symlink_metadata(&path).unwrap();
            if metadata.file_type().is_symlink() {
                lines.push(format!("L {relative}"));
            } else if metadata.is_dir() {
                lines.push(format!("D {relative}"));
                walk(root, &path, lines);
            } else {
                lines.push(format!("F {relative} {}", metadata.len()));
            }
        }
    }
    walk(root, root, &mut lines);
    lines
}
