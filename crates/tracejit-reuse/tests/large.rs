//! Large-instance solver agreement. This test exists because the scaling pass once reported a zero
//! value on a connected layered network: the independent implementations disagreed at scale.

use tracejit_reuse::flow::{dinic, push_relabel};
use tracejit_reuse::graph::{Network, Rng};

fn layered(rng: &mut Rng, layers: usize, width: usize, degree: usize, cap_max: u64) -> Network {
    let n = (layers - 1) * width + 1;
    let mut net = Network::new(n);
    for layer in 0..layers.saturating_sub(2) {
        for slot in 0..width {
            let tail = layer * width + slot;
            for _ in 0..degree {
                let head = (layer + 1) * width + rng.below(width as u64) as usize;
                net.add_arc(tail as u32, head as u32, rng.range(1, cap_max));
            }
        }
    }
    let last = (layers - 2) * width;
    for slot in 0..width {
        for _ in 0..degree {
            net.add_arc((last + slot) as u32, (n - 1) as u32, rng.range(1, cap_max));
        }
    }
    net
}

#[test]
fn solvers_agree_on_layered_networks() {
    for &(layers, width) in &[(10usize, 10usize), (6, 100), (8, 250)] {
        let mut rng = Rng::new(0xA11CE + (layers * width) as u64);
        let net = layered(&mut rng, layers, width, 3, 1_000_000);
        let (d, df) = dinic(&net, 0, net.n - 1);
        let (p, pf) = push_relabel(&net, 0, net.n - 1);
        eprintln!(
            "layers={layers} width={width} n={} m={} dinic={d} push_relabel={p}",
            net.n,
            net.arc_count()
        );
        assert_eq!(d, p, "solvers disagree");
        assert_eq!(net.value(&df).max(0) as u128, d);
        assert_eq!(net.value(&pf).max(0) as u128, p);
        assert!(net.is_feasible(&df, 0, net.n - 1));
        assert!(net.is_feasible(&pf, 0, net.n - 1));
    }
}
