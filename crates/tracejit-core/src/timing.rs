//! Versioned accounting model for [`PhaseTimings`].
//!
//! Pass 001 found that the flat record is easy to misread. Several of its intervals are not
//! additive with `runtime_ns`: some are captured before it begins, one is captured after it
//! ends, and `process_startup_ns` is derived from a tick-quantized `/proc/self/stat` field
//! rather than measured. Summing them produced a decomposition larger than the wall clock.
//!
//! This module states the interval structure explicitly and checks a record for
//! contradictions: a bucket that claims more than the interval it happened inside, or
//! exclusive buckets that sum to more than the interval they partition (which means at least
//! one was counted twice). Nothing here reinterprets an existing field: a schema 1 record keeps
//! exactly the semantics it was written with, and a schema 2 record only adds the
//! classification and the restoration profile.
//!
//! [`describe`] publishes the classification next to the raw numbers, so a consumer does not
//! have to infer from field names which values may be added and which may not.

use crate::PhaseTimings;
use serde::{Deserialize, Serialize};

/// Schema of the accounting model. 1 is every record written before it existed.
pub const TIMING_SCHEMA: u32 = 2;

/// How one reported duration relates to the others.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TimingClass {
    /// Measured directly around exactly this work.
    Measured,
    /// An inclusive interval that contains other reported buckets.
    Inclusive,
    /// Disjoint work: the exclusive buckets partition their inclusive interval.
    Exclusive,
    /// Derived from a coarse clock source: an upper bound, never a summand.
    Quantized,
}

/// Where one interval sits relative to `runtime_ns`, the hit's own measured interval.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Placement {
    /// Inside `runtime_ns`, so it is part of its decomposition.
    Inside,
    /// Captured before `runtime_ns` began; it extends the wall clock, not the hit.
    Before,
    /// Captured after `runtime_ns` ended; it is additional to it.
    After,
    /// Outside both: neither part of the hit nor an extension of it.
    Outside,
}

/// The classification of one field of [`PhaseTimings`].
pub struct PhaseSpec {
    pub field: &'static str,
    pub class: TimingClass,
    pub placement: Placement,
    /// The field's own value. Carrying the accessor here, rather than matching on `field`
    /// in a second list, means a new field cannot be classified but read as zero: omitting
    /// it is a compile error.
    pub read: fn(&PhaseTimings) -> u64,
}

const fn field_eq(a: &str, b: &str) -> bool {
    let (a, b) = (a.as_bytes(), b.as_bytes());
    if a.len() != b.len() {
        return false;
    }
    let mut i = 0;
    while i < a.len() {
        if a[i] != b[i] {
            return false;
        }
        i += 1;
    }
    true
}

