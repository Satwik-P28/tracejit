//! Storage-arm benchmark over a materialized revision corpus.
//!
//! Corpus layout: `<root>/revNNN/<relative path>` for chronologically ordered revisions.
//! Arms: snapshot, zstd snapshot, per-object files, zstd per-object files, packed raw, and
//! packed with a previous-version delta candidate. Physical bytes are allocated blocks
//! (`st_blocks * 512`), not apparent size.

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::Instant;
use tracejit_pack::{ObjectId, PackPolicy, PackStore};

fn walk(dir: &Path, root: &Path, out: &mut Vec<(String, Vec<u8>)>) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    let mut entries: Vec<_> = entries.flatten().collect();
    entries.sort_by_key(|entry| entry.file_name());
    for entry in entries {
        let path = entry.path();
        if path.is_dir() {
            walk(&path, root, out);
        } else if let Ok(bytes) = fs::read(&path) {
            let relative = path
                .strip_prefix(root)
                .unwrap_or(&path)
                .display()
                .to_string();
            out.push((relative, bytes));
        }
    }
}

fn allocated(path: &Path) -> u64 {
    let mut total = 0;
    if let Ok(metadata) = fs::metadata(path) {
        if metadata.is_dir() {
            if let Ok(entries) = fs::read_dir(path) {
                for entry in entries.flatten() {
                    total += allocated(&entry.path());
                }
            }
        } else {
            #[cfg(unix)]
            {
                use std::os::unix::fs::MetadataExt;
                total += metadata.blocks() * 512;
            }
            #[cfg(not(unix))]
            {
                total += metadata.len();
            }
        }
    }
    total
}

fn zstd_compress(input: &Path, output: &Path) {
    let status = Command::new("zstd")
        .args(["-3", "-q", "-f", "-o"])
        .arg(output)
        .arg(input)
        .status()
        .expect("zstd");
    assert!(status.success(), "zstd failed on {}", input.display());
}

fn main() {
    let mut args = std::env::args().skip(1);
    let arm = args.next().expect("arm");
    let corpus = PathBuf::from(args.next().expect("corpus"));
    let work = PathBuf::from(args.next().expect("work directory"));
    let _ = fs::remove_dir_all(&work);
    fs::create_dir_all(&work).expect("work dir");

    let mut revisions: Vec<PathBuf> = fs::read_dir(&corpus)
        .expect("corpus")
        .flatten()
        .map(|entry| entry.path())
        .filter(|path| path.is_dir())
        .collect();
    revisions.sort();

    let started = Instant::now();
    let mut logical = 0u64;
    let mut objects = 0usize;
    let mut deltas = 0usize;
    let mut compressed = 0usize;
    let mut payload_bytes = 0u64;
    let mut max_depth = 0u16;
    let mut previous: BTreeMap<String, ObjectId> = BTreeMap::new();

    match arm.as_str() {
        "snapshot" | "zstd-snapshot" => {
            for (index, revision) in revisions.iter().enumerate() {
                let mut files = Vec::new();
                walk(revision, revision, &mut files);
                let mut blob = Vec::new();
                for (name, bytes) in files {
                    blob.extend_from_slice(name.as_bytes());
                    blob.push(0);
                    blob.extend_from_slice(&bytes);
                    logical += bytes.len() as u64;
                    objects += 1;
                }
                let path = work.join(format!("snapshot-{index:04}"));
                fs::write(&path, &blob).expect("snapshot write");
                if arm == "zstd-snapshot" {
                    zstd_compress(&path, &work.join(format!("snapshot-{index:04}.zst")));
                    let _ = fs::remove_file(&path);
                }
            }
        }
        "cas" | "zstd-cas" => {
            for revision in &revisions {
                let mut files = Vec::new();
                walk(revision, revision, &mut files);
                for (_, bytes) in files {
                    logical += bytes.len() as u64;
                    objects += 1;
                    let id = ObjectId::of(&bytes);
                    let path = work.join(id.hex());
                    if path.exists() {
                        continue;
                    }
                    fs::write(&path, &bytes).expect("cas write");
                    if arm == "zstd-cas" {
                        zstd_compress(&path, &work.join(format!("{}.zst", id.hex())));
                        let _ = fs::remove_file(&path);
                    }
                }
            }
        }
        "packed" | "packed-delta" | "packed-zstd" | "packed-delta-zstd" | "packed-adaptive" => {
            let policy = match arm.as_str() {
                "packed" => PackPolicy::RawOnly,
                "packed-zstd" => PackPolicy::CompressedFull,
                "packed-delta" => PackPolicy::DeltaOnly,
                "packed-delta-zstd" => PackPolicy::CompressedDelta,
                _ => PackPolicy::Adaptive,
            };
            let wants_delta = matches!(
                policy,
                PackPolicy::DeltaOnly | PackPolicy::CompressedDelta | PackPolicy::Adaptive
            );
            let mut store = PackStore::open(work.join("pack")).expect("pack");
            for revision in &revisions {
                let mut files = Vec::new();
                walk(revision, revision, &mut files);
                let mut current: BTreeMap<String, ObjectId> = BTreeMap::new();
                for (name, bytes) in files {
                    logical += bytes.len() as u64;
                    objects += 1;
                    let base = if wants_delta {
                        previous.get(&name).copied()
                    } else {
                        None
                    };
                    let (id, _encoding) = store.put_with(&bytes, base, policy).expect("put");
                    current.insert(name, id);
                }
                previous = current;
            }
            store.flush().expect("flush");
            max_depth = store.max_depth();
            deltas = store.delta_count();
            compressed = store.compressed_count();
            payload_bytes = store.payload_bytes();
        }
        other => panic!("unknown arm {other}"),
    }

    let insert_ns = started.elapsed().as_nanos();
    let verify_started = Instant::now();
    let mut verified = 0usize;
    if arm.starts_with("packed") {
        let mut store = PackStore::open(work.join("pack")).expect("pack reopen");
        let ids: Vec<ObjectId> = fs::read_to_string(work.join("pack").join("index.txt"))
            .expect("index")
            .lines()
            .filter_map(|line| ObjectId::parse(line.split_whitespace().next()?))
            .collect();
        for id in ids {
            store.get(&id).expect("verify");
            verified += 1;
        }
    } else {
        for entry in fs::read_dir(&work).expect("work").flatten() {
            let path = entry.path();
            if path.extension().map(|ext| ext == "zst").unwrap_or(false) {
                continue;
            }
            if let Ok(bytes) = fs::read(&path) {
                let _ = ObjectId::of(&bytes);
                verified += 1;
            }
        }
    }
    let verify_ns = verify_started.elapsed().as_nanos();
    let physical = allocated(&work);

    println!(
        "{{\"arm\":\"{arm}\",\"revisions\":{},\"objects\":{objects},\"logical_bytes\":{logical},\
                  \"physical_bytes\":{physical},\"deltas\":{deltas},\"compressed\":{compressed},
         \"payload_bytes\":{payload_bytes},\"max_depth_probe\":{max_depth},
\
         \"insert_ns\":{insert_ns},\"reconstruct_ns\":{verify_ns},\"verified\":{verified},\
         \"ratio\":{:.4}}}",
        revisions.len(),
        physical as f64 / logical.max(1) as f64
    );
}
