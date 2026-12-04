//! Priority 5: evaluate admission policies on this pass's measured costs.
//!
//! The policies and their constants come from earlier passes; this example does not fit
//! anything. It builds a session per workload from the *measured* components in
//! `benchmarks/results/pass002/restore/restore-profiled.json` (cold discovery, steady-state
//! hit and direct dispatch, per arm), replays each policy on that session, and prints the
//! cumulative regret against the offline oracle (`Never` if tracing never pays, else trace the
//! first step and hit forever).
//!
//! The sessions are a synthetic repetition of one measured hit, not an authentic trace of a
//! program; the number of invocations (10) is chosen here, not measured. Read the result as
//! "on this cost profile, at 10 invocations", not as a general admission result.
//!
//!     cargo run -p tracejit-core --release --example pass002_admission

use serde_json::Value;
use std::path::PathBuf;
use tracejit_core::{
    compare_policies, prefer_simpler, PolicyOutcome, ResearchPolicy, WorkloadStep,
};

const INVOCATIONS: usize = 10;

fn artifact_path() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../benchmarks/results/pass002/restore/restore-profiled.json")
}

/// One step per invocation: the cold run, then `INVOCATIONS - 1` steady-state hits.
fn session(identity: &str, direct_ns: f64, cold_ns: f64, hit_ns: f64) -> Vec<WorkloadStep> {
    let mut steps = Vec::with_capacity(INVOCATIONS);
    steps.push(WorkloadStep {
        identity: identity.to_owned(),
        eligible: true,
        direct_ns: direct_ns as u64,
        cold_ns: cold_ns as u64,
        hit_ns: hit_ns as u64,
        would_deopt: false,
    });
    for _ in 1..INVOCATIONS {
        steps.push(WorkloadStep {
            identity: identity.to_owned(),
            eligible: true,
            direct_ns: direct_ns as u64,
            cold_ns: cold_ns as u64,
            hit_ns: hit_ns as u64,
            would_deopt: false,
        });
    }
    steps
}

fn outcome_json(outcome: &PolicyOutcome) -> Value {
    serde_json::json!({
        "policy": outcome.policy,
        "total_ns": outcome.total_ns,
        "oracle_ns": outcome.oracle_ns,
        "regret_ns": outcome.regret_ns,
        "traces": outcome.traces,
        "hits": outcome.hits,
        "directs": outcome.directs,
    })
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let path = artifact_path();
    let artifact: Value = serde_json::from_str(&std::fs::read_to_string(&path)?)?;
    let workloads = artifact["workloads"]
        .as_object()
        .ok_or("artifact has no workloads")?;

    let mut report = serde_json::Map::new();
    let mut all_steps = Vec::new();
    for (name, workload) in workloads {
        let arms = &workload["economics"];
        let mut per_arm = serde_json::Map::new();
        for arm in ["baseline", "candidate"] {
            let Some(direct) = arms[arm]["native_execution_ns"].as_f64() else {
                continue;
            };
            let Some(cold) = arms[arm]["cold_discovery_ns"].as_f64() else {
                continue;
            };
            let Some(hit) = arms[arm]["steady_state_reuse_ns"].as_f64() else {
                continue;
            };
            let steps = session(&format!("{name}/{arm}"), direct, cold, hit);
            let outcomes = compare_policies(&steps);
            let chosen = prefer_simpler(&outcomes).map(outcome_json);
            per_arm.insert(
                arm.to_owned(),
                serde_json::json!({
                    "direct_ns": direct,
                    "cold_ns": cold,
                    "hit_ns": hit,
                    "outcomes": outcomes.iter().map(outcome_json).collect::<Vec<_>>(),
                    "chosen": chosen,
                }),
            );
            // The mixed matrix: every workload at its measured candidate cost, so a policy has
            // to win across the mix, not on one workload.
            if arm == "candidate" {
                all_steps.extend(steps);
            }
        }
        report.insert(name.clone(), Value::Object(per_arm));
    }

    let mixed = compare_policies(&all_steps);
    let policies = [
        ResearchPolicy::Never,
        ResearchPolicy::Always,
        ResearchPolicy::CurrentAuto,
        ResearchPolicy::Threshold,
        ResearchPolicy::Ewma,
        ResearchPolicy::ConfidenceBound,
    ]
    .iter()
    .map(|policy| format!("{policy:?}"))
    .collect::<Vec<_>>();
    let summary = serde_json::json!({
        "artifact": path.display().to_string(),
        "invocations": INVOCATIONS,
        "workloads": report,
        "mixed_candidate_costs": mixed.iter().map(outcome_json).collect::<Vec<_>>(),
        "mixed_chosen": prefer_simpler(&mixed).map(outcome_json),
        "hit_cost_floor_ns": tracejit_core::RESEARCH_HIT_COST_FLOOR_NS,
        "policies": policies,
        "caveat": "synthetic repetition of one measured hit; the policy constants come from \
                   earlier passes, so this is a held-out evaluation of those constants, not a \
                   tuning set",
    });
    println!("{}", serde_json::to_string_pretty(&summary)?);
    Ok(())
}
