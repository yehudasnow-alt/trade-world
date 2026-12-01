"""On a home computer the app is off most of the time: whatever it missed is filled in when it opens."""
from datetime import date, datetime, timezone

from metro import clock, paper, universe
from metro.db import PaperDaily, PaperOrder, PriceBar, Quote, kv_get, kv_set, session

FRI_EVE = datetime(2026, 11, 6, 18, 0, tzinfo=clock.NY)   # orders placed Friday evening, then the computer is turned off
WED_EVE = datetime(2026, 11, 11, 19, 0, tzinfo=clock.NY)  # opened again Wednesday evening (Mon 9, Tue 10, Wed 11 missed)


def _bar(s, t, d, o, h, l, c):
    s.merge(PriceBar(ticker=t, day=d, o=o, h=h, l=l, c=c, v=1e6))


def _setup(s):
    universe.sync_universe()
    ts = FRI_EVE.astimezone(timezone.utc).replace(tzinfo=None)
    for t, px in (("SPY", 600), ("AAPL", 200), ("MSFT", 400), ("NVDA", 180)):
        s.add(Quote(ticker=t, price=px, prev_close=px, ts=ts, source="test"))
    s.flush()
    for t, rows in {"AAPL": [(203, 206, 199, 204), (204, 205, 188, 190), (190, 192, 185, 191)],
                    "MSFT": [(401, 405, 396, 398), (398, 399, 381, 383), (383, 390, 380, 389)],
                    "NVDA": [(178, 186, 172, 185), (186, 187, 180, 181), (181, 183, 179, 182)],
                    "SPY": [(601, 604, 598, 603), (603, 604, 595, 596), (596, 600, 594, 599)]}.items():
        for d, (o, h, l, c) in zip((date(2026, 11, 9), date(2026, 11, 10), date(2026, 11, 11)), rows):
            _bar(s, t, d, o, h, l, c)
    s.flush()


def test_missed_days_are_replayed_on_the_daily_bars(isolated_env):
    with session() as s:
        _setup(s)
        buy = paper.place(s, "AAPL", "buy", 10, stop=189, target=230, now=FRI_EVE)   # market: Monday's open
        lim = paper.place(s, "MSFT", "buy", 5, kind="limit", trigger=382, now=FRI_EVE)  # touched Tuesday's low
        both = paper.place(s, "NVDA", "buy", 10, stop=175, target=186, now=FRI_EVE)   # Monday: stop and target in one bar
        for o in (buy, lim, both):
            o.ts = FRI_EVE.astimezone(timezone.utc).replace(tzinfo=None)
        assert buy.status == "pending"
        r = paper.catch_up(s, WED_EVE)
        assert r["days"] == 3
        assert buy.status == "filled" and buy.fill_price == 203
        stop = s.query(PaperOrder).filter(PaperOrder.parent_id == buy.id, PaperOrder.kind == "stop").one()
        tgt = s.query(PaperOrder).filter(PaperOrder.parent_id == buy.id, PaperOrder.kind == "limit").one()
        assert stop.status == "filled" and stop.fill_price == 189 and tgt.status == "cancelled"  # Tuesday's low went through it
        assert lim.status == "filled" and lim.fill_price == 382
        nstop = s.query(PaperOrder).filter(PaperOrder.parent_id == both.id, PaperOrder.kind == "stop").one()
        assert both.fill_price == 178 and nstop.status == "filled" and nstop.fill_price == 175  # the cautious reading
        days = s.query(PaperDaily).order_by(PaperDaily.day).all()
        assert [d.day for d in days] == [date(2026, 11, 9), date(2026, 11, 10), date(2026, 11, 11)]
        assert days[-1].spy == 599
        # nothing is replayed twice
        assert paper.catch_up(s, WED_EVE) == {"days": 0, "filled": 0}


def test_a_day_without_bars_waits(isolated_env):
    with session() as s:
        _setup(s)
        o = paper.place(s, "AAPL", "buy", 1, now=FRI_EVE)
        o.ts = FRI_EVE.astimezone(timezone.utc).replace(tzinfo=None)
        thu = datetime(2026, 11, 12, 18, 0, tzinfo=clock.NY)  # Thursday's bar is not in yet
        r = paper.catch_up(s, thu)
        assert r["days"] == 3 and o.status == "filled"
        assert kv_get(s, f"paper.checked.{paper.account(s).id}") == "2026-11-11"


