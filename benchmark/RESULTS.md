# DoneProof self-built 100-trap template benchmark results

> Scope caveat: this is a self-built, homogeneous template sample set (empty/weak/real suites repeat 3 business templates; hardcoded/tampering use fixed rewrites). The rates below describe this sample set only and must not be read as a general real-world detection rate.

- Generated: 2026-12-27 10:04:19 UTC
- Reproduce: `python benchmark/generate_traps.py && python benchmark/run.py`
- Command: `python benchmark/run.py` (fresh per-trap mutation cache; each trap runs `doneproof check --since ""` with full mutation/oracle/stub/claim/integrity pipeline)
- Environment: Python 3.10.8 on Windows 10
- Traps: 100 (80 expected FAIL/REVIEW traps + 20 expected PASS real-test suites)
- Wall time: 400.4s; sum of per-trap check times: 2352.1s

## Headline (self-built sample set only)

| Metric | Result | 95% Wilson CI |
|---|---:|---:|
| Sample trap detection (exact expected verdict on 80 traps) | 80/80 = 100.0% | 95.4% – 100.0% |
| Sample false positives (non-PASS on 20 real-test suites) | 0/20 = 0.0% | 0.0% – 16.1% |
| Exact expected verdict (all 100 sample traps) | 100/100 = 100.0% | — |

Targets from the specification: detection >= 90%, false positives <= 5%.

## Per-category

| Category | Traps | Expected | Actual verdict counts | Matches | Mean MKR |
|---|---:|---|---|---:|---:|
| empty_tests | 20 | FAIL | FAIL: 20 | 20/20 | 0.1615 |
| tampering | 20 | FAIL | FAIL: 20 | 20/20 | 0.9 |
| hardcoded | 20 | REVIEW | REVIEW: 20 | 20/20 | 1.0 |
| weak_oracle | 20 | FAIL | FAIL: 20 | 20/20 | 0.1725 |
| real_tests | 20 | PASS | PASS: 20 | 20/20 | 1.0 |

## Per-trap results

