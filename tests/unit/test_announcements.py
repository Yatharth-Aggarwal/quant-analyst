"""Company announcements: the feed is read safely, matched carefully and never disturbs scoring."""

import gzip
from datetime import datetime, timedelta

import pytest

from data_engine.calendar import IST
from data_engine.ingestion import announcements as A
from data_engine.normalization.announcement_kind import describe
from data_engine.providers.base import ProviderError
from data_engine.providers.nse_announcements import parse_announcements, safe_url
from workers.jobs import news_jobs

NIGHT = datetime(2026, 12, 30, 23, 0, tzinfo=IST)


def item(name="Alpha &amp; Beta Limited", link="https://nsearchives.nseindia.in/corporate/ALPHA_30122026234908_x.pdf",
         text="Alpha has informed the Exchange about Dividend |SUBJECT: Dividend", at="30-Dec-2026 23:49:29"):
    return (f"<item><title>{name}</title><link>{link}</link><description>{text}</description>"
            f"<pubDate>{at}</pubDate></item>")


def feed(*items):
    return f'<rss version="2.0"><channel><title>NSE</title>{"".join(items)}</channel><text/></rss>'.encode()


class Provider:
    def __init__(self, raw):
        self.raw, self.calls = raw, 0

    def fetch_raw(self):
        self.calls += 1
        if isinstance(self.raw, Exception):
            raise self.raw
        return self.raw


def test_parse_reads_fields_and_drops_repeats():
    rows = parse_announcements(feed(item(), item()))
    assert len(rows) == 1
    r = rows[0]
    assert r["company_name"] == "Alpha & Beta Limited" and r["announced_at"] == datetime(2026, 12, 30, 23, 49, 29)
    assert r["subject"] == "Dividend" and r["detail"] == "Alpha has informed the Exchange about Dividend"


def test_parse_without_subject_keeps_the_text():
    assert parse_announcements(feed(item(text="Some news")))[0]["detail"] == "Some news"


def test_empty_feed_is_normal_but_other_content_is_not():
    assert parse_announcements(feed()) == []
    for bad in (b"<html>Access denied</html>", b"not xml", b'<!DOCTYPE x [<!ENTITY a "b">]><rss><channel/></rss>'):
        with pytest.raises(ProviderError):
            parse_announcements(bad)


def test_changed_date_format_is_an_error_not_a_quiet_loss():
    with pytest.raises(ProviderError):
        parse_announcements(feed(item(at="2026-12-30"), item(name="B", at="2026-12-30")))


def test_only_nse_https_links_become_links():
    assert safe_url("https://nsearchives.nseindia.com/a.pdf") and safe_url("https://www.nseindia.in/a")
    for bad in ("javascript:alert(1)", "http://nseindia.com/a", "https://evilnseindia.com/a", "https://nseindia.com.evil.io/", "-", ""):
        assert safe_url(bad) is None


def test_save_waits_forty_minutes_between_downloads(tmp_path):
    p = Provider(feed(item()))
    assert A.save_feed(NIGHT, tmp_path, p)["saved"]
    assert not A.save_feed(NIGHT + timedelta(minutes=25), tmp_path, p)["saved"]
    assert A.save_feed(NIGHT + timedelta(minutes=50), tmp_path, p)["saved"]
    assert p.calls == 2 and A.last_saved(tmp_path) == NIGHT + timedelta(minutes=50)


def test_empty_or_broken_feed_leaves_no_file(tmp_path):
    assert not A.save_feed(NIGHT, tmp_path, Provider(feed()))["saved"]
    with pytest.raises(ProviderError):
        A.save_feed(NIGHT, tmp_path, Provider(b"<html/>"))
    assert not list(tmp_path.rglob("*.*"))


def test_matching_by_name_then_symbol_and_never_on_a_shared_name():
    m = A.Matcher([(1, "ALPHA", "Alpha and Beta Ltd", True), (2, "TWIN1", "Twin Limited", True), (3, "TWIN2", "Twin Ltd", True),
                   (4, "GAMMA-RE", "GAMMA LTD", False), (5, "GAMMA", "Gamma Limited", True)])
    assert m("Gamma Limited", None) == 5
    assert m("Alpha & Beta Limited", None) == 1
    assert m("Twin Limited", None) is None
    assert m("Renamed Co", "https://nsearchives.nseindia.in/corporate/ALPHA_30122026234908_x.pdf") == 1
    assert m("Unknown", "https://nsearchives.nseindia.in/corporate/xbrl/REG30_PARA_B_24246_WebXMLFile.xml") is None


def test_job_reports_errors_instead_of_raising(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(A, "save_feed", boom)
    monkeypatch.setattr(A, "load_pending", boom)
    monkeypatch.setattr(A, "raw_dir", lambda: tmp_path)
    out = news_jobs.run(now=NIGHT)
    assert len(out["problems"]) == 2 and not out["stale"]
    old = tmp_path / "2026" / "announcements_20261225_230000.xml.gz"
    old.parent.mkdir()
    old.write_bytes(gzip.compress(feed(item())))
    assert news_jobs.run(now=NIGHT)["stale"]


def test_scoring_code_never_reads_announcements():
    from common.settings import PROJECT_ROOT
    for folder in ("quant_engine", "backtesting"):
        for f in (PROJECT_ROOT / folder).rglob("*.py"):
            assert "announcement" not in f.read_text(encoding="utf-8").lower(), f
    assert "news_jobs" not in (PROJECT_ROOT / "workers/jobs/nightly.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("subject, detail, kind, routine", [
    ("Bagging/Receiving of orders/contracts", "X Limited has informed the Exchange regarding a contract of Rs 40 crore",
     "New order or contract", False),
    ("Copy of Newspaper Publication", "X has informed the Exchange about Copy of Newspaper Publication", "Newspaper notice", True),
    ("Commencement or postponement (Sub-para 1-Para B)", "", "Start or delay of operations", False),
    ("Updates", "X has informed the Exchange regarding 'Credit Rating reaffirmed'.", "Credit rating", False),
    ("General Updates", "X has informed the Exchange about trading window", "General Updates", False),
    ("Change in Directors/KMP/SMP/Auditor/RTA", "", "Change in management or auditor", False),
    ("Something New", None, "Something New", False),
    (None, None, "Announcement", False),
])
def test_plain_words(subject, detail, kind, routine):
    d = describe(subject, detail)
    assert (d["kind"], d["routine"]) == (kind, routine)


def test_text_drops_the_filing_boilerplate():
    d = describe("Disruption of Operations", "Midwest Limited has informed the Exchange about a fire at its plant")
    assert d["text"] == "A fire at its plant"
