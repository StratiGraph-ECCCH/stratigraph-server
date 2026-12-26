"""The case number of a problem reaches a page of another origin (E.D., 26 Dec
2026, question 1 of MICRO-PT128): a browser hides every header the CORS answer
does not name, and on a deliberate 502/503 the number is only in the header."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.mark.parametrize("name", ["X-EM-Problem", "X-EM-Room-Unreadable", "X-EM-Home-Room"])
def test_the_header_is_shown_to_another_origin(name):
    r = TestClient(app).get("/v1/health", headers={"Origin": "tauri://localhost"})
    shown = {h.strip().lower() for h in r.headers.get("access-control-expose-headers", "").split(",")}
    assert name.lower() in shown
