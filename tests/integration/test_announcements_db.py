"""Saved feed files -> database -> stock page endpoint, on the synthetic test database."""

from __future__ import annotations

import gzip

import pytest
from fastapi.testclient import TestClient

from tests.unit.test_announcements import NIGHT, Provider, feed, item

pytestmark = pytest.mark.integration


def test_load_is_repeatable_and_served(test_db, tmp_path):
    from apps.api.main import app
    from common.settings import get_settings
    from data_engine.ingestion import announcements as A
    from database.models import Instrument
    from database.session import session_scope

    with session_scope() as s:
        inst = s.query(Instrument).order_by(Instrument.id).first()
        name, symbol = inst.name, inst.nse_symbol
    raw = feed(item(name=name), item(name=name, at="30-Dec-2026 20:00:00", text="New plant |SUBJECT: Updates"), item(name="Nobody"))
    A.save_feed(NIGHT, tmp_path, Provider(raw))
    bad = tmp_path / "2026" / "announcements_20261229_230000.pending.xml.gz"
    bad.write_bytes(gzip.compress(b"<html/>"))

    first = A.load_pending(tmp_path)
    assert first["files"] == 1 and first["new"] == 3 and len(first["errors"]) == 1
    bad.unlink()
    copy = tmp_path / "2026" / "announcements_20261230_235000.pending.xml.gz"
    copy.write_bytes(gzip.compress(raw))
    assert A.load_pending(tmp_path)["new"] == 0          # the later copy of the same day adds nothing

    c = TestClient(app, headers={"X-API-Key": get_settings().api_key})
    body = c.get(f"/api/v1/stocks/{symbol}/announcements").json()
    assert [r["kind"] for r in body["data"]] == ["Dividend", "Updates"]
    assert body["meta"]["collected_since"] == "2026-12-30T20:00:00"
    row = body["data"][0]
    assert row["symbol"] == symbol and row["announced_at"] == "2026-12-30T23:49:29" and row["first_saved_at"]

    def find(query):
        return c.get(f"/api/v1/announcements?{query}").json()["meta"]["total"]
    assert find("") == 3 and find(f"symbol={symbol.lower()}") == 2
    assert find("kind=divid") == 2 and find("q=new plant") == 1 and find("q=100%25") == 0
    assert find("since=2026-12-31") == 0 and find("since=2026-12-30&until=2026-12-30") == 3
    assert find("routine=true") == 0
    assert c.get("/api/v1/announcements/kinds").json()["data"][0] == {"kind": "Dividend", "routine": False, "n": 2}
    with session_scope() as s:
        assert A.relabel(s) == 0
    assert c.get("/api/v1/stocks/NOPE/announcements").status_code == 404
