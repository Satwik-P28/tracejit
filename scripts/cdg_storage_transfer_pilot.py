"""Bounded CDG-inspired lossless storage transfer pilot; no production changes."""
import argparse
import hashlib
import json
import platform
import random
import statistics
import subprocess
import time
from pathlib import Path

import zstandard as zstd

def sha(b):
    return hashlib.sha256(b).hexdigest()

def ns():
    return time.perf_counter_ns()

def percentile(xs, p):
    return sorted(xs)[min(len(xs)-1, int((len(xs)-1)*p))]


def storage_ablation(samples, dev):
    """Exposed-development ablation; never select a confirmatory winner here."""
    rows = []
    for size in (0, 1024, 4096, 8192, 16384, 32768):
        start = ns()
        dictionary = zstd.train_dictionary(size, samples) if size else None
        fit_ns = ns() - start if size else 0
        overhead = len(dictionary.as_bytes()) + 8 if dictionary else 0
        for level in (1, 3, 9):
            plain = zstd.ZstdCompressor(level=level, write_checksum=True)
            shared = zstd.ZstdCompressor(level=level, dict_data=dictionary, write_checksum=True) if dictionary else None
            decoder = zstd.ZstdDecompressor()
            ddecoder = zstd.ZstdDecompressor(dict_data=dictionary) if dictionary else None
            groups = {}
            records = []
            for group, name, data in dev:
                a = plain.compress(data)
                assert decoder.decompress(a) == data
                b = shared.compress(data) if shared else a
                if shared:
                    assert ddecoder.decompress(b) == data
                # One selector per object in dictionary mode; no selector in plain-only mode.
                base = len(a) + 56
                candidate = min(len(a), len(b)) + 56 + int(dictionary is not None)
                g = groups.setdefault(group, [0, 0])
                g[0] += base
                g[1] += candidate
                records.append({"path": name, "group": group, "baseline_bytes": base,
                                "candidate_bytes": candidate})
            base = sum(g[0] for g in groups.values())
            variable = sum(g[1] for g in groups.values())
            saving = base - variable
            total = variable + overhead
            # A post-hoc envelope, not a learned admission decision.
            # In a batch with known encoded lengths, plain wins unless savings
            # strictly exceed the single fixed dictionary charge.
            envelope = min(base, total)
            rows.append({"dictionary_requested_bytes": size, "level": level,
                         "dictionary_overhead_bytes": overhead, "fit_ns": fit_ns,
                         "baseline_bytes": base, "candidate_bytes": total,
                         "variable_savings_bytes": saving,
                         "break_even": saving > overhead,
                         "batch_oracle_bytes": envelope,
                         "reduction_fraction": 1 - total/base,
                         "group_count": len(groups), "group_totals": groups,
                         "objects": records})
    return {"scope": "exploratory development only; all arms retained",
            "selection": "post-hoc batch oracle, no future generalization claim",
            "arms": rows}


def frozen_size_selection(train, dev):
    """Fit/calibrate by distinct source groups, then evaluate one frozen choice."""
    groups = sorted({g for g, _, _ in train}, key=lambda g: sha(g.encode()))
    if len(groups) < 3:
        return {"status": "insufficient_fit_groups", "groups": len(groups)}
    cal_groups = set(groups[::3])
    fit = [x for x in train if x[0] not in cal_groups]
    cal = [x for x in train if x[0] in cal_groups]
    samples = [b[i:i+4096] for _, _, b in fit for i in range(0, len(b), 4096)
               if len(b[i:i+4096]) >= 128]
    if len(samples) < 16 or sum(map(len, samples)) < 65536 or not cal:
        return {"status": "insufficient_fit_samples", "fit_groups": len(set(g for g, _, _ in fit))}
    plain = zstd.ZstdCompressor(level=3, write_checksum=True)
    plain_dec = zstd.ZstdDecompressor()
    def measure(records, dictionary):
        base = 0
        candidate = len(dictionary.as_bytes()) + 8 if dictionary else 0
        encoder = zstd.ZstdCompressor(level=3, dict_data=dictionary, write_checksum=True) if dictionary else None
        decoder = zstd.ZstdDecompressor(dict_data=dictionary) if dictionary else None
        grouped = {}
        for group, _, data in records:
            a = plain.compress(data)
            assert plain_dec.decompress(a) == data
            b = encoder.compress(data) if encoder else a
            if encoder:
                assert decoder.decompress(b) == data
            x = len(a) + 56
            y = min(len(a), len(b)) + 56 + int(dictionary is not None)
            base += x
            candidate += y
            g = grouped.setdefault(group, [0, 0])
            g[0] += x
            g[1] += y
        return {"baseline_bytes": base, "candidate_bytes": candidate,
                "saving_bytes": base-candidate, "group_totals_excluding_fixed_cost": grouped}
    choices = [(0, None, measure(cal, None))]
    rejected = []
    for size in (1024, 4096, 8192, 16384, 32768):
        if sum(map(len, samples)) < 8 * size:
            rejected.append({"size": size, "reason": "insufficient training bytes"})
            continue
        try:
            d = zstd.train_dictionary(size, samples)
        except zstd.ZstdError as e:
            rejected.append({"size": size, "reason": str(e)})
            continue
        choices.append((size, d, measure(cal, d)))
    # Compare projected per-object savings with full dictionary overhead on calibration.
    # Favor the baseline on ties; do not reselect using development outcomes.
    size, dictionary, _ = max(choices, key=lambda a: (a[2]["saving_bytes"], -a[0]))
    evaluated = measure(dev, dictionary)
    return {"status": "evaluated", "scope": "exposed dev, not confirmatory holdout",
            "fit_groups": sorted(set(g for g, _, _ in fit)), "calibration_groups": sorted(cal_groups),
            "development_groups": sorted(set(g for g, _, _ in dev)),
            "fit_input_hashes": [sha(x[2]) for x in fit], "calibration_input_hashes": [sha(x[2]) for x in cal],
            "dictionary_sha256": sha(dictionary.as_bytes()) if dictionary else None,
            "calibration_arms": [{"size": s, **m} for s, _, m in choices],
            "rejected_arms": rejected, "selected_size": size, "development": evaluated,
            "reduction_fraction": evaluated["saving_bytes"] / evaluated["baseline_bytes"]}


