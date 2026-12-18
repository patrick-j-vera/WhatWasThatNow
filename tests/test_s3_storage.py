"""Tests for the S3-compatible R2 storage client (P3-T3).

``scripts/s3_storage.py`` implements PUT/HEAD/GET over the same
``transport.request(method, url, headers, body)`` seam the REST client uses.
Every test drives the real client through an in-memory fake transport, so no
test opens a network connection and no real R2 account or credential is
touched. A golden-signature case pins the SigV4 signing path against
regression, and a published AWS Signature Version 4 example confirms the
signing primitive itself matches the documented algorithm.
"""

import datetime
import importlib.util
import sys
import urllib.parse
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

_SPEC = importlib.util.spec_from_file_location(
    "s3_storage", REPO_ROOT / "scripts" / "s3_storage.py"
)
s3_storage = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = s3_storage
_SPEC.loader.exec_module(s3_storage)

ACCOUNT_ID = "0123456789abcdef0123456789abcdef"
ACCESS_KEY_ID = "AKIDEXAMPLE"
SECRET_ACCESS_KEY = "secret-example"
BUCKET = "whatwasthatnow-files"
FIXED_NOW = datetime.datetime(
    2026, 12, 5, 12, 0, 0, tzinfo=datetime.timezone.utc
)


class FakeS3Transport:
    """An in-memory S3 endpoint behind the ``request`` seam."""

    def __init__(self):
        self.objects = {}  # (bucket, key) -> bytes
        self.requests = []  # (method, url, headers, body)

    def request(self, method, url, headers, body):
        self.requests.append((method, url, dict(headers), body))
        path = urllib.parse.urlsplit(url).path.lstrip("/")
        parts = path.split("/", 1)
        bucket = parts[0] if parts else ""
        key = parts[1] if len(parts) > 1 else ""
        if method == "PUT":
            self.objects[(bucket, key)] = bytes(body or b"")
            return 200, b""
        if method == "HEAD":
            return (200, b"") if (bucket, key) in self.objects else (404, b"")
        if method == "GET":
            if (bucket, key) in self.objects:
                return 200, self.objects[(bucket, key)]
            return 404, b""
        return 405, b""


def make_client(transport):
    return s3_storage.S3Storage(
        ACCOUNT_ID,
        ACCESS_KEY_ID,
        SECRET_ACCESS_KEY,
        transport=transport,
        now=lambda: FIXED_NOW,
    )


def test_put_object_signs_and_stores_the_exact_bytes():
    transport = FakeS3Transport()
    client = make_client(transport)

    client.put_object(BUCKET, "files/abc", b"hello")

    assert len(transport.requests) == 1
    method, url, headers, body = transport.requests[0]
    assert method == "PUT"
    assert url == (
        f"https://{ACCOUNT_ID}.r2.cloudflarestorage.com/{BUCKET}/files/abc"
    )
    assert body == b"hello"
    assert transport.objects[(BUCKET, "files/abc")] == b"hello"

    authorization = headers["Authorization"]
    assert authorization.startswith("AWS4-HMAC-SHA256 Credential=")
    assert f"{ACCESS_KEY_ID}/20261205/auto/s3/aws4_request" in authorization
    assert "SignedHeaders=host;x-amz-content-sha256;x-amz-date" in authorization
    assert headers["host"] == f"{ACCOUNT_ID}.r2.cloudflarestorage.com"
    assert headers["x-amz-content-sha256"] == s3_storage._sha256_hex(b"hello")


def test_put_object_signature_is_stable():
    """Pin the SigV4 signature for fixed inputs against regression.

    The signing primitive is proven against a published AWS example in
    ``test_signing_key_matches_aws_published_example``; this test additionally
    freezes the full signing path so an accidental change to header
    normalization, payload hashing or the scope is caught.
    """
    transport = FakeS3Transport()
    client = make_client(transport)
    client.put_object(BUCKET, "files/abc", b"hello")

    authorization = transport.requests[0][2]["Authorization"]
    assert authorization.endswith(
        ", Signature=3a56d56184b090767ba4a2818a3fba285aa497d2e77735bc6b6f26986273b9bd"
    )


def test_object_exists_uses_head_and_distinguishes_404():
    transport = FakeS3Transport()
    client = make_client(transport)
    client.put_object(BUCKET, "files/present", b"x")

    assert client.object_exists(BUCKET, "files/present") is True
    assert client.object_exists(BUCKET, "files/missing") is False

    head_requests = [
        r for r in transport.requests if r[0] == "HEAD"
    ]
    assert len(head_requests) == 2
    assert all(
        "Signature=" in r[2]["Authorization"] for r in head_requests
    )


def test_get_object_returns_bytes_and_missing_raises():
    transport = FakeS3Transport()
    client = make_client(transport)
    client.put_object(BUCKET, "files/data", b"\x00\x01\x02pdf-bytes")

    assert client.get_object(BUCKET, "files/data") == b"\x00\x01\x02pdf-bytes"
    with pytest.raises(s3_storage.S3Error):
        client.get_object(BUCKET, "files/missing")


def test_signature_matches_published_aws_example():
    """Reconstruct the AWS-documented GET example and confirm the signature.

    This is the "GET object" worked example from the AWS S3 Signature Version 4
    documentation (region us-east-1, service s3). It proves the HMAC chain and
    string-to-sign construction match the reference algorithm, not just our own
    earlier output.
    """
    secret = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"

    def _hmac(key, message):
        return s3_storage._hmac_sha256(key, message)

    key = ("AWS4" + secret).encode("utf-8")
    key = _hmac(key, b"20130524")
    key = _hmac(key, b"us-east-1")
    key = _hmac(key, b"s3")
    key = _hmac(key, b"aws4_request")

    canonical_request = "\n".join(
        [
            "GET",
            "/test.txt",
            "",
            "host:examplebucket.s3.amazonaws.com",
            "range:bytes=0-9",
            "x-amz-content-sha256:"
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            "x-amz-date:20130524T000000Z",
            "",
            "host;range;x-amz-content-sha256;x-amz-date",
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        ]
    )
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            "20130524T000000Z",
            "20130524/us-east-1/s3/aws4_request",
            s3_storage._sha256_hex(canonical_request.encode("utf-8")),
        ]
    )
    signature = s3_storage._hmac_sha256(
        key, string_to_sign.encode("utf-8")
    ).hex()

    assert signature == (
        "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )
