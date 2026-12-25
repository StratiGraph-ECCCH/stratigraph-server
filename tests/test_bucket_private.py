"""The bucket is private by rule (MICRO-DTC3): measured at start, said, refused.

* an anonymous GET answered 403 and an anonymous listing answered 403 → private;
* an object readable (200, or a `404 NoSuchKey`: the store let a stranger look)
  or a listing answered 200 → NOT private;
* nothing answered → not known (None), which is not «private»;
* with `EM_REQUIRE_PRIVATE_BUCKET=1` a bucket that is not private — or not
  known — stops the start, with the sentence; without it, the log says it;
* `/v1/admin/storage` carries the measure.

The real store is measured in `tests/test_assets_s3.py`.
"""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from app import assets as assets_module
from app import main as main_module
from app import s3client


def _answers(monkeypatch, read, listing):
    def fake(url, timeout):
        said = listing if "list-type=2" in url else read
        if isinstance(said, Exception):
            raise said
        return said
    monkeypatch.setattr(s3client, "_anonymous_status", fake)


@pytest.mark.parametrize("read,listing,private", [
    ((403, "AccessDenied"), (403, "AccessDenied"), True),
    ((200, ""), (403, "AccessDenied"), False),
    ((404, "NoSuchKey"), (403, "AccessDenied"), False),
    ((403, "AccessDenied"), (200, ""), False),
    ((404, "NoSuchBucket"), (403, "AccessDenied"), True),
    (OSError("refused"), OSError("refused"), None),
    ((403, "AccessDenied"), OSError("refused"), None),
])
def test_what_a_stranger_can_do(monkeypatch, read, listing, private):
    _answers(monkeypatch, read, listing)
    said = s3client.anonymous_access("http://store:9000", False, "em-assets")
    assert said["private"] is private, said


class _Store:
    bucket, endpoint = "em-assets", "http://store:9000"

    def __init__(self, said):
        self._said = said

    def check_private(self):
        self.privacy = dict(self._said)
        return self.privacy


OPEN = {"private": False, "anonymous_read": True, "anonymous_list": False,
        "detail": "anonymous GET of an object → 200"}
CLOSED = {"private": True, "anonymous_read": False, "anonymous_list": False,
          "detail": "→ 403; → 403"}
UNKNOWN = {"private": None, "anonymous_read": None, "anonymous_list": None,
           "detail": "did not answer"}


def test_required_and_not_private_does_not_start():
    with pytest.raises(RuntimeError, match="NOT private"):
        assets_module.require_private_bucket(_Store(OPEN), {"EM_REQUIRE_PRIVATE_BUCKET": "1"})


def test_required_and_not_known_does_not_start_either():
    with pytest.raises(RuntimeError, match="could not be measured"):
        assets_module.require_private_bucket(_Store(UNKNOWN), {"EM_REQUIRE_PRIVATE_BUCKET": "1"})


def test_required_and_private_starts():
    said = assets_module.require_private_bucket(_Store(CLOSED), {"EM_REQUIRE_PRIVATE_BUCKET": "1"})
    assert said["private"] is True and said["required"] is True


def test_not_required_starts_and_the_log_says_it(caplog):
    with caplog.at_level(logging.ERROR, logger="stratigraph.assets"):
        said = assets_module.require_private_bucket(_Store(OPEN), {})
    assert said["required"] is False
    assert any("is NOT private" in r.getMessage() for r in caplog.records)


def test_the_console_storage_page_carries_the_measure(monkeypatch):
    store = assets_module.InMemoryAssetStore()
    store.privacy = dict(OPEN, required=False)
    monkeypatch.setattr(main_module, "ASSET_STORE", store)
    monkeypatch.setattr(main_module, "_require_operator", lambda request: None)
    got = TestClient(main_module.app).get("/v1/admin/storage")
    assert got.status_code == 200, got.text
    assert got.json()["bucket_privacy"]["private"] is False
