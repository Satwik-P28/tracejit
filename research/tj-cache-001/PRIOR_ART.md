# TJ-CACHE-001 — prior-art screen (frozen before any enumeration)

Every item below was checked against a primary record (publisher page, author PDF, project
documentation or source). Items I could not verify are marked **unverified** and are not
used as support anywhere in this study. Three premises of the work order did not survive
the screen; they are corrected in §5.

## 1. File caching in build systems, and their eviction policies

| system | limit | eviction rule | online? | optimality claim |
| --- | --- | --- | --- | --- |
| ccache 4.6.3–4.12 | `max_size` (default 5 GiB), `max_files` | approximate LRU on file **mtime**; a hit updates mtime; only a subset of the 16 subdirectories is scanned per automatic cleanup ([manual](https://ccache.dev/manual/4.12.html), [4.6.3](https://ccache.dev/manual/4.6.3.html)) | yes | none |
| sccache | `SCCACHE_CACHE_SIZE` (default 10 GB) | in-process LRU disk cache; on insert, removes LRU entries until the new entry fits ([docs](https://github.com/mozilla/sccache/blob/main/docs/Local.md), [source](https://github.com/mozilla/sccache/blob/main/src/lru_disk_cache/mod.rs)) | yes | none |
| Bazel ≥ 7.4 / 8.x | `--disk_cache_gc_max_size`, `--disk_cache_gc_max_age` | entries sorted by **mtime ascending**, oldest deleted first, in an idle background GC ([docs](https://bazel.build/remote/caching), [DiskCacheGarbageCollector](https://github.com/bazelbuild/bazel/blob/master/src/main/java/com/google/devtools/build/lib/remote/disk/DiskCacheGarbageCollector.java)). Before 7.4 there was no built-in eviction at all. Remote caches: Bazel deletes nothing; the server decides ([ACM Queue 16(4), 2018](https://queue.acm.org/doi/full/10.1145/3277539.3287302)) | yes | none |
| BuildXL | quotas per content store | content store: space quota / time retention; memoisation store: **LRU + TTL** extended by reads ([Cache README](https://github.com/microsoft/BuildXL/blob/main/Public/Src/Cache/README.md)) | yes | none |
| Firebuild 0.8.6 | `max_cache_size` 20 GB, explicitly **not a hard limit** | at end of build, remove unusable entries first, then LRU until 20 % under the limit ([firebuild.conf](https://github.com/firebuild/firebuild/blob/master/etc/firebuild.conf)) | yes | none |
| Nix | none in Nix itself | local store GC is **reachability** from roots, not recency; binary caches are the operator's policy (Cachix: last-accessed sort; Attic: LRU) ([nix-collect-garbage](https://nix.dev/manual/nix/stable/command-ref/nix-collect-garbage.html), [Cachix GC](https://docs.cachix.org/garbage-collection.html)) | yes | none |
| Buck2 / DICE | `eviction_policy` = `on_idle` / `on_memory_pressure`, each `default` or `LRU` | in-memory incremental values are paged out; DICE states that a lookup may always return `Unknown`, so "every form of forgetting [is] trivially sound" ([incrementality.md](https://github.com/facebook/buck2/blob/main/dice/docs/incrementality.md), [storage.rs](https://github.com/meta/buck2/blob/main/dice/dice/src/storage.rs)) | yes | none |

Every deployed build cache in the screen is **online** and **claims no optimality**. None
of them takes a known future workload as input, and none answers "which outputs should this
budget keep".

**Academic theory of build caching and recomputation.**

- A. Mokhov, N. Mitchell, S. Peyton Jones, "Build systems à la carte", *PACMPL* 2(ICFP),
  art. 79, 2018, [doi:10.1145/3236774](https://doi.org/10.1145/3236774); journal version
  *JFP* 30, e11, 2020, [doi:10.1017/S0956796820000088](https://doi.org/10.1017/S0956796820000088).
  The journal version names eviction of stored values as future engineering work and gives
  **no** optimality result and **no** disk-budget algorithm.
- S. Erdweg, M. Lichter, M. Weiel, "A sound and optimal incremental build system with
  dynamic dependencies", *OOPSLA* 2015, [doi:10.1145/2814270.2814316](https://doi.org/10.1145/2814270.2814316).
  Its optimality is about **which builders to re-execute** given the previous dependency
  graph, not about which outputs to retain under a budget.
- U. A. Acar, *Self-Adjusting Computation*, CMU-CS-05-129, 2005
  ([pdf](https://csd.cmu.edu/sites/default/files/phd-thesis/CMU-CS-05-129.pdf));
  M. Hammer, K. Y. Phang, M. Hicks, J. S. Foster, "Adapton", *PLDI* 2014,
  [doi:10.1145/2594291.2594324](https://doi.org/10.1145/2594291.2594324). Both are about
  incremental maintenance, not budgeted retention.

## 2. Memoisation and checkpoint selection under a storage bound

- A. Griewank, "Achieving logarithmic growth of temporal and spatial complexity in reverse
  automatic differentiation", *Optim. Methods Softw.* 1(1):35–54, 1992,
  [doi:10.1080/10556789208805505](https://doi.org/10.1080/10556789208805505). Binomial
  ("Revolve") checkpointing for a chain of `l` equal-cost steps with `c` slots.
- J. Grimm, L. Pottier, N. Rostaing-Schmidt, "Optimal time and minimum space–time product
  for reversing a certain class of programs", in *Computational Differentiation*, SIAM
  1996, pp. 161–172 ([HAL RR-2794](https://inria.hal.science/inria-00073896v1)): the
  binomial scheme is **optimal** for the chain. Cited as the optimality proof by
  A. Griewank, A. Walther, *ACM TOMS* 26(1):19–45, 2000,
  [doi:10.1145/347837.347846](https://dl.acm.org/doi/10.1145/347837.347846).
- G. Aupy, J. Herrmann, P. Hovland, Y. Robert, "Optimal multistage algorithm for adjoint
  computation", *SIAM J. Sci. Comput.* 38(3):C232–C255, 2016,
  [doi:10.1137/15M1019222](https://doi.org/10.1137/15M1019222): exact `O(l²)` DP for a
  chain with two storage levels. **Correction to a common belief:** these authors prove
  *polynomial-time optimality* on chains, not NP-hardness.
- U. Naumann, "Call tree reversal is NP-complete", in *Advances in Automatic
  Differentiation*, LNCSE 64, Springer 2008, pp. 13–22,
  [doi:10.1007/978-3-540-68942-3_2](https://link.springer.com/chapter/10.1007/978-3-540-68942-3_2):
  minimising the work of a reversal of a call tree under a memory bound is NP-complete
  (reduction from Vertex Cover).
- U. Naumann, "DAG reversal is NP-complete", *J. Discrete Algorithms* 7(4):402–410, 2009,
  [doi:10.1016/j.jda.2008.09.008](https://www.sciencedirect.com/science/article/pii/S1570866708000737):
  "Given a DAG and two integers `C`, `MEM > 0`, is there a data-flow reversal that uses at
  most `MEM` memory units and yields computational cost `COST ≤ C`?" is NP-complete. This
  is the closest published relative of BMD: a memory bound, a cost bound, a general DAG.
- Practice solves it by MILP, not exactly in polynomial time: P. Jain et al., "Checkmate",
  *MLSys* 2020 ([pdf](https://proceedings.mlsys.org/paper_files/paper/2020/file/0b816ae8f06f8dd3543dc3d9ef196cab-Paper.pdf)),
  two-phase LP rounding with **no worst-case guarantee and a possible budget violation**;
  O. Bartan et al., "Moccasin", *ICML* 2023.
- Bi-criteria, not budgeted-optimal: R. Kumar, M. Purohit, Z. Svitkina, E. Vee, J. Wang,
  "Efficient rematerialization for deep networks", *NeurIPS* 2019
  ([pdf](https://proceedings.neurips.cc/paper_files/paper/2019/file/ffe10334251de1dc98339d99ae4743ba-Paper.pdf)):
  for treewidth `k`, a schedule with `O(kn log k)` work and `O(k log n)` peak memory. That
  is a different trade-off from "minimum cost subject to `budget ≤ B`".
- Fault-tolerance checkpointing (a **different** problem: no memory bound) is also hard in
  general: Y. Robert, F. Vivien, D. Zaidouni, *DSN-W* 2012,
  [doi:10.1109/DSNW.2012.6264675](https://doi.org/10.1109/DSNW.2012.6264675), strongly
  NP-complete; exact `O(n³)` DP on a chain by S. Toueg, Ö. Babaoglu, *SIAM J. Comput.*
  13(3):630–649, 1984, [doi:10.1137/0213039](https://epubs.siam.org/doi/10.1137/0213039).
  This line must not be mixed with §2's memory-bounded line.

## 3. Pebbling games, space bounds, treewidth and pathwidth

- **Register sufficiency.** R. Sethi, "Complete register allocation problems", *SIAM J.
  Comput.* 4(3):226–248, 1975, [doi:10.1137/0204020](https://epubs.siam.org/doi/10.1137/0204020):
  deciding whether a DAG can be computed with `k` registers and **no stores to memory** is
  NP-complete. Garey–Johnson [PO1]. A 1974 Sethi paper could not be verified; the verified
  record is 1975.
- **Black pebble game.** J. R. Gilbert, T. Lengauer, R. E. Tarjan, "The pebbling problem is
  complete in polynomial space", *SIAM J. Comput.* 9(3):513–524, 1980,
  [doi:10.1137/0209038](https://epubs.siam.org/doi/10.1137/0209038): deciding whether a
  single-sink DAG of in-degree ≤ 2 can be black-pebbled with `s` pebbles is PSPACE-complete.
- **Black-white pebble game.** P. Hertel, T. Pitassi, "The PSPACE-completeness of black-white
  pebbling", *SIAM J. Comput.* 39(6):2622–2682, 2010
  ([pdf](http://www.cs.toronto.edu/~toni/Papers/bw-pebbling-pspace.pdf)); FOCS 2007. The
  result needs **unbounded fan-in**; bounded in-degree is still open. One-shot black-white
  is only NP-complete (T. Lengauer, *Acta Informatica*, 1981,
  [doi:10.1007/BF00264496](https://link.springer.com/article/10.1007/BF00264496)).
- **Red-blue pebble game.** J.-W. Hong, H. T. Kung, "I/O complexity: the red-blue pebble
  game", *STOC* 1981, [doi:10.1145/800076.802486](https://dl.acm.org/doi/10.1145/800076.802486):
  asymptotic I/O lower bounds per algorithm. Complexity of the trade-off itself:
  E. D. Demaine, Q. C. Liu, "Red-blue pebble game: complexity of computing the trade-off
  between cache size and memory transfers", *SPAA* 2018,
  [doi:10.1145/3210377.3210387](https://dl.acm.org/doi/10.1145/3210377.3210387): PSPACE-complete;
  NP-complete with deletions forbidden; W[1]-hard in the number of transitions.
- **Approximation of pebbling.** Chan, Lauria, Nordström, Vinyals, *FOCS* 2015: PSPACE-hard
  to approximate the pebbling price within any additive constant. Austrin, Pitassi, Wu,
  *APPROX/RANDOM* 2012 and *JAIR* 49, 2014: one-shot black and black-white pebbling admit an
  `O(√log n · log n)` approximation and are SSE-hard within any constant.
- **Space bounds.** J. E. Hopcroft, W. J. Paul, L. G. Valiant, "On time versus space",
  *J. ACM* 24(2):332–337, 1977, [doi:10.1145/322003.322015](https://dl.acm.org/doi/10.1145/322003.322015):
  for each fixed in-degree, `O(n/log n)` pebbles suffice. W. J. Paul, R. E. Tarjan,
  J. R. Celoni, *STOC* 1976: that bound is tight up to a constant.
  T. Lengauer, R. E. Tarjan, "Asymptotically tight bounds on time-space trade-offs in a
  pebble game", *J. ACM* 29(4):1087–1130, 1982,
  [doi:10.1145/322344.322354](https://dl.acm.org/doi/10.1145/322344.322354): `T = S·2^{2^{Θ(N/S)}}`
  for general DAGs — space and time trade off, but only asymptotically and on constructed
  families.
- **Treewidth and pathwidth.** H. L. Bodlaender, "A partial k-arboretum of graphs with
  bounded treewidth", *Theoret. Comput. Sci.* 209:1–45, 1998
  ([pdf](https://cgi.di.uoa.gr/~sgk/teaching/GT/Bodlaender98-bt.pdf)), Thm 2: `pw(G) ≤ k`
  iff the minimum progressive black pebble demand **over all orientations** is ≤ `k+1`. So
  pathwidth is the *orientation-minimised* version of register sufficiency; for a **given**
  DAG the two are not equal.
  H. L. Bodlaender, J. R. Gilbert, H. Hafsteinsson, T. Kloks, "Approximating treewidth,
  pathwidth, and minimum elimination tree height", *J. Algorithms* 18(2):238–255, 1995,
  [doi:10.1006/jagm.1995.1009](https://doi.org/10.1006/jagm.1995.1009); preliminary version
  *WG* 1991, LNCS 570, pp. 1–12. `O(log n)` and `O(log² n)` approximations, and no absolute
  approximation unless P = NP. **This paper contains no pebbling result.**

## 4. Offline caching with a known future

- L. A. Belady, "A study of replacement algorithms for a virtual-storage computer", *IBM
  Systems Journal* 5(2):78–101, 1966,
  [doi:10.1147/sj.52.0078](https://dl.acm.org/doi/10.1147/sj.52.0078): MIN, which needs the
  whole reference string in advance.
- R. L. Mattson, J. Gecsei, D. R. Slutz, I. L. Traiger, "Evaluation techniques for storage
  hierarchies", *IBM Systems Journal* 9(2):78–117, 1970,
  [doi:10.1147/sj.92.0078](https://dl.acm.org/doi/10.1147/sj.92.0078): the optimality proof
  (their OPT) for equal-size pages with unit fetch cost. A short modern proof:
  B. Van Roy, 2010 ([pdf](https://web.stanford.edu/~bvr/pubs/paging.pdf)).
- D. D. Sleator, R. E. Tarjan, "Amortized efficiency of list update and paging rules",
  *CACM* 28(2):202–208, 1985,
  [doi:10.1145/2786.2793](https://dl.acm.org/doi/10.1145/2786.2793): LRU is
  `k/(k−h+1)`-competitive against the offline optimum, and no deterministic online paging
  algorithm is better. Online, equal size, unit cost.
- **Weighted caching (unit size, arbitrary fetch cost): offline is polynomial.** Standard
  min-cost-flow formulation; stated in N. Buchbinder, J. Naor et al., "Caching with time
  windows", *STOC* 2020 ([pdf](https://users.cs.duke.edu/~debmalya/papers/stoc20-caching.pdf)).
  I could not verify one canonical primary paper for the flow algorithm itself.
- **Variable-size caching: offline is strongly NP-hard.** M. Chrobak, G. J. Woeginger,
  K. Makino, H. Xu, "Caching is hard — even in the fault model", *Algorithmica*
  63(4):781–794, 2012 ([doi:10.1007/s00453-011-9502-9](https://link.springer.com/article/10.1007/s00453-011-9502-9)):
  strong NP-completeness for all four variants of multi-size caching, fault and bit models,
  forced and optional caching. Strengthened to page sizes `{1,2,3}` by L. Folwarczný,
  J. Sgall, *Algorithmica* 79(2):319–339, 2017
  ([arXiv:1506.07905](https://arxiv.org/abs/1506.07905)).
- **Approximation for general caching.** Best published offline ratio is **4**, by
  A. Bar-Noy, R. Bar-Yehuda, A. Freund, J. Naor, B. Schieber, "A unified approach to
  approximating resource allocation and scheduling", *J. ACM* 48(5):1069–1090, 2001,
  [doi:10.1145/502102.502107](https://dl.acm.org/doi/10.1145/502102.502107) (local ratio;
  preliminary version STOC 2000, pp. 735–744). An earlier draft of this screen gave the venue
  as *J. Algorithms* 38, which does not match the record; `O(log k)` by S. Irani, *STOC* 1997
  (OFMA); `O(log(M+C))` by S. Albers,
  S. Arora, S. Khanna, *SODA* 1999; `O(1)` with constant-factor extra memory. No FPTAS,
  because the problem is strongly NP-hard. Bounds without an exact algorithm:
  D. S. Berger, N. Beckmann, M. Harchol-Balter, "Practical bounds on optimal caching with
  variable object sizes", *SIGMETRICS/POMACS* 2(2), 2018,
  [doi:10.1145/3224427](https://dl.acm.org/doi/10.1145/3224427).

## 5. Premises of the work order that the screen did not support

1. **"Bounded treewidth implies a bounded pebbling number."** False as stated. The complete
   binary tree with edges toward the root has treewidth 1 and black pebbling price exactly
   `h+2` for height `h` (Nordström's survey, §4.2), so the pebbling number is unbounded while
   the treewidth is 1. Its pathwidth is **not** 1: `pw(T_h) = ⌈h/2⌉`. Revision 1 wrote
   `tw = pw = 1`, which was wrong; the refutation needs only `tw = 1`. The defensible
   relations are §3's: depth `d` and maximum in-degree `ℓ` give a strategy with `dℓ+1`
   pebbles, and pathwidth equals the pebble demand minimised over orientations.
2. **A "Bodlaender–Gilbert" pebbling paper does not exist.** Their joint paper is the
   WG'91 treewidth/pathwidth approximation above.
3. **"Black-white pebbling is PSPACE-complete (Gilbert–Lengauer–Tarjan)."** The 1980 result
   is for the black game. Black-white is Hertel–Pitassi (2010), and only for unbounded
   fan-in. Also, "red-blue pebbling revisited" is Kwasniewski et al., SC'19, an algorithms
   paper; the complexity paper is Demaine–Liu, SPAA'18.
4. **Nothing in the screen needs a "Fiat–Rosen 2012" caching-with-recomputation result.**
   No such paper was found; the closest real record is Fiat & Rosen, SODA 1997, an online
   access-graph heuristic. It is not cited as support.

## 6. What is left open

The screen leaves exactly one question untouched, and it is the one this study asks:

> **Budgeted selection with a known workload over a general DAG, where the value of keeping
> a result is a function of the set** (because a kept ancestor subsumes its sub-DAG) and
> where the budget may also have to hold live values.

- General caching (§4) has sizes and known future but **no DAG coupling**: items are
  unrelated, so the value of keeping an item is the item's own fault cost.
- Checkpoint selection (§2) has a DAG and a memory bound but **no cross-query persistence**
  and **no reuse cost**: a checkpoint is consumed inside one reversal.
- Pebbling (§3) is a **feasibility** question and its cost version is only asymptotically
  solved on constructed families.
- Build caches (§1) are **online** and make **no optimality claim**.

So the open question is the composite. §§2–3 of `REPORT.md` report what the enumeration
found about it.
