# Adversarial interleaving results (generated)

Source: `benchmarks/results/generations/adversarial.json`. TraceJIT `tracejit 0.3.0-beta.1`, contract `allocator-entropy-v1`, 222 completed interleavings of 222 attempted, kernel `7.0.0-38-generic`.

`correct_under_contract` means the observation equals native execution against the generation the hit is bound to; `stale_bytes` means a hit exposed bytes computed from a state the live workspace no longer has.

| arm | boundary | cases | hits | stale bytes | correct under contract | correct for live state | errors |
| --- | --- | --- | --- | --- | --- | --- | --- |
| generation_copy | after_validation | 45 | 45 | 0 | 45 | 0 | 0 |
| generation_copy | during_construction | 5 | 5 | 0 | 5 | 0 | 0 |
| generation_copy | during_run | 5 | 5 | 0 | 5 | 0 | 0 |
| generation_link | after_validation | 45 | 45 | 20 | 25 | 0 | 0 |
| generation_link | during_construction | 5 | 0 | 0 | 2 | 0 | 0 |
| generation_link | during_run | 5 | 0 | 0 | 3 | 0 | 0 |
| live | after_validation | 45 | 45 | 45 | 0 | 0 | 0 |
| live | before_validation | 2 | 0 | 0 | 2 | 2 | 0 |
| live | during_construction | 5 | 0 | 0 | 0 | 0 | 0 |
| live | during_run | 5 | 0 | 0 | 0 | 0 | 0 |
| manifest_only | after_validation | 45 | 45 | 44 | 0 | 0 | 0 |
| manifest_only | during_construction | 5 | 0 | 0 | 0 | 0 | 0 |
| manifest_only | during_run | 5 | 0 | 0 | 0 | 0 | 0 |


## Per mutation class

| arm | mutation | cases | stale bytes | correct under contract |
| --- | --- | --- | --- | --- |
| generation_copy | atomic_replace | 5 | 0 | 5 |
| generation_copy | concurrent_writers | 5 | 0 | 5 |
| generation_copy | directory_mutation | 5 | 0 | 5 |
| generation_copy | hardlink_modification | 5 | 0 | 5 |
| generation_copy | interrupted_construction | 5 | 0 | 5 |
| generation_copy | rename_swap | 5 | 0 | 5 |
| generation_copy | same_mtime_rewrite | 5 | 0 | 5 |
| generation_copy | same_size_rewrite | 5 | 0 | 5 |
| generation_copy | symlink_replacement | 5 | 0 | 5 |
| generation_copy | unlink | 5 | 0 | 5 |
| generation_copy | writable_fd | 5 | 0 | 5 |
| generation_link | atomic_replace | 5 | 0 | 5 |
| generation_link | concurrent_writers | 5 | 0 | 3 |
| generation_link | directory_mutation | 5 | 0 | 5 |
| generation_link | hardlink_modification | 5 | 5 | 0 |
| generation_link | interrupted_construction | 5 | 0 | 2 |
| generation_link | rename_swap | 5 | 0 | 5 |
| generation_link | same_mtime_rewrite | 5 | 5 | 0 |
| generation_link | same_size_rewrite | 5 | 5 | 0 |
| generation_link | symlink_replacement | 5 | 0 | 5 |
| generation_link | unlink | 5 | 0 | 5 |
| generation_link | writable_fd | 5 | 5 | 0 |
| live | atomic_replace | 5 | 5 | 0 |
| live | concurrent_writers | 5 | 0 | 0 |
| live | directory_mutation | 5 | 5 | 0 |
| live | hardlink_modification | 5 | 5 | 0 |
| live | interrupted_construction | 5 | 0 | 0 |
| live | rename_swap | 5 | 5 | 0 |
| live | same_mtime_rewrite | 5 | 5 | 0 |
| live | same_size_rewrite | 7 | 5 | 2 |
| live | symlink_replacement | 5 | 5 | 0 |
| live | unlink | 5 | 5 | 0 |
| live | writable_fd | 5 | 5 | 0 |
| manifest_only | atomic_replace | 5 | 5 | 0 |
| manifest_only | concurrent_writers | 5 | 0 | 0 |
| manifest_only | directory_mutation | 5 | 5 | 0 |
| manifest_only | hardlink_modification | 5 | 5 | 0 |
| manifest_only | interrupted_construction | 5 | 0 | 0 |
| manifest_only | rename_swap | 5 | 5 | 0 |
| manifest_only | same_mtime_rewrite | 5 | 5 | 0 |
| manifest_only | same_size_rewrite | 5 | 4 | 0 |
| manifest_only | symlink_replacement | 5 | 5 | 0 |
| manifest_only | unlink | 5 | 5 | 0 |
| manifest_only | writable_fd | 5 | 5 | 0 |


## Coherence of generation construction under a racing writer

| attempts | re-hash and retry | coherent | torn (matches neither state) | total retries | max retries for one generation |
| --- | --- | --- | --- | --- | --- |
| 1 | no | 1 | 0 | 0 | 0 |
| 30 | no | 9 | 21 | 0 | 0 |
| 30 | yes | 28 | 2 | 51 | 7 |