/// The spec for one field, resolved at compile time so a bucket that is not a field of
/// [`PHASES`] does not build.
const fn spec_of(field: &'static str) -> &'static PhaseSpec {
    let mut i = 0;
    while i < PHASES.len() {
        if field_eq(PHASES[i].field, field) {
            return &PHASES[i];
        }
        i += 1;
    }
    panic!("every runtime bucket must be a PHASES field");
}

/// Every measured field of [`PhaseTimings`], with its class and placement.
///
/// `restore` is absent deliberately: it is a nested record that carries its own schema and its
/// own validator, and its `total_ns` is the inclusive interval of `cas_restore_ns`.
pub const PHASES: &[PhaseSpec] = &[
    PhaseSpec {
        field: "process_startup_ns",
        read: |p| p.process_startup_ns,
        class: TimingClass::Quantized,
        placement: Placement::Outside,
    },
    PhaseSpec {
        field: "cli_parse_ns",
        read: |p| p.cli_parse_ns,
        class: TimingClass::Measured,
        placement: Placement::Before,
    },
    PhaseSpec {
        field: "identity_prepare_ns",
        read: |p| p.identity_prepare_ns,
        class: TimingClass::Measured,
        placement: Placement::Before,
    },
    PhaseSpec {
        field: "cache_prepare_ns",
        read: |p| p.cache_prepare_ns,
        class: TimingClass::Measured,
        placement: Placement::Before,
    },
    PhaseSpec {
        field: "sqlite_open_ns",
        read: |p| p.sqlite_open_ns,
        class: TimingClass::Measured,
        placement: Placement::Before,
    },
    PhaseSpec {
        field: "sqlite_schema_ns",
        read: |p| p.sqlite_schema_ns,
        class: TimingClass::Measured,
        placement: Placement::Before,
    },
    PhaseSpec {
        field: "lookup_key_ns",
        read: |p| p.lookup_key_ns,
        class: TimingClass::Measured,
        placement: Placement::Before,
    },
    PhaseSpec {
        field: "sqlite_query_ns",
        read: |p| p.sqlite_query_ns,
        class: TimingClass::Measured,
        placement: Placement::Before,
    },
    PhaseSpec {
        field: "restore_recovery_ns",
        read: |p| p.restore_recovery_ns,
        class: TimingClass::Measured,
        placement: Placement::Before,
    },
    PhaseSpec {
        field: "record_decode_ns",
        read: |p| p.record_decode_ns,
        class: TimingClass::Measured,
        placement: Placement::Inside,
    },
    PhaseSpec {
        field: "guard_validation_ns",
        read: |p| p.guard_validation_ns,
        class: TimingClass::Measured,
        placement: Placement::Inside,
    },
    PhaseSpec {
        field: "guard_recheck_ns",
        read: |p| p.guard_recheck_ns,
        class: TimingClass::Measured,
        placement: Placement::Inside,
    },
    PhaseSpec {
        field: "cas_restore_ns",
        read: |p| p.cas_restore_ns,
        class: TimingClass::Inclusive,
        placement: Placement::Inside,
    },
    PhaseSpec {
        field: "stdio_replay_ns",
        read: |p| p.stdio_replay_ns,
        class: TimingClass::Measured,
        placement: Placement::Inside,
    },
    PhaseSpec {
        field: "decision_persist_ns",
        read: |p| p.decision_persist_ns,
        class: TimingClass::Measured,
        placement: Placement::After,
    },
    PhaseSpec {
        field: "present_ns",
        read: |p| p.present_ns,
        class: TimingClass::Measured,
        placement: Placement::Outside,
    },
];

/// The buckets that partition `runtime_ns` as disjoint, exclusive intervals.
pub const RUNTIME_BUCKETS: [&PhaseSpec; 5] = [
    spec_of("record_decode_ns"),
    spec_of("guard_validation_ns"),
    spec_of("guard_recheck_ns"),
    spec_of("cas_restore_ns"),
    spec_of("stdio_replay_ns"),
];

/// One duration with its classification.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct TimingBucket {
    pub field: String,
    pub class: TimingClass,
    pub placement: Placement,
    pub ns: u64,
}

/// A contradiction inside one timing record.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(tag = "defect", rename_all = "snake_case")]
pub enum TimingDefect {
    /// A bucket inside `runtime_ns` claims more time than the hit itself.
    BucketExceedsRuntime {
        field: String,
        ns: u64,
        runtime_ns: u128,
    },
    /// The exclusive buckets sum to more than `runtime_ns`, so at least one was counted twice.
    ExclusiveSumExceedsRuntime {
        exclusive_sum_ns: u64,
        runtime_ns: u128,
    },
    /// The nested restoration profile claims more than the `cas_restore_ns` it happened in.
    RestoreExceedsCasRestore {
        restore_total_ns: u64,
        cas_restore_ns: u64,
    },
    /// The restoration profile contradicts itself.
    RestoreTimingDefects {
        defects: Vec<tracejit_cache::RestoreTimingDefect>,
    },
}

/// The checked accounting of one record.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TimingAudit {
    pub schema: u32,
    pub exclusive_sum_ns: u64,
    pub residual_ns: u64,
    pub defects: Vec<TimingDefect>,
}

impl TimingAudit {
    pub fn consistent(&self) -> bool {
        self.defects.is_empty()
    }
}

/// The published decomposition: raw numbers plus the classification a consumer needs.
///
/// `inside` are the buckets that decompose `runtime_ns`, `outside` are measured values that are
/// not part of it, and `residual_ns` is what no inside bucket explains. `not_additive` names
/// the fields that must never be summed into `runtime_ns`; `process_startup_ns` is one of them
/// because it is a quantized upper bound.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct TimingBreakdown {
    pub schema: u32,
    pub runtime_ns: u128,
    pub inside: Vec<TimingBucket>,
    pub outside: Vec<TimingBucket>,
    pub exclusive_sum_ns: u64,
    pub residual_ns: u64,
    pub not_additive: Vec<String>,
    /// Fields that had not happened when the report was produced, so their zero is *not* a
    /// measurement and they are omitted from `inside` and `outside`.
    pub not_measured: Vec<String>,
    pub defects: Vec<TimingDefect>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub restore: Option<tracejit_cache::RestoreTimings>,
}

/// The exclusive, disjoint buckets inside `runtime_ns`.
pub fn exclusive_sum_ns(phases: &PhaseTimings) -> u64 {
    RUNTIME_BUCKETS
        .iter()
        .map(|spec| (spec.read)(phases))
        .fold(0_u64, u64::saturating_add)
}

