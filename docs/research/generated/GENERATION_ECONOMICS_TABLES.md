# Generation economics (generated)

Source: `benchmarks/results/generations/economics.json`. Kernel `7.0.0-38-generic`, CPU `Intel(R) Xeon(R) E-2388G CPU @ 3.20GHz`, contract `allocator-entropy-v1`. Medians over the recorded repetitions; every generation cost is inside the timer.

| size (MiB) | arm | cold (ms) | warm (ms) | changed input (ms) | storage amplification | break-even invocations | warm decisions |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | native | 3.3 | 3.5 | 2.8 | 0.00x | never | None,None,None |
| 1 | live | 19.8 | 11.5 | 25.9 | 0.19x | never | HIT,HIT,HIT |
| 1 | generation_copy | 18.9 | 18.1 | 49.3 | 2.00x | never | HIT,HIT,HIT |
| 1 | generation_link | 20.4 | 24.1 | 23.0 | 1.00x | never | HIT,HIT,HIT |
| 1 | generation_incremental | 33.3 | 16.7 | 33.2 | 2.00x | never | HIT,HIT,HIT |
| 1 | manifest_only | 4.3 | 1.3 | 4.0 | 0.00x | 2 | HIT,HIT,HIT |
| 10 | native | 18.0 | 21.4 | 19.2 | 0.00x | never | None,None,None |
| 10 | live | 28.3 | 14.3 | 58.0 | 0.02x | 2 | HIT,HIT,HIT |
| 10 | generation_copy | 71.5 | 53.5 | 73.1 | 2.00x | never | HIT,HIT,HIT |
| 10 | generation_link | 96.3 | 41.6 | 69.0 | 1.00x | never | HIT,HIT,HIT |
| 10 | generation_incremental | 66.7 | 37.5 | 72.4 | 2.00x | never | HIT,HIT,HIT |
| 10 | manifest_only | 32.2 | 10.8 | 30.3 | 0.00x | 3 | HIT,HIT,HIT |
| 100 | native | 276.9 | 214.0 | 215.5 | 0.00x | never | None,None |
| 100 | live | 43.2 | 43.7 | 303.8 | 0.00x | 2 | HIT,HIT |
| 100 | generation_copy | 315.1 | 249.6 | 723.1 | 2.00x | never | HIT,HIT |
| 100 | generation_link | 581.9 | 271.2 | 453.1 | 1.00x | never | HIT,HIT |
| 100 | generation_incremental | 335.7 | 202.4 | 772.8 | 2.00x | 12 | HIT,HIT |
| 100 | manifest_only | 365.7 | 132.6 | 342.4 | 0.00x | 3 | HIT,HIT |
| 1000 | native | 1971.4 | 2037.2 | 1953.7 | 0.00x | never | None |
| 1000 | live | 405.6 | 503.7 | 3535.6 | 0.00x | 2 | HIT |
| 1000 | generation_copy | 2577.3 | 2255.3 | 9932.3 | 2.00x | never | HIT |
| 1000 | generation_link | 4800.3 | 2823.3 | 4546.1 | 1.00x | never | HIT |
| 1000 | generation_incremental | 3208.4 | 2425.3 | 5664.0 | 2.00x | never | HIT |
| 1000 | manifest_only | 3204.8 | 1257.4 | 2636.8 | 0.00x | 3 | HIT |


## Relative to native execution

| size (MiB) | arm | warm overhead vs native | cold overhead vs native |
| --- | --- | --- | --- |
| 1 | live | +226.3% | +460.2% |
| 1 | generation_copy | +412.5% | +435.7% |
| 1 | generation_link | +582.7% | +475.7% |
| 1 | generation_incremental | +371.1% | +842.7% |
| 1 | manifest_only | -64.0% | +22.3% |
| 10 | live | -33.4% | +32.1% |
| 10 | generation_copy | +149.8% | +233.8% |
| 10 | generation_link | +94.1% | +349.4% |
| 10 | generation_incremental | +75.1% | +211.6% |
| 10 | manifest_only | -49.7% | +50.3% |
| 100 | live | -79.6% | -79.8% |
| 100 | generation_copy | +16.6% | +47.2% |
| 100 | generation_link | +26.7% | +171.9% |
| 100 | generation_incremental | -5.4% | +56.8% |
| 100 | manifest_only | -38.0% | +70.8% |
| 1000 | live | -75.3% | -80.1% |
| 1000 | generation_copy | +10.7% | +26.5% |
| 1000 | generation_link | +38.6% | +135.6% |
| 1000 | generation_incremental | +19.1% | +57.5% |
| 1000 | manifest_only | -38.3% | +57.3% |