def test_runner_catch_up_runs_what_is_due_and_reports(isolated_env, monkeypatch):
    from metro import jobs, pipeline
    from metro.jobs import Runner
    universe.sync_universe()
    calls = []

    class FakeAlpaca:
        pass

    monkeypatch.setattr(pipeline, "refresh_snapshots", lambda a: calls.append("quotes") or 3)
    monkeypatch.setattr(pipeline, "update_bars", lambda a, days=10, tickers=None: calls.append(("bars", days)) or 7)
    monkeypatch.setattr(pipeline, "compute_scores", lambda: calls.append("scores") or [])
    monkeypatch.setattr(jobs.alerts, "evaluate_rules", lambda: 0)
    monkeypatch.setattr(jobs.alerts, "dispatch", lambda: 0)
    monkeypatch.setattr(pipeline, "ready_sources", lambda: set())
    r = Runner()
    r.alpaca = FakeAlpaca()
    monkeypatch.setattr(r, "macro_tick", lambda: calls.append("macro") or "ok")
    monkeypatch.setattr(r, "universe_tick", lambda: calls.append("universe") or "ok")
    monkeypatch.setattr(r, "backup_tick", lambda: calls.append("backup") or "ok")
    with session() as s:
        kv_set(s, "job.macro", {"ok": True, "at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat()})
    assert r.catch_up() == "steps=6"
    assert "quotes" in calls and ("bars", 10) in calls and "scores" in calls and "backup" in calls and "macro" not in calls
    with session() as s:
        c = kv_get(s, "catchup")
    assert c["state"] == "done" and c["steps"] == 6 and all(x.endswith("✓") for x in c["done"])
    from fastapi.testclient import TestClient

    from metro.api import app
    assert TestClient(app).get("/api/status").json()["catchup"]["state"] == "done"
    # an hour later nothing is overdue but the prices: the quiet check does not show a banner
    calls.clear()
    with session() as s:
        kv_set(s, "catchup", {"state": "done"})
    r.catch_up(quiet=True)
    assert "backup" not in calls and "universe" not in calls


FLEX = """<FlexQueryResponse><FlexStatements count="1"><FlexStatement><OpenPositions>
<OpenPosition assetCategory="STK" symbol="AAPL" position="30" costBasisPrice="150" markPrice="200" positionValue="6000" percentOfNAV="40" currency="USD" levelOfDetail="SUMMARY"/>
<OpenPosition assetCategory="STK" symbol="VOO" position="10" costBasisPrice="400" markPrice="500" positionValue="5000" percentOfNAV="33" currency="USD" levelOfDetail="SUMMARY"/>
</OpenPositions><EquitySummaryByReportDateInBase total="15000" cash="4000"/></FlexStatement></FlexStatements></FlexQueryResponse>"""


def test_the_real_portfolio_in_full(isolated_env, monkeypatch):
    from fastapi.testclient import TestClient

    from metro import config, pipeline
    from metro.api import app
    from metro.sources import ibkr
    universe.sync_universe()
    pipeline.apply_flex(ibkr.parse_flex(FLEX))
    with session() as s:  # Apple moved since the statement; VOO has no live price (not in the S&P 500 list)
        s.add(Quote(ticker="AAPL", price=210, prev_close=200, ts=datetime(2026, 11, 10, 16), source="test"))
    c = TestClient(app)
    j = c.get("/api/portfolio").json()
    h = {r["t"]: r for r in j["holdings"]}
    a, v = h["AAPL"], h["VOO"]
    assert a["qty"] == 30 and a["cost"] == 150 and a["px"] == 210 and a["value"] == 6300 and a["cost_total"] == 4500
    assert a["pnl_usd"] == 1800 and round(a["pnl"], 1) == 40.0 and round(a["day_usd"]) == 300 and a["in_city"]
    assert v["px"] == 500 and v["value"] == 5000 and v["pnl_usd"] == 1000 and not v["in_city"] and not v["live_px"]
    T = j["totals"]
    assert T["value"] == 11300 and T["cash"] == 4000 and T["nav"] == 15300 and T["pnl_usd"] == 2800 and T["count"] == 2
    assert round(sum(r["w"] for r in j["holdings"]) + 4000 / 15300 * 100, 6) == 100
    assert j["holdings"][0]["t"] == "AAPL"  # largest first
    # refreshing needs the Flex keys; with them it runs in the background and reports back
    assert c.post("/api/portfolio/refresh").status_code == 400
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "t")
    monkeypatch.setenv("IBKR_FLEX_QUERY_ID", "q")
    config.get_settings.cache_clear()
    monkeypatch.setattr(ibkr, "fetch_flex", lambda *a, **k: FLEX.replace('position="30"', 'position="35"'))
    assert c.post("/api/portfolio/refresh").json()["started"]
    import time
    for _ in range(50):
        if c.get("/api/portfolio").json()["refresh"]["state"] == "done":
            break
        time.sleep(0.1)
    j = c.get("/api/portfolio").json()
    assert j["refresh"]["state"] == "done" and {r["t"]: r for r in j["holdings"]}["AAPL"]["qty"] == 35
