# WhatWasThatNow

See who said what, and when.

WhatWasThatNow loads a whole document record, then answers questions as you would an AI chat assistant, with every answer drawn from those documents and citing its source: who said what, to whom, when, and whether the account changed.

Status: early work in progress at phase P4 (OCR and details).

This repository contains only invented sample data; real documents never belong in it.

## Setup

The setup script creates the D1 database, applies each SQL migration once,
and creates the R2 bucket, from one configuration file:

```sh
cp config/setup.example.conf config/setup.conf
```

Pick one authentication path.

### With `wrangler login` (no API token)

1. Log in once in an interactive terminal:

   ```sh
   wrangler login
   ```

2. Run the setup script with the wrangler transport twice, to confirm the
   second run is a safe no-op:

   ```sh
   python3 scripts/setup.py --config config/setup.conf --transport wrangler
   python3 scripts/setup.py --config config/setup.conf --transport wrangler
   ```

   The script checks `wrangler whoami --json` first and tells you to run
   `wrangler login` if you are not authenticated. Leave `account_id` blank
   when your login has one account, or set it in the config when your login
   has several; `config/setup.example.conf` describes the rules. The first
   run creates the database and bucket and applies the migrations; the second
   run reports that everything already exists. Cloudflare credential
   variables such as `CLOUDFLARE_API_TOKEN` are removed from the wrangler
   child environment (with a warning) so the login session is the only
   credential source.

### With an API token

1. Put the real account ID in `config/setup.conf` (the REST transport
   requires it; the example file leaves it blank):

   ```sh
   account_id = your-32-character-account-id
   ```

2. Put the token in your environment (never in the config file):

   ```sh
   export CLOUDFLARE_API_TOKEN=...
   ```

3. Run the setup script with the REST transport (the default) twice, to
   confirm the second run is a safe no-op:

   ```sh
   python3 scripts/setup.py --config config/setup.conf
   python3 scripts/setup.py --config config/setup.conf
   ```

Preview the plan offline with the fake transport:

```sh
python3 scripts/setup.py --dry-run --fake-transport --config config/setup.example.conf
```

## Fingerprinting the cleared folder

Only files the owner placed in the gitignored `cleared/` folder are processed.
The ingest step reads them and computes a SHA-256 fingerprint of each, without
modifying, moving or writing into the originals:

```sh
python3 ingest/fingerprint.py --cleared-folder cleared
```

The folder defaults to the repository's `cleared/` folder. For every readable
regular file it prints one `sha256  relative/path` line, using the same
lower-case hex digest as the `source_file.sha256` column, and returns a
non-zero status when a file cannot be read or the folder is missing; the
reason goes to standard error and the remaining files are still fingerprinted.
Symbolic links are skipped so a link cannot direct the reader outside the
cleared folder.

## Extracting text from the cleared folder

The text-extraction step reads each supported file in the cleared folder
strictly read-only and extracts its text:

- Digital PDFs are read page by page with pypdfium2.
- `.eml` email files are parsed with the standard `email` module.
- `.mbox` containers are parsed with the standard `mailbox` module.

Install the runtime dependency pinned in `requirements.txt` first (the
development dependencies in `requirements-dev.txt` include it too):

```sh
python3 -m pip install -r requirements.txt
```

```sh
python3 ingest/extract_text.py --cleared-folder cleared
```

The folder defaults to the repository's `cleared/` folder. It prints one JSON
object per extracted file; each PDF page's `needs_ocr` flag is true when the
page has no text layer or only a short stamp or header overlay (for example a
scanned page), so those pages are passed to P4's OCR step instead of being
guessed here. Email headers are decoded, duplicate headers are kept, and an
HTML-only body is converted to plain text. Attached files are never treated as
the message body, and a message with no inline body text is marked
`is_empty`; a non-empty file with no recognizable email headers is reported as
unreadable. The originals are never modified and symbolic links are skipped.
Files with a type this step does not extract (anything other than PDF, `.eml`
and `.mbox`) are reported as skipped without failing the run. A supported file
that cannot be extracted (unreadable or malformed) is reported on standard
error with a non-zero status, while the remaining files are still extracted.

## Uploading files and text

The upload step stores each supported cleared-folder file in R2 and its
extracted text in D1, recording every processing step in the `pipeline_run`
table. Scanned PDF pages (the pages the text-extraction step flags
`needs_ocr`) are OCR'd and stored with their recognized text and a confidence
value in `page.ocr_confidence`; every other page keeps a `NULL` confidence. It
then parses each extracted text unit into a `communication` (kind, subject,
sent date and precision, time zone, document date and Bates number) and the
sender and recipients into `identifier` and `participant` rows, so an email's
`From` party is recorded as both `author` and `sender` and its To/Cc/Bcc
parties as `to`/`cc`/`bcc`. It builds on the fingerprint and text-extraction
steps above, so it never opens an original for writing:

```sh
python3 ingest/upload.py --config config/setup.conf --cleared-folder cleared
```

It reads `account_id`, `database_name` and `r2_bucket_name` from the setup
config, the API token from the environment variable named by `api_token_env`
(default `CLOUDFLARE_API_TOKEN`), and R2 S3 credentials from
`R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY` (never from the config file).
The upload step uses the REST path only: set `transport = rest` in the config
and run `scripts/setup.py` first so the D1 database exists. It rejects the
`wrangler` transport.

The import is idempotent and resumable:

- A second run adds no duplicate `source_file` rows (deduplicated by SHA-256)
  and no duplicate R2 objects (the object key is derived from the SHA-256, so
  identical content always lands on the same key; two files with identical
  bytes share one row and one object). It also adds no duplicate
  `communication`, `identifier` or `participant` rows, because a file whose
  `store_details` step already succeeded is left untouched.
- Every step is recorded in `pipeline_run` as `pending`, `running`,
  `succeeded` or `failed`; an interrupted run resumes each file from its first
  incomplete step without corrupting or duplicating state.
- Files of a type the extraction step does not support are skipped, and a
  file that cannot be read, extracted, uploaded or stored is reported on
  standard error with a non-zero status while the other files still import.

Preview the whole path offline with the in-memory seams (a deterministic
in-memory OCR engine stands in for OCRmyPDF, so no OCR software is needed):

```sh
python3 ingest/upload.py --fake-transport --config config/setup.example.conf --cleared-folder data/sample
```

The real upload path OCRs scanned pages with OCRmyPDF and Tesseract, so those
binaries must be on `PATH` (OCRmyPDF 16.x also uses Ghostscript to rasterize
pages). `docs/plan.md` section 5 targets OCRmyPDF 17 or later, which removes
that Ghostscript dependency; the newest release on PyPI is pinned in
`requirements.txt`.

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
