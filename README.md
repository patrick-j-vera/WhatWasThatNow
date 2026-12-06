# WhatWasThatNow

See who said what, and when.

WhatWasThatNow loads a whole document record, then answers questions as you would an AI chat assistant, with every answer drawn from those documents and citing its source: who said what, to whom, when, and whether the account changed.

Status: early work in progress at phase P0.

This repository contains only invented sample data; real documents never belong in it.

## Checks

Every pull request runs two GitHub Actions checks:

- **tests** — installs the pinned test dependencies and runs `pytest`.
- **licenses** — runs `scripts/list_licenses.py` offline and publishes the declared dependency listing to the run summary.

Run the same checks locally:

```sh
python3 -m pip install -r requirements-dev.txt
PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q
python3 scripts/list_licenses.py
```
