# DoneProof 10k-line performance measurement

Measured by `python benchmark/perf_10k.py` on the machine below; every row is a real `run_check` call.

- Python: 3.10.8 on Windows (6 logical CPUs)
- Generated project: 101 production modules / 12100 lines + 20 test files / 2640 lines = **14740 lines**
- Full-check settings: mutation.max_mutants=120, jobs=4, timeout_ms=30000, since=""

| Run | Wall (s) | Verdict | Tests passed | Test cmd (ms) | Mutation (ms) | Mutants (total/killed/survived) | Timeout kills | Cache hits | MKR |
|---|---:|---|---:|---:|---:|---|---:|---:|---:|
| quick (cold) | 9.035 | PASS | 2300 | 8093 | 0 | 0/0/0 | None | 0 | None |
| quick (warm) | 8.467 | PASS | 2300 | 7921 | 0 | 0/0/0 | None | 0 | None |
| full cold (mutation cache empty) | 362.566 | FAIL | 2300 | 8000 | 353968 | 120/50/70 | 0 | 0 | 0.4167 |
| full warm (mutation cache hit) | 11.772 | FAIL | 2300 | 8047 | 3188 | 120/50/70 | 0 | 120 | 0.4167 |

Notes: quick mode still runs the real pytest command plus stub hunting; it only skips mutation and oracle. Cold full-check mutation time is bounded by max_mutants; the warm row shows the per-mutant cache. timeout_ms is 30s (baseline suite is ~5s) so slow-but-passing mutants are not misclassified as killed.
