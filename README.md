# WhatWasThatNow

See who said what, and when.

WhatWasThatNow loads a whole document record, then answers questions as you would an AI chat assistant, with every answer drawn from those documents and citing its source: who said what, to whom, when, and whether the account changed.

Status: early work in progress at phase P2.

This repository contains only invented sample data; real documents never belong in it.

## Checks

Every pull request runs two GitHub Actions checks:

- **tests** — installs the pinned test dependencies and runs the Python test suite with `pytest`.
- **licenses** — installs the pinned Python dependencies, then runs `scripts/list_licenses.py` offline and publishes each declared dependency with its resolved license to the run summary. Licenses come from installed Python distribution metadata or local manifest fields and from npm lockfile entries or local `package.json` fields; a dependency whose license cannot be determined offline is listed as `unknown`.

Run the same checks locally:

```sh
python3 -m pip install -r requirements-dev.txt
PYTHONDONTWRITEBYTECODE=1 python3 scripts/run_tests.py
python3 scripts/list_licenses.py
```

`scripts/run_tests.py` uses `pytest` when it is importable and otherwise falls back to `unittest` discovery, so a fresh clone can run the suite before installing the development dependencies.
