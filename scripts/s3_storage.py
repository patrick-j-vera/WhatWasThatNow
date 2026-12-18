"""S3-compatible object storage for Cloudflare R2, behind the transport seam.

WhatWasThatNow stores each cleared-folder original in R2 (RULE-1: the owner
keeps the original on their PC, so R2 holds the rebuildable cloud copy). R2
speaks the S3 protocol, so this module implements the small part of that
protocol the upload step needs - putting an object and checking whether one
exists - over the same ``transport.request(method, url, headers, body)`` seam
the REST client in ``scripts/cloudflare.py`` uses. A test substitutes a fake
transport with that method and never touches the network.

The seam shape is identical to ``scripts/cloudflare.py``'s with one
difference: object bodies are bytes rather than text, so ``request`` receives
a bytes ``body`` and returns ``(status, body_bytes)``. Requests are signed
with AWS Signature Version 4 using R2 access-key credentials (a separate
credential from the REST API token); the access key id and secret never appear
in a URL or an error message.

This module is standard library only.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import urllib.error
import urllib.parse
import urllib.request

R2_SERVICE = "s3"
R2_REGION = "auto"
R2_ENDPOINT_SUFFIX = ".r2.cloudflarestorage.com"


class S3Error(Exception):
    """An S3/R2 request or transport failure whose message is safe to print."""


class _UrllibTransport:
    """The real HTTP transport, implemented with ``urllib.request``.

    Unlike ``scripts/cloudflare.py``'s REST transport this one carries bytes,
    because S3 object bodies are binary.
    """

    def __init__(self, timeout=30):
        self.timeout = timeout

    def request(self, method, url, headers, body):
        """Perform one HTTP exchange and return ``(status, body_bytes)``."""
        data = None if body is None else bytes(body)
        request = urllib.request.Request(url, data=data, method=method)
        for name, value in headers.items():
            request.add_header(name, value)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except (urllib.error.URLError, OSError) as exc:
            raise S3Error(
                "could not reach R2 "
                f"({method}): {exc.__class__.__name__}: {exc}"
            ) from exc


def _sha256_hex(payload: bytes) -> str:
    """Return the lower-case SHA-256 hex digest of ``payload``."""
    return hashlib.sha256(payload).hexdigest()


def _hmac_sha256(key: bytes, message: bytes) -> bytes:
    return hmac.new(key, message, hashlib.sha256).digest()


def _signing_key(secret_access_key, date_stamp, region, service):
    """Derive the SigV4 signing key for one date/region/service scope."""
    key = ("AWS4" + secret_access_key).encode("utf-8")
    key = _hmac_sha256(key, date_stamp.encode("utf-8"))
    key = _hmac_sha256(key, region.encode("utf-8"))
    key = _hmac_sha256(key, service.encode("utf-8"))
    return _hmac_sha256(key, b"aws4_request")


def _uri_encode(value):
    """Percent-encode one URI path segment per the SigV4 rules.

    Unreserved characters (letters, digits, ``-``, ``.``, ``_``, ``~``) are
    left alone; every other byte is percent-encoded in upper case, including
    ``/``, because a key segment is one object name, not a directory path.
    """
    return urllib.parse.quote(value, safe="")


class S3Storage:
    """Put and check objects in an S3-compatible bucket (Cloudflare R2)."""

    def __init__(self, account_id, access_key_id, secret_access_key,
                 transport=None, region=R2_REGION, now=None):
        self.account_id = account_id
        self.access_key_id = access_key_id
        self.secret_access_key = secret_access_key
        self.transport = transport if transport is not None else _UrllibTransport()
        self.region = region
        self.host = f"{account_id}{R2_ENDPOINT_SUFFIX}"
        self._now = (
            now if now is not None
            else lambda: datetime.datetime.now(datetime.timezone.utc)
        )

    # -- signing ----------------------------------------------------------

    def _authorization(self, method, canonical_uri, headers, payload_hash,
                       amz_date, date_stamp):
        """Build the SigV4 ``Authorization`` header for one request."""
        canonical_headers = ""
        signed_headers = []
        for name in sorted(headers, key=lambda n: n.lower()):
            lower = name.lower()
            value = " ".join(str(headers[name]).split())
            canonical_headers += f"{lower}:{value}\n"
            signed_headers.append(lower)
        signed_headers_value = ";".join(signed_headers)

        canonical_request = "\n".join(
            [
                method,
                canonical_uri,
                "",  # no query string on these operations
                canonical_headers,
                signed_headers_value,
                payload_hash,
            ]
        )
        scope = f"{date_stamp}/{self.region}/{R2_SERVICE}/aws4_request"
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                _sha256_hex(canonical_request.encode("utf-8")),
            ]
        )
        signing_key = _signing_key(
            self.secret_access_key, date_stamp, self.region, R2_SERVICE
        )
        signature = hmac.new(
            signing_key, string_to_sign.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return (
            f"AWS4-HMAC-SHA256 Credential={self.access_key_id}/{scope}, "
            f"SignedHeaders={signed_headers_value}, Signature={signature}"
        )

    def _request(self, method, bucket, key, body=None):
        """Sign and perform one S3 request; return ``(status, body_bytes)``."""
        now = self._now()
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        canonical_uri = "/" + "/".join(
            _uri_encode(segment) for segment in f"{bucket}/{key}".split("/")
        )
        payload_hash = (
            _sha256_hex(bytes(body)) if body is not None else _sha256_hex(b"")
        )
        headers = {
            "host": self.host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        headers["Authorization"] = self._authorization(
            method, canonical_uri, headers, payload_hash, amz_date, date_stamp
        )
        url = f"https://{self.host}{canonical_uri}"
        return self.transport.request(method, url, headers, body)

    # -- operations -------------------------------------------------------

    def put_object(self, bucket, key, data):
        """Store ``data`` at ``key`` in ``bucket``; overwrite if present.

        S3 ``PUT`` is all-or-nothing, so a successful call leaves the complete
        object at ``key`` and a failed call leaves no partial object.
        """
        status, _ = self._request("PUT", bucket, key, body=bytes(data))
        if not 200 <= status < 300:
            raise S3Error(f"R2 PUT {bucket}/{key} failed: HTTP {status}")

    def object_exists(self, bucket, key):
        """Return True when ``bucket`` holds an object at ``key``."""
        status, _ = self._request("HEAD", bucket, key)
        if status == 404:
            return False
        if 200 <= status < 300:
            return True
        raise S3Error(f"R2 HEAD {bucket}/{key} failed: HTTP {status}")

    def get_object(self, bucket, key):
        """Return the bytes stored at ``key`` in ``bucket``.

        Raises ``S3Error`` when the object does not exist.
        """
        status, body = self._request("GET", bucket, key)
        if status == 404:
            raise S3Error(f"R2 GET {bucket}/{key} failed: object not found")
        if not 200 <= status < 300:
            raise S3Error(f"R2 GET {bucket}/{key} failed: HTTP {status}")
        return body