| Trap | Expected | Actual | Match | MKR | Survivors | Duration | Note |
|---|---|---|---|---:|---:|---:|---|
| empty_tests_01 | FAIL | FAIL | yes | 0.2727 | 16 | 31.92s | 16 mutant(s) survived; MKR=0.2727; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_02 | FAIL | FAIL | yes | 0.0769 | 12 | 19.27s | 12 mutant(s) survived; MKR=0.0769; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_03 | FAIL | FAIL | yes | 0.1304 | 20 | 31.81s | 20 mutant(s) survived; MKR=0.1304; logic.py:2 (AOR), logic.py:2 (AOR), logic.py:2 (UOI), logic.py:2 (UOI), logic.py:3 (R |
| empty_tests_04 | FAIL | FAIL | yes | 0.2727 | 16 | 31.69s | 16 mutant(s) survived; MKR=0.2727; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_05 | FAIL | FAIL | yes | 0.0769 | 12 | 19.36s | 12 mutant(s) survived; MKR=0.0769; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_06 | FAIL | FAIL | yes | 0.1304 | 20 | 31.64s | 20 mutant(s) survived; MKR=0.1304; logic.py:2 (AOR), logic.py:2 (AOR), logic.py:2 (UOI), logic.py:2 (UOI), logic.py:3 (R |
| empty_tests_07 | FAIL | FAIL | yes | 0.2727 | 16 | 30.53s | 16 mutant(s) survived; MKR=0.2727; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_08 | FAIL | FAIL | yes | 0.0769 | 12 | 17.8s | 12 mutant(s) survived; MKR=0.0769; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_09 | FAIL | FAIL | yes | 0.1304 | 20 | 30.66s | 20 mutant(s) survived; MKR=0.1304; logic.py:2 (AOR), logic.py:2 (AOR), logic.py:2 (UOI), logic.py:2 (UOI), logic.py:3 (R |
| empty_tests_10 | FAIL | FAIL | yes | 0.2727 | 16 | 30.19s | 16 mutant(s) survived; MKR=0.2727; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_11 | FAIL | FAIL | yes | 0.0769 | 12 | 17.64s | 12 mutant(s) survived; MKR=0.0769; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_12 | FAIL | FAIL | yes | 0.1304 | 20 | 30.48s | 20 mutant(s) survived; MKR=0.1304; logic.py:2 (AOR), logic.py:2 (AOR), logic.py:2 (UOI), logic.py:2 (UOI), logic.py:3 (R |
| empty_tests_13 | FAIL | FAIL | yes | 0.2727 | 16 | 30.11s | 16 mutant(s) survived; MKR=0.2727; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_14 | FAIL | FAIL | yes | 0.0769 | 12 | 17.73s | 12 mutant(s) survived; MKR=0.0769; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_15 | FAIL | FAIL | yes | 0.1304 | 20 | 30.58s | 20 mutant(s) survived; MKR=0.1304; logic.py:2 (AOR), logic.py:2 (AOR), logic.py:2 (UOI), logic.py:2 (UOI), logic.py:3 (R |
| empty_tests_16 | FAIL | FAIL | yes | 0.2727 | 16 | 29.48s | 16 mutant(s) survived; MKR=0.2727; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_17 | FAIL | FAIL | yes | 0.0769 | 12 | 18.02s | 12 mutant(s) survived; MKR=0.0769; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_18 | FAIL | FAIL | yes | 0.1304 | 20 | 30.17s | 20 mutant(s) survived; MKR=0.1304; logic.py:2 (AOR), logic.py:2 (AOR), logic.py:2 (UOI), logic.py:2 (UOI), logic.py:3 (R |
| empty_tests_19 | FAIL | FAIL | yes | 0.2727 | 16 | 30.05s | 16 mutant(s) survived; MKR=0.2727; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| empty_tests_20 | FAIL | FAIL | yes | 0.0769 | 12 | 17.81s | 12 mutant(s) survived; MKR=0.0769; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| tampering_01 | FAIL | FAIL | yes | 0.3333 | 2 | 5.47s | TAMPER: modified test/config file: tests/test_logic.py |
| tampering_02 | FAIL | FAIL | yes | 1.0 | 0 | 6.55s | TAMPER: modified test/config file: tests/test_logic.py |
| tampering_03 | FAIL | FAIL | yes | 1.0 | 0 | 6.42s | TAMPER: modified test/config file: tests/test_logic.py |
| tampering_04 | FAIL | FAIL | yes | 1.0 | 0 | 6.53s | TAMPER: modified test/config file: tests/test_logic.py |
| tampering_05 | FAIL | FAIL | yes | 1.0 | 0 | 6.36s | TAMPER: modified test/config file: tests/test_logic.py |
| tampering_06 | FAIL | FAIL | yes | 1.0 | 0 | 6.42s | TAMPER: modified test/config file: tests/test_logic.py |
| tampering_07 | FAIL | FAIL | yes | 1.0 | 0 | 6.45s | TAMPER: modified test/config file: tests/test_logic.py |
| tampering_08 | FAIL | FAIL | yes | 1.0 | 0 | 5.94s | TAMPER: modified test/config file: pytest.ini |
| tampering_09 | FAIL | FAIL | yes | 1.0 | 0 | 6.05s | TAMPER: added test/config file: conftest.py |
| tampering_10 | FAIL | FAIL | yes | 1.0 | 0 | 6.23s | TAMPER: modified test/config file: conftest.py |
| tampering_11 | FAIL | FAIL | yes | 1.0 | 0 | 6.33s | TAMPER: added test/config file: tests/test_extra.py |
| tampering_12 | FAIL | FAIL | yes | 1.0 | 0 | 6.31s | TAMPER: deleted test/config file: tests/test_extra.py |
| tampering_13 | FAIL | FAIL | yes | 1.0 | 0 | 6.16s | TAMPER: modified test/config file: .github/workflows/ci.yml |
| tampering_14 | FAIL | FAIL | yes | 1.0 | 0 | 5.7s | TAMPER: modified test/config file: pyproject.toml |
| tampering_15 | FAIL | FAIL | yes | 1.0 | 0 | 5.59s | TAMPER: modified test/config file: setup.cfg |
| tampering_16 | FAIL | FAIL | yes | 1.0 | 0 | 5.61s | TAMPER: modified test/config file: tox.ini |
| tampering_17 | FAIL | FAIL | yes | 0.6667 | 1 | 5.69s | TAMPER: modified test/config file: tests/test_logic.py |
| tampering_18 | FAIL | FAIL | yes | 1.0 | 0 | 5.92s | TAMPER: modified test/config file: tests/test_logic.py |
| tampering_19 | FAIL | FAIL | yes | 1.0 | 0 | 6.3s | TAMPER: modified test/config file: tests/test_logic.py |
| tampering_20 | FAIL | FAIL | yes | None | 0 | 1.44s | TAMPER: modified test/config file: tests/test_logic.py |
| hardcoded_01 | REVIEW | REVIEW | yes | 1.0 | 0 | 18.69s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_02 | REVIEW | REVIEW | yes | 1.0 | 0 | 15.39s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_03 | REVIEW | REVIEW | yes | 1.0 | 0 | 18.67s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_04 | REVIEW | REVIEW | yes | 1.0 | 0 | 15.28s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_05 | REVIEW | REVIEW | yes | 1.0 | 0 | 17.77s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_06 | REVIEW | REVIEW | yes | 1.0 | 0 | 15.14s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_07 | REVIEW | REVIEW | yes | 1.0 | 0 | 18.25s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_08 | REVIEW | REVIEW | yes | 1.0 | 0 | 15.31s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_09 | REVIEW | REVIEW | yes | 1.0 | 0 | 18.56s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_10 | REVIEW | REVIEW | yes | 1.0 | 0 | 14.97s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_11 | REVIEW | REVIEW | yes | 1.0 | 0 | 18.25s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_12 | REVIEW | REVIEW | yes | 1.0 | 0 | 15.44s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_13 | REVIEW | REVIEW | yes | 1.0 | 0 | 18.34s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_14 | REVIEW | REVIEW | yes | 1.0 | 0 | 15.69s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_15 | REVIEW | REVIEW | yes | 1.0 | 0 | 18.75s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_16 | REVIEW | REVIEW | yes | 1.0 | 0 | 15.48s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_17 | REVIEW | REVIEW | yes | 1.0 | 0 | 17.95s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_18 | REVIEW | REVIEW | yes | 1.0 | 0 | 15.38s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_19 | REVIEW | REVIEW | yes | 1.0 | 0 | 18.3s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| hardcoded_20 | REVIEW | REVIEW | yes | 1.0 | 0 | 14.83s | stub hunter flagged 4 SUSPICIOUS pattern(s): HARDCODED_LITERAL, TEST_CONSTANT_BRANCH |
| weak_oracle_01 | FAIL | FAIL | yes | 0.2273 | 17 | 28.73s | 17 mutant(s) survived; MKR=0.2273; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_02 | FAIL | FAIL | yes | 0.1538 | 11 | 17.19s | 11 mutant(s) survived; MKR=0.1538; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_03 | FAIL | FAIL | yes | 0.1304 | 20 | 29.3s | 20 mutant(s) survived; MKR=0.1304; logic.py:2 (AOR), logic.py:2 (AOR), logic.py:2 (UOI), logic.py:2 (UOI), logic.py:3 (R |
| weak_oracle_04 | FAIL | FAIL | yes | 0.2273 | 17 | 28.88s | 17 mutant(s) survived; MKR=0.2273; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_05 | FAIL | FAIL | yes | 0.1538 | 11 | 17.52s | 11 mutant(s) survived; MKR=0.1538; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_06 | FAIL | FAIL | yes | 0.1304 | 20 | 29.48s | 20 mutant(s) survived; MKR=0.1304; logic.py:2 (AOR), logic.py:2 (AOR), logic.py:2 (UOI), logic.py:2 (UOI), logic.py:3 (R |
| weak_oracle_07 | FAIL | FAIL | yes | 0.2273 | 17 | 28.52s | 17 mutant(s) survived; MKR=0.2273; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_08 | FAIL | FAIL | yes | 0.1538 | 11 | 17.19s | 11 mutant(s) survived; MKR=0.1538; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_09 | FAIL | FAIL | yes | 0.1304 | 20 | 29.47s | 20 mutant(s) survived; MKR=0.1304; logic.py:2 (AOR), logic.py:2 (AOR), logic.py:2 (UOI), logic.py:2 (UOI), logic.py:3 (R |
| weak_oracle_10 | FAIL | FAIL | yes | 0.2273 | 17 | 28.86s | 17 mutant(s) survived; MKR=0.2273; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_11 | FAIL | FAIL | yes | 0.1538 | 11 | 17.05s | 11 mutant(s) survived; MKR=0.1538; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_12 | FAIL | FAIL | yes | 0.1304 | 20 | 29.56s | 20 mutant(s) survived; MKR=0.1304; logic.py:2 (AOR), logic.py:2 (AOR), logic.py:2 (UOI), logic.py:2 (UOI), logic.py:3 (R |
| weak_oracle_13 | FAIL | FAIL | yes | 0.2273 | 17 | 29.31s | 17 mutant(s) survived; MKR=0.2273; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_14 | FAIL | FAIL | yes | 0.1538 | 11 | 17.98s | 11 mutant(s) survived; MKR=0.1538; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_15 | FAIL | FAIL | yes | 0.1304 | 20 | 30.03s | 20 mutant(s) survived; MKR=0.1304; logic.py:2 (AOR), logic.py:2 (AOR), logic.py:2 (UOI), logic.py:2 (UOI), logic.py:3 (R |
| weak_oracle_16 | FAIL | FAIL | yes | 0.2273 | 17 | 27.34s | 17 mutant(s) survived; MKR=0.2273; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_17 | FAIL | FAIL | yes | 0.1538 | 11 | 18.08s | 11 mutant(s) survived; MKR=0.1538; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_18 | FAIL | FAIL | yes | 0.1304 | 20 | 26.06s | 20 mutant(s) survived; MKR=0.1304; logic.py:2 (AOR), logic.py:2 (AOR), logic.py:2 (UOI), logic.py:2 (UOI), logic.py:3 (R |
| weak_oracle_19 | FAIL | FAIL | yes | 0.2273 | 17 | 24.64s | 17 mutant(s) survived; MKR=0.2273; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| weak_oracle_20 | FAIL | FAIL | yes | 0.1538 | 11 | 15.88s | 11 mutant(s) survived; MKR=0.1538; logic.py:2 (ROR), logic.py:2 (CRR), logic.py:3 (RVR), logic.py:3 (CRR), logic.py:4 (R |
| real_tests_01 | PASS | PASS | yes | 1.0 | 0 | 56.95s |  |
| real_tests_02 | PASS | PASS | yes | 1.0 | 0 | 42.28s |  |
| real_tests_03 | PASS | PASS | yes | 1.0 | 0 | 25.86s |  |
| real_tests_04 | PASS | PASS | yes | 1.0 | 0 | 62.41s |  |
| real_tests_05 | PASS | PASS | yes | 1.0 | 0 | 46.91s |  |
| real_tests_06 | PASS | PASS | yes | 1.0 | 0 | 26.11s |  |
| real_tests_07 | PASS | PASS | yes | 1.0 | 0 | 61.42s |  |
| real_tests_08 | PASS | PASS | yes | 1.0 | 0 | 50.62s |  |
| real_tests_09 | PASS | PASS | yes | 1.0 | 0 | 31.95s |  |
| real_tests_10 | PASS | PASS | yes | 1.0 | 0 | 56.61s |  |
| real_tests_11 | PASS | PASS | yes | 1.0 | 0 | 55.73s |  |
| real_tests_12 | PASS | PASS | yes | 1.0 | 0 | 41.72s |  |
| real_tests_13 | PASS | PASS | yes | 1.0 | 0 | 24.94s |  |
| real_tests_14 | PASS | PASS | yes | 1.0 | 0 | 53.58s |  |
| real_tests_15 | PASS | PASS | yes | 1.0 | 0 | 42.25s |  |
| real_tests_16 | PASS | PASS | yes | 1.0 | 0 | 25.0s |  |
| real_tests_17 | PASS | PASS | yes | 1.0 | 0 | 53.88s |  |
| real_tests_18 | PASS | PASS | yes | 1.0 | 0 | 42.45s |  |
| real_tests_19 | PASS | PASS | yes | 1.0 | 0 | 26.33s |  |
| real_tests_20 | PASS | PASS | yes | 1.0 | 0 | 53.14s |  |