/// Check one record against the interval structure it claims.
pub fn validate(runtime_ns: u128, phases: &PhaseTimings) -> TimingAudit {
    let mut defects = Vec::new();
    for spec in RUNTIME_BUCKETS {
        let ns = (spec.read)(phases);
        if u128::from(ns) > runtime_ns {
            defects.push(TimingDefect::BucketExceedsRuntime {
                field: spec.field.to_owned(),
                ns,
                runtime_ns,
            });
        }
    }
    let sum = exclusive_sum_ns(phases);
    if u128::from(sum) > runtime_ns {
        defects.push(TimingDefect::ExclusiveSumExceedsRuntime {
            exclusive_sum_ns: sum,
            runtime_ns,
        });
    }
    if let Some(restore) = &phases.restore {
        if restore.measured {
            if u128::from(restore.total_ns) > u128::from(phases.cas_restore_ns) {
                defects.push(TimingDefect::RestoreExceedsCasRestore {
                    restore_total_ns: restore.total_ns,
                    cas_restore_ns: phases.cas_restore_ns,
                });
            }
            let nested = restore.defects();
            if !nested.is_empty() {
                defects.push(TimingDefect::RestoreTimingDefects { defects: nested });
            }
        }
    }
    TimingAudit {
        schema: phases.schema,
        exclusive_sum_ns: sum,
        residual_ns: u64::try_from(runtime_ns)
            .unwrap_or(u64::MAX)
            .saturating_sub(sum),
        defects,
    }
}

/// Publish the classification next to the raw numbers, never folding a quantized value in.
pub fn describe(runtime_ns: u128, phases: &PhaseTimings) -> TimingBreakdown {
    describe_with(runtime_ns, phases, &[])
}

