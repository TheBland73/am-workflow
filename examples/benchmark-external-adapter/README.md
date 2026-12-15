# External Benchmark Adapter Example (JSONL)

Demonstrates plugging an external JSONL benchmark dataset into `se.benchmark.AdapterRegistry`
without modifying `src/se/benchmark/` or hardcoding external suite names in core code (D-105 / D-106).

- `jsonl_adapter.py`: implements `se.benchmark.BenchmarkAdapter` over a JSONL manifest file.
- `sample_tasks.jsonl`: example external records carrying per-task `source`, `license`,
  `contamination_risk`, `network`, `availability`, and `metadata`.
