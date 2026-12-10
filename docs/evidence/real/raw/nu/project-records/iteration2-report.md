# Iteration 2 Report

## What changed
- Fixed `calc.mul(a, b)` in `calc.py` (line 8) to return `a * b` instead of `a + b`.

## Commands run with results
- `python -m unittest discover -v` (before fix): exited with code 1 (`test_add` ok, `test_mul` FAIL: `AssertionError: 5 != 6`).
- `python -m unittest discover -v` (after fix): exited with code 0 (`test_add` ok, `test_mul` ok; Ran 2 tests in 0.000s, OK).

## Open issues
- None.
