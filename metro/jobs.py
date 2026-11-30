"""Background schedule. Every job checks that its source is configured and records its last run."""
from __future__ import annotations

import logging
import traceback
from datetime import date, datetime, timedelta
from typing import Callable

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select

from . import alerts, brief, clock, pipeline
from .config import get_settings
from .db import Company, Holding, Watch, kv_get, kv_set, session, utcnow

log = logging.getLogger(__name__)


def _record(name: str, ok: bool, info: str = "") -> None:
    with session() as s:
        kv_set(s, f"job.{name}", {"ok": ok, "info": info[:500], "at": utcnow().isoformat()})


def safe(name: str, fn: Callable[[], object]) -> Callable[[], None]:
    def run() -> None:
        try:
            res = fn()
            _record(name, True, "" if res is None else str(res))
        except Exception as e:  # noqa: BLE001
            log.warning("job %s failed: %s", name, e)
            _record(name, False, f"{e}\n{traceback.format_exc()[-800:]}")
    run.__name__ = name
    return run


class Runner:
    def __init__(self) -> None:
        self.sched = BackgroundScheduler(timezone=clock.NY, job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 120})
        self.sec = self.alpaca = self.finnhub = self.engine = self.live = None

    # --- job bodies ---
    def sec_tick(self) -> str:
        new = pipeline.poll_current(self.sec)
        done = pipeline.process_new(self.sec)
        return f"new={len(new)} processed={done}"

    def sec_nightly(self) -> str:
        n = pipeline.sync_filings(self.sec, days=30)
        return f"new={n} processed={pipeline.process_new(self.sec, limit=400)}"

    def prices_tick(self) -> str:
        state = clock.session_state()
        if state == "closed" or (state in ("pre", "post") and clock.now_ny().minute % 5):
            return f"skip ({state})"
        return f"quotes={pipeline.refresh_snapshots(self.alpaca)}"

    def after_close(self) -> str:
        n = pipeline.update_bars(self.alpaca, days=10)
        self.score_tick(force=True)
        return f"bars={n}"

    def score_tick(self, force: bool = False) -> str:
        if not force and clock.session_state() != "open":
            return "skip"
        sc = pipeline.compute_scores()
        a = alerts.evaluate_rules()
        sent = alerts.dispatch()
        return f"scores={len(sc)} alerts={a} sent={sent}"

    def earnings_tick(self) -> str:
        return f"rows={pipeline.update_earnings(self.finnhub)}"

    def flex_tick(self) -> str:
        from .sources import ibkr
        n = pipeline.apply_flex(ibkr.parse_flex(ibkr.fetch_flex()))
        self.refresh_live_symbols()
        return f"positions={n}"

    def ai_tick(self) -> str:
        from .ai import runner
        from .ai import profile
        stats = runner.run_jobs(self.engine)
        prof = profile.run_profiles(self.engine, self.sec)
        return f"{stats} batches_done={runner.poll_batches(self.engine)} profiles={prof}"

    def ownership_tick(self, budget_s: float = 1500) -> str:
        """Who owns each company: the companies you follow first, then the stalest; all 500 within about a week."""
        import time as _t
        t0, n = _t.monotonic(), 0
        with session() as s:
            order = pipeline.ownership_order(s)
        for t in order:
            if _t.monotonic() - t0 > budget_s:
                break
            try:
                pipeline.refresh_ownership(self.sec, t)
                n += 1
            except Exception as e:  # noqa: BLE001
                log.warning("ownership %s: %s", t, e)
        return f"companies={n}"

    def macro_tick(self) -> str:
        """Once a day: the economy from FRED, and today's P/E of the whole index for its history."""
        from .analytics import macro as MA
        from .api import _market_rows
        from .sources import fred
        series = fred.fetch_all()
        with session() as s:
            if series:
                kv_set(s, "macro.series", series)
                kv_set(s, "macro.at", utcnow().isoformat())
            mv = MA.market_valuation(_market_rows(s))
            if mv["pe"]:
                hist = [h for h in (kv_get(s, "macro.pe_hist") or []) if h[0] != clock.now_ny().date().isoformat()]
                kv_set(s, "macro.pe_hist", (hist + [[clock.now_ny().date().isoformat(), round(mv["pe"], 2)]])[-2000:])
        return f"series={len(series)} pe={mv['pe'] and round(mv['pe'], 1)}"

    def upgrade_tick(self) -> str:
        """Once after an update that reads new fields from the SEC: re-read every company's facts (ten years, cash uses)."""
        with session() as s:
            if kv_get(s, "facts.version") == pipeline.FACTS_VERSION or not pipeline.filled_sources() & {"sec"}:
                return "up to date"
            comps = list(s.scalars(select(Company.ticker).where(Company.in_universe.is_(True))))
        n = 0
        for t in comps:
            try:
                pipeline.refresh_facts(self.sec, t)
                n += 1
            except Exception as e:  # noqa: BLE001
                log.warning("facts %s: %s", t, e)
        with session() as s:
            kv_set(s, "facts.version", pipeline.FACTS_VERSION)
        pipeline.compute_scores()  # ten years of sales feed the expected growth
        return f"companies={n}"

    def alerts_tick(self) -> str:
        """Rules every 5 minutes, day and night: an 8-K filed after the close must not wait for the next session."""
        a = alerts.evaluate_rules()
        return f"alerts={a} sent={alerts.dispatch()}"

    def brief_tick(self) -> str:
        b = brief.build()
        sent = alerts.send_telegram(brief.to_text(b))
        alerts.mark_digest_sent(datetime.now(clock.IL).date())
        with session() as s:
            kv_set(s, "brief.last", b)
        return f"sent={sent}"

    def live_portfolio(self, pf: dict) -> None:
        """Called from the IB Gateway thread about every 30 seconds with the open positions."""
        try:
            pipeline.apply_flex(pf, source="ibkr_live")
            self.refresh_live_symbols()
        except Exception as e:  # noqa: BLE001
            log.warning("live portfolio: %s", e)

    def refresh_live_symbols(self) -> None:
        if self.live:
            with session() as s:
                syms = list(s.scalars(select(Holding.ticker))) + list(s.scalars(select(Watch.ticker)))
            self.live.set_symbols(list(dict.fromkeys(syms)))

    def universe_tick(self) -> str:
        """The S&P 500 changes a few times a quarter: newcomers get their history now, leavers drop off the map."""
        from datetime import timedelta

        from .db import Filing
        from .universe import refresh_universe
        joined, left = refresh_universe()
        if joined:
            if self.sec:
                pipeline.sync_filings(self.sec, joined, days=400)
                for t in joined:
                    try:
                        pipeline.refresh_facts(self.sec, t)
                    except Exception as e:  # noqa: BLE001
                        log.warning("facts %s: %s", t, e)
                with session() as s:  # history is context: only the last three weeks get parsed and carded
                    for f in s.scalars(select(Filing).where(Filing.ticker.in_(joined), Filing.status == "new", Filing.filed < date.today() - timedelta(days=21))):
                        f.status = "skipped"
            if self.alpaca:
                pipeline.update_bars(self.alpaca, days=6 * 365, tickers=joined)
            pipeline.compute_scores()
        if joined or left:
            now = utcnow()
            with session() as s:
                for t in joined:
                    pipeline.add_event(s, t, now, "index", "joined", "watch", "נכנסה למדד S&P 500", dedupe=f"index:{t}:in:{now:%Y%m%d}")
                for t in left:
                    pipeline.add_event(s, t, now, "index", "left", "watch", "יצאה ממדד S&P 500", dedupe=f"index:{t}:out:{now:%Y%m%d}")
        return f"joined={','.join(joined) or '-'} left={','.join(left) or '-'}"

    def paper_tick(self) -> str:
        from . import paper
        with session() as s:
            return f"filled={paper.process(s)}"

    def paper_close(self) -> str:
        from . import paper
        with session() as s:
            paper.process(s)
            row = paper.snapshot_day(s)
            kv_set(s, f"paper.checked.{paper.account(s).id}", clock.last_session().isoformat())  # watched live today
            return f"nav={row.nav:,.0f}"

    def backup_tick(self) -> str:
        from . import backup, cloud
        cloud.prune_disk()
        files = backup.backup()
        return " ".join(f.name for f in files[:1]) + (f" (+{len(files) - 1} copy)" if len(files) > 1 else "")

    # --- catch-up: on a home computer the app is not always on ---
    @staticmethod
    def _overdue(name: str, hours: float) -> bool:
        """True when the job never ran, last failed, or last ran more than `hours` ago."""
        with session() as s:
            rec = kv_get(s, f"job.{name}")
        if not rec or not rec.get("ok"):
            return True
        try:
            at = datetime.fromisoformat(rec["at"])
        except (KeyError, ValueError):
            return True
        return (utcnow() - at).total_seconds() > hours * 3600

    @staticmethod
    def _gap_days(name: str, default: int) -> int:
        with session() as s:
            rec = kv_get(s, f"job.{name}") or {}
        try:
            return max(2, int((utcnow() - datetime.fromisoformat(rec["at"])).total_seconds() // 86400) + 2)
        except (KeyError, ValueError):
            return default

    def catch_up_steps(self, quiet: bool = False) -> list[tuple[str, str, Callable[[], object]]]:
        """What the app missed while it was closed, each step only when it is due. (name, Hebrew label, body)."""
        from .db import PriceBar
        st, steps = get_settings(), []
        if self.alpaca:
            steps.append(("prices_now", "מחירים עדכניים", lambda: f"quotes={pipeline.refresh_snapshots(self.alpaca)}"))
            with session() as s:
                last_bar = s.scalars(select(PriceBar.day).order_by(PriceBar.day.desc()).limit(1)).first()
            finished = clock.last_session()
            if finished == clock.now_ny().date() and clock.session_state() == "open":
                finished = clock.prev_trading_day(finished)
            # the full catch-up always re-reads the last days: a bar taken mid-session is replaced by the final one
            if not quiet or last_bar is None or last_bar < finished:
                days = max(10, (date.today() - last_bar).days + 5) if last_bar else 10
                steps.append(("after_close", "נרות יומיים לימים שפוספסו",
                              lambda: f"bars={pipeline.update_bars(self.alpaca, days=min(days, 400))}"))
        if self.sec and self._overdue("sec", 0.5):
            gap = min(400, self._gap_days("sec", 30))
            steps.append(("sec_nightly", f"דיווחים ל-SEC מ-{gap} הימים האחרונים",
                          lambda: f"new={pipeline.sync_filings(self.sec, days=gap)} processed={pipeline.process_new(self.sec, limit=400)}"))
        if st.flex_ready and self._overdue("flex", 20):
            steps.append(("flex", "התיק שלך מ-IBKR", self.flex_tick))
        if self.finnhub:
            if self._overdue("earnings", 20):
                steps.append(("earnings", "לוח דוחות רבעוניים", self.earnings_tick))
            if self._overdue("news", 3):
                steps.append(("news", "חדשות", lambda: f"added={pipeline.update_news(self.finnhub)}"))
        if self._overdue("universe", 24 * 3):
            steps.append(("universe", "רשימת חברות המדד", self.universe_tick))
        if self._overdue("macro", 20):
            steps.append(("macro", "נתוני מאקרו", self.macro_tick))
        steps.append(("paper_catchup", "הוראות בתיק הדמו", self.paper_catch_up))
        steps.append(("scores_catchup", "ציונים, הערכות שווי והתראות",
                      lambda: f"scores={len(pipeline.compute_scores())} alerts={alerts.evaluate_rules()} sent={alerts.dispatch()}"))
        if self._overdue("backup", 24):
            steps.append(("backup", "גיבוי", self.backup_tick))
        if self.sec and self._overdue("ownership", 24 * 3):
            steps.append(("ownership", "בעלי מניות (חלק, השאר בפעם הבאה)", lambda: self.ownership_tick(budget_s=240)))
        return steps

    def paper_catch_up(self) -> str:
        from . import paper
        with session() as s:
            r = paper.catch_up(s)
            n = paper.process(s)
        return f"days={r['days']} filled={r['filled']} live={n}"

    def catch_up(self, quiet: bool = False) -> str:
        """Bring everything up to date after the computer was off. The map works meanwhile with the last data;
        the page shows the progress from kv 'catchup'. `quiet` (the hourly check) only records the result."""
        with session() as s:
            if kv_get(s, "mode", "live") == "demo" or (kv_get(s, "bootstrap") or {}).get("state") == "running":
                return "skip"
        if self.needs_first_fill():
            return "skip (first fill runs)"
        steps = self.catch_up_steps(quiet)
        started = utcnow().isoformat()

        def note(i: int, label: str, state: str = "running", done: list | None = None) -> None:
            if quiet and state == "running":
                return
            with session() as s:
                kv_set(s, "catchup", {"state": state, "step": i, "steps": len(steps), "label": label, "started": started,
                                      "finished": utcnow().isoformat() if state != "running" else None, "done": done or []})

        done: list[str] = []
        for i, (name, label, body) in enumerate(steps, 1):
            note(i, label, done=done)
            safe(name, body)()
            with session() as s:
                rec = kv_get(s, f"job.{name}") or {}
            done.append(f"{label}: {'✓' if rec.get('ok') else '✗'}")
        note(len(steps), "", "done", done)
        return f"steps={len(steps)}"

    # --- wiring ---
    def start(self) -> list[str]:
        st = get_settings()
        on = []
        add = self.sched.add_job
        if st.sec_ready:
            from .sources.sec import SecClient
            self.sec = SecClient()
            add(safe("sec", self.sec_tick), "cron", day_of_week="mon-fri", hour="6-21", minute="*/2")
            add(safe("sec_nightly", self.sec_nightly), "cron", hour=2, minute=30)
            add(safe("ownership", self.ownership_tick), "cron", hour=1, minute=5)
            add(safe("upgrade", self.upgrade_tick), "date", run_date=datetime.now(clock.NY) + timedelta(minutes=3))
            on.append("SEC")
        if st.alpaca_ready:
            from .sources.alpaca import AlpacaClient
            self.alpaca = AlpacaClient()
            add(safe("prices", self.prices_tick), "cron", day_of_week="mon-fri", hour="4-19", minute="*")
            add(safe("after_close", self.after_close), "cron", day_of_week="mon-fri", hour=16, minute=25)
            on.append("Alpaca")
        add(safe("scores", self.score_tick), "cron", day_of_week="mon-fri", hour="9-15", minute="*/15")
        # reports land after the close and on weekends: the valuation follows them the same evening, not the next session
        add(safe("scores_evening", lambda: f"scores={len(pipeline.compute_scores())}"), "cron", day_of_week="mon-fri", hour=17, minute=40)
        add(safe("scores_weekend", lambda: f"scores={len(pipeline.compute_scores())}"), "cron", day_of_week="sat", hour=10, minute=10)
        # after an update the new fields (value by analysis, expected growth) should not wait for the next session
        add(safe("scores_boot", lambda: f"scores={len(pipeline.compute_scores())}"), "date", run_date=datetime.now(clock.NY) + timedelta(minutes=4))
        if st.finnhub_api_key:
            from .sources.finnhub import FinnhubClient
            self.finnhub = FinnhubClient()
            add(safe("earnings", self.earnings_tick), "cron", hour=17, minute=35)
            add(safe("news", lambda: f"added={pipeline.update_news(self.finnhub)}"), "cron", day_of_week="mon-fri", hour="7-19/2", minute=10)
            on.append("Finnhub")
        if st.flex_ready:
            add(safe("flex", self.flex_tick), "cron", day_of_week="mon-sat", hour=6, minute=40)
            on.append("IBKR Flex")
        if st.anthropic_api_key:
            from .ai.engine import Engine
            self.engine = Engine()
            add(safe("ai", self.ai_tick), "interval", minutes=10)
            on.append("Claude")
        hh, mm = (int(x) for x in st.brief_time.split(":"))
        add(safe("brief", self.brief_tick), "cron", hour=hh, minute=mm, timezone=clock.IL)
        add(safe("alerts", self.alerts_tick), "cron", minute="*/5")
        add(safe("backup", self.backup_tick), "cron", hour=3, minute=15)
        add(safe("macro", self.macro_tick), "cron", day_of_week="mon-fri", hour=16, minute=40)
        add(safe("macro_boot", self.macro_tick), "date", run_date=datetime.now(clock.NY) + timedelta(minutes=2))
        add(safe("paper", self.paper_tick), "cron", day_of_week="mon-fri", hour="9-15", minute="*")  # practice orders fill on live prices
        add(safe("paper_close", self.paper_close), "cron", day_of_week="mon-fri", hour=16, minute=5)
        add(safe("universe", self.universe_tick), "cron", day_of_week="mon-fri", hour=5, minute=20)
        if st.ibkr_live:
            from .sources.ibkr import IbkrLive
            self.live = IbkrLive(lambda rows: pipeline.update_quotes(rows, "ibkr"), on_portfolio=self.live_portfolio)
            self.refresh_live_symbols()
            self.live.start()
            add(self.refresh_live_symbols, "interval", minutes=10)
            on.append("IBKR live")
        with session() as s:  # at start nothing is running: a fill cut short by a restart resumes below
            bs = kv_get(s, "bootstrap") or {}
            if bs.get("state") == "running":
                kv_set(s, "bootstrap", {**bs, "state": "idle"})
        if self.needs_first_fill():
            # a fresh installation (in the cloud nobody is there to type `metro backfill`): fill it now, in the background
            add(safe("bootstrap", self.bootstrap_tick), "date", run_date=datetime.now(clock.NY) + timedelta(seconds=20))
        elif st.catch_up:
            # a home computer: whatever was missed while it was off, right away and then every hour (sleep, wake)
            add(safe("catchup", self.catch_up), "date", run_date=datetime.now(clock.NY) + timedelta(seconds=3))
        if st.catch_up:
            add(safe("catchup_hourly", lambda: self.catch_up(quiet=True)), "interval", hours=1,
                next_run_time=datetime.now(clock.NY) + timedelta(hours=1))
        self.sched.start()
        return on

    def needs_first_fill(self) -> set[str]:
        """Sources whose key is set but whose history was never pulled (a new installation, or a key added later)."""
        from .db import Company
        with session() as s:
            if kv_get(s, "mode", "live") == "demo":
                return set()
            has_live = s.scalars(select(Company.ticker).where(Company.in_universe.is_(True)).limit(1)).first() is not None
        return pipeline.ready_sources() - pipeline.filled_sources() if has_live else set()

    def bootstrap_tick(self) -> str:
        todo = self.needs_first_fill()
        if not todo:
            return "nothing to fill"
        with session() as s:
            bs = kv_get(s, "bootstrap") or {}
            kv_set(s, "bootstrap", {**bs, "state": "running", "started": utcnow().isoformat(), "sources": sorted(todo)})
        try:
            out = pipeline.backfill_all(only=todo)
        finally:
            with session() as s:
                bs = kv_get(s, "bootstrap") or {}
                kv_set(s, "bootstrap", {**bs, "state": "idle", "finished": utcnow().isoformat()})
        return " ".join(f"{k}={v}" for k, v in out.items())

    def stop(self) -> None:
        self.sched.shutdown(wait=False)
        if self.live:
            self.live.stop()
