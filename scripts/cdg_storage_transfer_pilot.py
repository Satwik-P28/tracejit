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
    out=Path(args.out);out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps({k:result[k] for k in ("scope","plain_total_bytes","adaptive_total_bytes","reduction_fraction","exact_reconstructions","timing_summary")},indent=2))

if __name__ == "__main__":
    main()