/// [`describe`], omitting the fields that had not happened when the report was produced.
///
/// A field that is still running (the presentation that prints the JSON itself) has no value
/// yet; reporting its zero would be the "unavailable as zero" trap this module exists to
/// avoid, so it is listed in `not_measured` and left out of the bucket lists.
pub fn describe_with(
    runtime_ns: u128,
    phases: &PhaseTimings,
    not_measured_fields: &[&str],
) -> TimingBreakdown {
    let audit = validate(runtime_ns, phases);
    let mut inside = Vec::new();
    let mut outside = Vec::new();
    let mut not_additive = Vec::new();
    let mut not_measured = Vec::new();
    for spec in PHASES {
        if not_measured_fields.contains(&spec.field) {
            // Unmeasured is not the same as outside the hit interval: keep the two lists
            // disjoint, so a consumer that builds a decomposition is not told a measured
            // field is excluded from it.
            not_measured.push(spec.field.to_owned());
            continue;
        }
        let bucket = TimingBucket {
            field: spec.field.to_owned(),
            class: spec.class,
            placement: spec.placement,
            ns: (spec.read)(phases),
        };
        match spec.placement {
            Placement::Inside => inside.push(bucket),
            _ => outside.push(bucket),
        }
        if !matches!(spec.placement, Placement::Inside) {
            not_additive.push(spec.field.to_owned());
        }
    }
    TimingBreakdown {
        schema: phases.schema,
        runtime_ns,
        inside,
        outside,
        exclusive_sum_ns: audit.exclusive_sum_ns,
        residual_ns: audit.residual_ns,
        not_additive,
        not_measured,
        defects: audit.defects,
        restore: phases.restore.clone(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn consistent_record() -> PhaseTimings {
        PhaseTimings {
            schema: TIMING_SCHEMA,
            process_startup_ns: 8_367_207,
            cli_parse_ns: 780_000,
            cache_prepare_ns: 100_000,
            sqlite_query_ns: 400_000,
            record_decode_ns: 200_000,
            guard_validation_ns: 900_000,
            cas_restore_ns: 3_000_000,
            stdio_replay_ns: 40_000,
            decision_persist_ns: 12_000,
            present_ns: 60_000,
            ..PhaseTimings::default()
        }
    }

    #[test]
    fn a_legacy_record_deserializes_as_schema_one() {
        // A record written before the schema existed has every field it had then, and no
        // `schema`. Additive fields must default, and no existing field is reinterpreted.
        let mut legacy = serde_json::to_value(consistent_record()).unwrap();
        let object = legacy.as_object_mut().unwrap();
        object.remove("schema");
        object.remove("restore_recovery_ns");
        object.insert("cas_restore_ns".into(), serde_json::json!(5));
        let legacy: PhaseTimings = serde_json::from_value(legacy).unwrap();
        assert_eq!(legacy.schema, 1, "a record without a schema is schema 1");
        assert_eq!(legacy.restore_recovery_ns, 0);
        assert!(legacy.restore.is_none());
        assert_eq!(
            legacy.cas_restore_ns, 5,
            "no existing field is reinterpreted"
        );
    }

    #[test]
    fn a_versioned_record_round_trips() {
        let record = PhaseTimings {
            schema: TIMING_SCHEMA,
            restore_recovery_ns: 4_000,
            restore: Some(tracejit_cache::RestoreTimings {
                schema: tracejit_cache::RESTORE_TIMING_SCHEMA,
                measured: true,
                path: Some(tracejit_cache::RestorePath::AtomicSingle),
                total_ns: 1_000,
                staging_ns: 400,
                apply_ns: 100,
                ..tracejit_cache::RestoreTimings::default()
            }),
            ..consistent_record()
        };
        let bytes = serde_json::to_vec(&record).unwrap();
        let decoded: PhaseTimings = serde_json::from_slice(&bytes).unwrap();
        assert_eq!(decoded.schema, TIMING_SCHEMA);
        assert_eq!(decoded.restore_recovery_ns, 4_000);
        let restore = decoded.restore.expect("the nested profile survives");
        assert!(restore.measured);
        assert_eq!(
            restore.path,
            Some(tracejit_cache::RestorePath::AtomicSingle)
        );
    }

    #[test]
    fn the_breakdown_never_adds_the_quantized_startup() {
        let phases = consistent_record();
        let runtime_ns = 4_200_000_u128;
        let breakdown = describe(runtime_ns, &phases);
        assert!(breakdown.defects.is_empty(), "{:?}", breakdown.defects);
        assert!(breakdown
            .not_additive
            .iter()
            .any(|f| f == "process_startup_ns"));
        assert!(breakdown
            .outside
            .iter()
            .any(|b| b.field == "process_startup_ns" && b.class == TimingClass::Quantized));
        assert!(
            !breakdown
                .inside
                .iter()
                .any(|b| b.field == "process_startup_ns"),
            "a quantized bound is not part of the hit's decomposition"
        );
        assert_eq!(breakdown.exclusive_sum_ns, 4_140_000);
        assert_eq!(breakdown.residual_ns, 60_000);
        assert!(
            u128::from(breakdown.exclusive_sum_ns) <= runtime_ns,
            "the decomposition never exceeds the measured interval"
        );
    }

    #[test]
    fn a_bucket_larger_than_the_runtime_is_a_defect() {
        let mut phases = consistent_record();
        phases.cas_restore_ns = 9_000_000;
        let audit = validate(4_200_000, &phases);
        assert!(audit.defects.iter().any(|defect| matches!(
            defect,
            TimingDefect::BucketExceedsRuntime {
                field,
                ..
            } if field == "cas_restore_ns"
        )));
        assert!(!audit.consistent());
    }

    #[test]
    fn a_double_counted_record_is_a_defect() {
        // The restore interval is already inside `cas_restore_ns`; adding the restore's own
        // total to the runtime again is the double count the validator must catch.
        let mut phases = consistent_record();
        phases.guard_validation_ns = 3_000_000;
        let audit = validate(4_200_000, &phases);
        assert!(audit
            .defects
            .iter()
            .any(|defect| matches!(defect, TimingDefect::ExclusiveSumExceedsRuntime { .. })));
    }

    #[test]
    fn a_restore_profile_larger_than_its_cas_interval_is_a_defect() {
        let mut phases = consistent_record();
        phases.restore = Some(tracejit_cache::RestoreTimings {
            measured: true,
            total_ns: 5_000_000,
            ..tracejit_cache::RestoreTimings::default()
        });
        let audit = validate(4_200_000, &phases);
        assert!(audit
            .defects
            .iter()
            .any(|defect| matches!(defect, TimingDefect::RestoreExceedsCasRestore { .. })));
    }

    #[test]
    fn an_unmeasured_restore_profile_is_not_checked() {
        let mut phases = consistent_record();
        phases.restore = Some(tracejit_cache::RestoreTimings::default());
        assert!(validate(4_200_000, &phases).consistent());
    }

    #[test]
    fn every_phase_is_classified_and_no_field_is_dropped() {
        // `--json` prints while the presentation is still running, so `present_ns` is not
        // measured yet. It must be named as such, not reported as a zero, and it must not
        // appear in the buckets. Every other field is classified exactly once.
        let breakdown = describe_with(4_200_000, &consistent_record(), &["present_ns"]);
        assert_eq!(breakdown.not_measured, vec!["present_ns".to_owned()]);
        assert!(breakdown
            .inside
            .iter()
            .chain(breakdown.outside.iter())
            .all(|bucket| bucket.field != "present_ns"));
        let classified = breakdown.inside.len() + breakdown.outside.len();
        assert_eq!(classified, super::PHASES.len() - 1);
        assert!(!breakdown.not_additive.iter().any(|f| f == "present_ns"));
    }
}
