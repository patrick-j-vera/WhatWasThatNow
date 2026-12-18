"""Cloudflare REST API client for D1 and R2, standard library only.

This module is the REST boundary where WhatWasThatNow talks to Cloudflare.
Everything Cloudflare-specific for that path lives here behind a small
transport seam: ``CloudflareClient`` takes a transport object whose
``request`` method performs one HTTP exchange, so the setup script and its
tests can substitute a fake transport and never touch the network. The setup
script's wrangler transport is the alternative boundary: it drives the
wrangler CLI with the owner's ``wrangler login`` session. Setup uses the REST
API for D1 database and migration administration and for R2 bucket
administration; object uploads use R2's S3-compatible interface in
``scripts/s3_storage.py`` behind the same seam, or this module can be swapped
for another storage backend without changing ``scripts/setup.py``.

The API token is used only to build the ``Authorization`` header. It is never
placed in a URL, never returned, and never interpolated into an error message;
the client raises ``CloudflareError`` with API error codes and messages, never
with the raw request.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

DEFAULT_BASE_URL = "https://api.cloudflare.com/client/v4"


class CloudflareError(Exception):
    """A Cloudflare API or transport failure whose message is safe to print."""


class _UrllibTransport:
    """The real HTTP transport, implemented with ``urllib.request``."""

    def __init__(self, timeout=30):
        self.timeout = timeout

    def request(self, method, url, headers, body):
        """Perform one HTTP exchange and return ``(status, response_text)``.

        ``body`` is a JSON string or ``None``. A transport-level failure
        (timeout, DNS, connection refused) raises ``CloudflareError`` with a
        message that names the reason but never the token or the full request.
        """
        data = None if body is None else body.encode("utf-8")
        request = urllib.request.Request(url, data=data, method=method)
        for name, value in headers.items():
            request.add_header(name, value)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as exc:
            raise CloudflareError(
                "could not reach Cloudflare "
                f"({method}): {exc.__class__.__name__}: {exc}"
            ) from exc


class CloudflareClient:
    """D1 and R2 operations over the Cloudflare REST API."""

    def __init__(self, account_id, token, transport=None,
                 base_url=DEFAULT_BASE_URL):
        self.account_id = account_id
        self.token = token
        self.transport = transport if transport is not None else _UrllibTransport()
        self.base_url = base_url.rstrip("/")

    # -- HTTP plumbing ----------------------------------------------------

    def _request_full(self, method, path, body=None):
        url = f"{self.base_url}{path}"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
        }
        payload = None
        if body is not None:
            payload = json.dumps(body)
            headers["Content-Type"] = "application/json"
        status, text = self.transport.request(method, url, headers, payload)
        return self._decode(method, path, status, text)

    def _request(self, method, path, body=None):
        return self._request_full(method, path, body).get("result")

    @staticmethod
    def _decode(method, path, status, text):
        try:
            data = json.loads(text) if text else {}
        except json.JSONDecodeError:
            data = {}
        if not 200 <= status < 300 or data.get("success") is False:
            raise CloudflareError(
                CloudflareClient._error_message(method, path, status, data)
            )
        return data

    @staticmethod
    def _error_message(method, path, status, data):
        errors = data.get("errors") or []
        details = []
        for error in errors:
            if not isinstance(error, dict):
                continue
            code = error.get("code")
            message = error.get("message")
            if code is not None and message:
                details.append(f"{code}: {message}")
            elif message:
                details.append(str(message))
            elif code is not None:
                details.append(f"code {code}")
        suffix = "; ".join(details) if details else f"HTTP {status}"
        return f"Cloudflare {method} {path} failed: {suffix}"

    # -- D1 ----------------------------------------------------------------

    def list_d1_databases(self):
        per_page = 100
        page = 1
        databases = []
        while True:
            data = self._request_full(
                "GET",
                f"/accounts/{self.account_id}/d1/database"
                f"?page={page}&per_page={per_page}",
            )
            result = data.get("result")
            page_databases = result if isinstance(result, list) else []
            databases.extend(page_databases)
            info = data.get("result_info") or {}
            total = info.get("total_count")
            if total is not None:
                if not page_databases or len(databases) >= total:
                    return databases
            elif len(page_databases) < per_page:
                return databases
            page += 1

    def create_d1_database(self, name):
        return self._request(
            "POST",
            f"/accounts/{self.account_id}/d1/database",
            {"name": name},
        )

    def _query_path(self, database_id):
        return f"/accounts/{self.account_id}/d1/database/{database_id}/query"

    @staticmethod
    def _rows(result):
        rows = []
        if isinstance(result, list):
            for statement_result in result:
                if isinstance(statement_result, dict):
                    rows.extend(statement_result.get("results") or [])
        return rows

    def query_d1(self, database_id, sql):
        result = self._request(
            "POST", self._query_path(database_id), {"sql": sql}
        )
        return self._rows(result)

    def batch_d1(self, database_id, statements):
        """Run ``statements`` as one atomic D1 batch.

        D1 applies a batch as a single transaction, so either every statement
        takes effect or none does.
        """
        result = self._request(
            "POST",
            self._query_path(database_id),
            {"batch": [{"sql": sql} for sql in statements]},
        )
        return self._rows(result)

    # -- R2 ----------------------------------------------------------------

    def list_r2_buckets(self):
        per_page = 100
        cursor = None
        buckets = []
        while True:
            query = f"?per_page={per_page}"
            if cursor:
                query += f"&cursor={cursor}"
            data = self._request_full(
                "GET", f"/accounts/{self.account_id}/r2/buckets{query}"
            )
            result = data.get("result")
            page_buckets = []
            if isinstance(result, dict):
                page_buckets = result.get("buckets") or []
            elif isinstance(result, list):
                page_buckets = result
            buckets.extend(
                bucket.get("name") for bucket in page_buckets
                if isinstance(bucket, dict)
            )
            info = data.get("result_info") or {}
            next_cursor = info.get("cursor")
            if next_cursor is None and isinstance(result, dict):
                next_cursor = result.get("cursor")
            if not next_cursor:
                return buckets
            cursor = next_cursor

    def r2_bucket_exists(self, name):
        return name in self.list_r2_buckets()

    def create_r2_bucket(self, name):
        return self._request(
            "POST",
            f"/accounts/{self.account_id}/r2/buckets",
            {"name": name},
        )