def coarse_family_probe(candidates, root):
    """Group by top-level benchmark campaign, not the immediate directory."""
    seen = set()
    fit_pool, dev_pool = [], []
    totals = [0, 0]
    for _, path in sorted(candidates, key=lambda v: sha(str(v[1]).encode())):
        family = path.relative_to(root).parts[0]
        b = path.read_bytes()
        digest = sha(b)
        if digest in seen:
            continue
        seen.add(digest)
        slot = int(int(sha(("coarse-v1:" + family).encode()), 16) % 4 == 0)
        pool = dev_pool if slot else fit_pool
        if len(pool) < 120 and totals[slot] + len(b) <= 24*1024*1024:
            pool.append((family, str(path), b))
            totals[slot] += len(b)
    assert not ({g for g, _, _ in fit_pool} & {g for g, _, _ in dev_pool})
    assert not ({sha(b) for _, _, b in fit_pool} & {sha(b) for _, _, b in dev_pool})
    if not fit_pool or not dev_pool:
        return {"status": "insufficient_family_data"}
    result = frozen_size_selection(fit_pool, dev_pool)
    result["scope"] = "exploratory top-level campaign split; already exposed benchmark artifacts, no holdout"
    result["fit_pool_objects"] = len(fit_pool)
    result["development_objects"] = len(dev_pool)
    if result["status"] == "evaluated":
        m = result["development"]
        groups = m["group_totals_excluding_fixed_cost"]
        full = m["baseline_bytes"]
        cost = m["candidate_bytes"]
        result["leave_one_campaign_out"] = [
            {"removed": g, "remaining_baseline": full-x,
             "remaining_candidate": cost-y, "remaining_reduction": 1-(cost-y)/(full-x)}
            for g, (x, y) in sorted(groups.items()) if full > x]
    return result

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--scope", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    root = Path(args.root)
    paths = subprocess.check_output(["git", "ls-files", "-z", "--", str(root)]).decode().split("\0")
    candidates = []
    for s in paths:
        p = Path(s)
        if not s or p.suffix.lower() != ".json" or not p.is_file() or p.is_symlink():
            continue
        if not 128 <= p.stat().st_size <= 2*1024*1024:
            continue
        group = str(p.parent)
        candidates.append((group, p))
    # Freeze split by source directory and content deduplicate, without inspecting scores.
    # Identical bytes cannot cross the split.
    seen = set()
    train, dev = [], []
    for group, p in sorted(candidates, key=lambda v: sha(str(v[1]).encode())):
        data = p.read_bytes()
        digest = sha(data)
        if digest in seen:
            continue
        seen.add(digest)
        dest = dev if int(sha(group.encode()),16)%4 == 0 else train
        if len(dest) < 120 and sum(len(r[2]) for r in dest)+len(data) <= 24*1024*1024:
            dest.append((group, str(p), data))
    assert len(train) >= 6 and len(dev) >= 4, (len(train),len(dev))
    assert not ({g for g,_,_ in train} & {g for g,_,_ in dev})
    assert not ({sha(b) for _,_,b in train} & {sha(b) for _,_,b in dev})
    samples = [b[i:i+4096] for _,_,b in train for i in range(0,len(b),4096) if len(b[i:i+4096])>=128]
    assert sum(map(len,samples)) >= 256*1024 and len(samples) >= 32, "insufficient dictionary fit data"
    t = ns()
    dictionary = zstd.train_dictionary(32768,samples)
    fit_ns = ns()-t
    dictionary_bytes = len(dictionary.as_bytes())
    plain = zstd.ZstdCompressor(level=3, write_checksum=True)
    shared = zstd.ZstdCompressor(level=3, dict_data=dictionary, write_checksum=True)
    dec = zstd.ZstdDecompressor()
    ddec = zstd.ZstdDecompressor(dict_data=dictionary)
    # Explicit modeled layout: per-object hash(32), size/offset/length(3*8);
    # adaptive mode additionally stores a one-byte codec selector per object and
    # one 8-byte dictionary length. No filesystem/block-I/O claim.
    rows = []
    pairs = []
    for group, name, b in dev:
        t = ns(); a = plain.compress(b); a_ns = ns()-t
        t = ns(); d = shared.compress(b); d_ns = ns()-t
        use_dict = len(d) < len(a)
        payload = d if use_dict else a
        decoder = ddec if use_dict else dec
        assert dec.decompress(a) == b
        assert ddec.decompress(d) == b
        assert decoder.decompress(payload) == b
        assert sha(decoder.decompress(payload)) == sha(b)
        # Corruption must be rejected by the codec or exact content digest.
        bad = bytearray(payload); bad[-1] ^= 1
        try:
            restored = decoder.decompress(bytes(bad))
        except zstd.ZstdError:
            pass
        else:
            assert sha(restored) != sha(b), "corruption was not detected"
        rows.append({"path":name,"group":group,"sha256":sha(b),"raw":len(b),
                     "plain_payload":len(a),"dictionary_payload":len(d),"adaptive_payload":len(payload),
                     "use_dictionary":use_dict,"plain_encode_ns":a_ns,"dictionary_encode_ns":d_ns})
        pairs.append((a,payload,decoder,sha(b)))
    order = [(i,r) for i in range(len(pairs)) for r in range(7)]
    random.Random(20261205).shuffle(order)
    timings = {"plain":[],"adaptive":[]}
    for k,(i,r) in enumerate(order):
        a,payload,decoder,digest = pairs[i]
        arms = [("plain",dec,a),("adaptive",decoder,payload)]
        if k%2: arms.reverse()
        for label, codec, data in arms:
            t=ns(); out=codec.decompress(data); elapsed=ns()-t
            assert sha(out)==digest
            timings[label].append({"file":i,"rep":r,"ns":elapsed})
    n=len(rows)
    baseline=sum(r["plain_payload"] for r in rows)+56*n
    adaptive=sum(r["adaptive_payload"] for r in rows)+57*n+dictionary_bytes+8
    result={"scope":args.scope,"development_only":True,"production_integration":False,
            "cost_scope":"modeled serialized bytes; no physical IO or system latency claim",
            "commit":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
            "python":platform.python_version(),"zstandard":zstd.__version__,"platform":platform.platform(),
            "train":[{"path":p,"group":g,"sha256":sha(b),"bytes":len(b)} for g,p,b in train],
            "development":rows,"dictionary_sha256":sha(dictionary.as_bytes()),"dictionary_bytes":dictionary_bytes,
            "fit_ns":fit_ns,"plain_total_bytes":baseline,"adaptive_total_bytes":adaptive,
            "reduction_fraction":1-adaptive/baseline,"exact_reconstructions":n,
            "corruption_controls":n,"timing_samples":timings,
            "timing_scope":"in-process warm decoder only; excludes file IO, digest and application work",
            "timing_summary":{a:{"p50_ns":statistics.median([x["ns"] for x in v]),
                                  "p95_ns":percentile([x["ns"] for x in v],.95)} for a,v in timings.items()}}
    result["dictionary_size_level_ablation"] = storage_ablation(samples, dev)
    result["frozen_size_selection"] = frozen_size_selection(train, dev)
    result["coarse_family_probe"] = coarse_family_probe(candidates, root)
    print("COARSE_FAMILY_PROBE", json.dumps(result["coarse_family_probe"]))
    print("STORAGE_ABLATION", json.dumps([{k: v for k, v in a.items() if k not in ("objects", "group_totals")} for a in result["dictionary_size_level_ablation"]["arms"]]))
    policy = result["frozen_size_selection"]
    print("FROZEN_SIZE_SELECTION", json.dumps({k: v for k, v in policy.items() if k in ("status", "selected_size", "reduction_fraction", "development", "fit_groups", "calibration_groups", "development_groups")}))
    out=Path(args.out);out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps({k:result[k] for k in ("scope","plain_total_bytes","adaptive_total_bytes","reduction_fraction","exact_reconstructions","timing_summary")},indent=2))

if __name__ == "__main__":
    main()
