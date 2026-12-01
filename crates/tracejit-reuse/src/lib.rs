//! Isolated research crate: exact optimality certificates for dynamic maximum flow.
//!
//! This crate is deliberately not a dependency of `tracejit-core` or `tracejit-cli`. It exists to
//! test whether maintaining mathematical optimality certificates across changing instances can
//! beat mature dynamic algorithms. The engine's correctness contract is unrelated and unchanged.

pub mod certificate;
pub mod flow;
pub mod graph;
pub mod lattice;

pub use certificate::{
    bounds, certify, refresh, verify_decrease, verify_delta, verify_full, verify_portfolio,
    Certificate, Verdict,
};
pub use graph::{Network, Rng, Update};
pub use lattice::{build, cut_survives, greedy_portfolio, optimal_portfolio, Lattice};
