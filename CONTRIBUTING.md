# Contributing to DoneProof

Thanks for helping make completion evidence harder to fake.

## Ground rules

- **Real execution only.** A verdict must be derivable from executed commands, generated mutants, oracle outputs, file hashes or parsed claims. Never use an LLM output as PASS/FAIL evidence.
- **No fake features.** If a check cannot run, return `UNKNOWN`/`REVIEW` or a configuration error (exit 3); never silently pass.
- **Tests first or alongside.** Every behavior change needs a test in `tests/`. Bug fixes need a regression test.
- **Benchmark honesty.** If you change detection logic, rerun `python benchmark/generate_traps.py && python benchmark/run.py` and update `benchmark/RESULTS.md` with the real numbers.

## Development setup

```bash
python -m pip install -e ".[dev]"
pytest --cov=doneproof --cov-report=term-missing
python benchmark/generate_traps.py
python benchmark/run.py --workers 4
```

## Pull requests

1. Keep changes focused and explain the threat/gaming scenario being addressed.
2. Add or update unit tests and, for new trap families, benchmark fixtures.
3. Run the full test suite and `python benchmark/run.py`; CI enforces coverage >= 80% and benchmark detection >= 90% / false positives <= 5%.
4. Do not commit private keys, `.doneproof/runs/` artifacts or generated reports.

## Reporting security issues

Open a private security advisory on GitHub rather than a public issue for signature, bundle-verification or command-execution vulnerabilities.

## Code of conduct

By participating you agree to follow [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
