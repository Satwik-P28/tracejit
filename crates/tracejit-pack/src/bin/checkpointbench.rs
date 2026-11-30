//! Checkpoint-placement benchmark over a materialized revision corpus.
//!
//! For every file path, the corpus supplies its chronological contents. Each object is costed two
//! ways — full (zstd-compressed) and adjacent delta (copy/insert, then zstd-compressed) — and each
//! planner is scored through the same `evaluate` accounting, so a storage total is always the sum
//! of representations that actually reconstruct the bytes.
//!
//! Usage: `checkpointbench <corpus> <max-depth>`

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use tracejit_pack::checkpoints::{
    evaluate, plan_delta_if_smaller, plan_every_full, plan_min_storage, plan_penalized,
    plan_periodic, plan_read_cost_threshold, Costs, Plan,
};
use tracejit_pack::{encode_delta, ZSTD_LEVEL};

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

fn compressed_len(bytes: &[u8]) -> u64 {
    zstd::encode_all(bytes, ZSTD_LEVEL)
        .map(|encoded| encoded.len() as u64)
        .unwrap_or(bytes.len() as u64)
}

fn main() {
    let mut args = std::env::args().skip(1);
    let corpus = PathBuf::from(args.next().expect("corpus"));
    let max_depth: u16 = args.next().expect("max depth").parse().expect("depth");

    let mut revisions: Vec<PathBuf> = fs::read_dir(&corpus)
        .expect("corpus")
        .flatten()
        .map(|entry| entry.path())
        .filter(|path| path.is_dir())
        .collect();
    revisions.sort();

    // Per file path, chronological costs. A path absent from a revision simply contributes
    // nothing there; its chain resumes at its next appearance, which keeps every chain adjacent
    // in the same file's history rather than across unrelated files.
    let mut chains: BTreeMap<String, Vec<Vec<u8>>> = BTreeMap::new();
    let mut logical = 0u64;
    for revision in &revisions {
        let mut files = Vec::new();
        walk(revision, revision, &mut files);
        for (name, bytes) in files {
            logical += bytes.len() as u64;
            chains.entry(name).or_default().push(bytes);
        }
    }

    let mut groups: Vec<Vec<Costs>> = Vec::new();
    for contents in chains.values() {
        if contents.len() < 2 {
            continue;
        }
        let mut costs = Vec::with_capacity(contents.len());
        for (index, bytes) in contents.iter().enumerate() {
            let full = compressed_len(bytes);
            let delta = if index == 0 {
                None
            } else {
                let encoded = encode_delta(&contents[index - 1], bytes);
                Some(compressed_len(&encoded))
            };
            costs.push(Costs { full, delta });
        }
        groups.push(costs);
    }

    let objects: usize = groups.iter().map(Vec::len).sum();
    let full_bytes: u64 = groups
        .iter()
        .flat_map(|group| group.iter())
        .map(|cost| cost.full)
        .sum();

    let emit = |name: &str, plans: &[Plan]| {
        let stored: u64 = plans.iter().map(|plan| plan.stored_bytes).sum();
        let reads: u64 = plans.iter().map(|plan| plan.read_steps).sum();
        let deepest: u16 = plans.iter().map(|plan| plan.max_depth).max().unwrap_or(0);
        let checkpoints: usize = plans
            .iter()
            .map(|plan| plan.full.iter().filter(|full| **full).count())
            .sum();
        println!(
            "{{\"policy\":\"{name}\",\"max_depth\":{max_depth},\"objects\":{objects},\
             \"logical_bytes\":{logical},\"full_zstd_bytes\":{full_bytes},\
             \"stored_bytes\":{stored},\"ratio\":{:.4},\"read_steps\":{reads},\
             \"mean_depth\":{:.3},\"max_depth_used\":{deepest},\"checkpoints\":{checkpoints}}}",
            stored as f64 / full_bytes.max(1) as f64,
            if objects == 0 {
                0.0
            } else {
                reads as f64 / objects as f64
            }
        );
    };

    emit(
        "C0-every-full",
        &groups
            .iter()
            .map(|group| plan_every_full(group))
            .collect::<Vec<_>>(),
    );
    emit(
        "C1-periodic",
        &groups
            .iter()
            .map(|group| plan_periodic(group, max_depth))
            .collect::<Vec<_>>(),
    );
    emit(
        "C3-delta-if-smaller",
        &groups
            .iter()
            .map(|group| plan_delta_if_smaller(group, max_depth))
            .collect::<Vec<_>>(),
    );
    for lambda in [10u64, 50, 200] {
        emit(
            &format!("C4-read-threshold-lambda{lambda}"),
            &groups
                .iter()
                .map(|group| plan_read_cost_threshold(group, max_depth, lambda))
                .collect::<Vec<_>>(),
        );
    }
    emit(
        "C5-dp-min-storage",
        &groups
            .iter()
            .map(|group| plan_min_storage(group, max_depth))
            .collect::<Vec<_>>(),
    );
    for lambda in [10u64, 50, 200, 1000] {
        let plans: Vec<Plan> = groups
            .iter()
            .map(|group| plan_penalized(group, max_depth, lambda))
            .collect();
        emit(&format!("C5-dp-lambda{lambda}"), &plans);
        // The plans are exact for their objective; re-evaluate them so the printed storage and
        // read counts come from the same accounting as every other row.
        let rechecked: Vec<Plan> = groups
            .iter()
            .zip(plans.iter())
            .map(|(group, plan)| evaluate(group, &plan.full))
            .collect();
        let stored: u64 = rechecked.iter().map(|plan| plan.stored_bytes).sum();
        assert_eq!(
            stored,
            plans.iter().map(|plan| plan.stored_bytes).sum::<u64>()
        );
    }
}
