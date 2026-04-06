"""
data_pusher.py  (v2 — unified schema)
--------------------------------------
Pushes NIFTY bar data from SQLite → AmiBroker via OLE every 5 seconds.

SCHEMA:
  Reads from a single shared table "bars" with a security_id column.
  Matches data_collector.py v2 exactly.

THREE PROBLEMS FIXED vs v1:
─────────────────────────────────────────────────────────────────────
1. WRONG X-AXIS TIME IN AMIBROKER
   Root cause: AmiBroker's OLE Automation expects datetimes in LOCAL
   WALL-CLOCK time (tz-naive).  If the machine is set to IST
   (UTC+05:30) and you pass a tz-naive IST datetime, win32com passes
   it straight through → AmiBroker shows IST correctly.
   But if AmiBroker is internally configured as a UTC-base system it
   subtracts 05:30, showing 13:44 instead of 19:14.

   FIX A (try first — works for most setups):
     IST_OFFSET_HOURS = 0  → pass tz-naive datetime as-is.

   FIX B (if still wrong by exactly 5h30m):
     IST_OFFSET_HOURS = 5.5  → pre-add 5h30m before passing to OLE.
     This makes AmiBroker's internal subtraction land on IST.

2. WRONG TABLE / QUERY
   v1 queried tables named "RELIANCE", "TCS" etc.
   v2 queries the single "bars" table filtered by security_id.

3. TODAY-ONLY DATA
   Every query filters WHERE DATE(bar_time) = today.
   On startup, yesterday's bars are purged from AmiBroker automatically.
─────────────────────────────────────────────────────────────────────

SECURITY_ID_MAP:
  When data_collector.py starts, it PRINTS the exact SECURITY_ID_MAP
  dict to copy here.  Just paste it in below.

Requirements:
    pip install pywin32
"""

import json
import os
import sqlite3
import sys
import time
from datetime import datetime, date, time as dtime, timedelta
from pathlib import Path

from dotenv import load_dotenv

# Load .env from the same folder as this script
_ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=_ENV_PATH)

try:
    import win32com.client as wcl
    import pywintypes
except ImportError:
    print("[ERROR] pywin32 not installed.  Run:  pip install pywin32")
    sys.exit(1)

# ═══════════════════════════════════════════════════════════════════════════════
#  CONFIG — edit these to match your setup
# ═══════════════════════════════════════════════════════════════════════════════

# ── PATHS ─────────────────────────────────────────────────────────────────────
# DB and live-state live in the SAME FOLDER as this script.
_HERE = Path(__file__).resolve().parent

DB_PATH         = str(_HERE / "nifty_live.db")
LIVE_STATE_PATH = str(_HERE / "nifty_live_state.json")

# AmiBroker database folder — read from .env (AB_DB_PATH = ...).
# If not set in .env, falls back to the string below.
AB_DB_PATH = os.environ.get("AB_DB_PATH", r"D:\AmiBroker\20_stocks")

TABLE_NAME      = "bars"      # must match data_collector.py TABLE_NAME
POLL_EVERY      = 5           # seconds (clock-aligned)

# ── MARKET HOURS (IST) ────────────────────────────────────────────────────────────
MARKET_OPEN  = dtime(9, 15, 0)   # 09:15:00 IST — start collecting
MARKET_CLOSE = dtime(15, 30, 0)  # 15:30:00 IST — stop collecting

# ── TIME FIX ──────────────────────────────────────────────────────────────────
# 0.0  = pass IST datetime directly (try this first)
# 5.5  = pre-add 5h30m (use if AB shows time that is 5h30m behind IST)
IST_OFFSET_HOURS: float = 5.5

MAP_PATH = str(_HERE / "security_id_map.json")
SECURITY_ID_MAP: dict[int, str] = {}

def load_security_map() -> dict[int, str]:
    if not os.path.exists(MAP_PATH):
        return {}
    try:
        with open(MAP_PATH, "r") as f:
            data = json.load(f)
            return {int(k): v for k, v in data.items()}
    except Exception as e:
        print(f"[WARN] Error loading security map: {e}")
        return {}

# ═══════════════════════════════════════════════════════════════════════════════


# ── AMIBROKER CONNECTION ───────────────────────────────────────────────────────

def connect_amibroker() -> object:
    while True:
        try:
            AB = wcl.Dispatch("Broker.Application")
            try:
                AB.LoadDatabase(AB_DB_PATH)
                print(f"[AB]  Loaded database: {AB_DB_PATH}")
            except Exception:
                print("[AB]  LoadDatabase failed — using currently open DB.")
            print("[AB]  Connected to AmiBroker OK.")
            return AB
        except Exception as e:
            print(f"[ERROR] Cannot connect to AmiBroker: {e}")
            print("        Retrying in 10s — make sure AmiBroker is running…")
            time.sleep(10)


def ensure_stock(AB, ticker: str):
    ab_stock = AB.Stocks(ticker)
    if ab_stock is None:
        ab_stock            = AB.Stocks.Add(ticker)
        ab_stock.FullName   = ticker
        ab_stock.Continuous = True
    return ab_stock


# ── TIME HELPERS ───────────────────────────────────────────────────────────────

def parse_bar_time(bar_time_str: str) -> datetime | None:
    """
    Parse 'YYYY-MM-DD HH:MM:SS' → tz-naive datetime.
    Applies IST_OFFSET_HOURS correction if configured.
    """
    try:
        dt = datetime.strptime(bar_time_str, "%Y-%m-%d %H:%M:%S")
        if IST_OFFSET_HOURS:
            dt += timedelta(hours=IST_OFFSET_HOURS)
        return dt
    except (ValueError, TypeError):
        return None


def today_str() -> str:
    return date.today().strftime("%Y-%m-%d")


# ── DB HELPERS ─────────────────────────────────────────────────────────────────

def db_connect() -> sqlite3.Connection | None:
    if not os.path.exists(DB_PATH):
        return None
    try:
        return sqlite3.connect(DB_PATH, timeout=3)
    except Exception:
        return None


def check_schema() -> bool:
    """Verify the 'bars' table exists and has bar_time and security_id columns."""
    conn = db_connect()
    if conn is None:
        return False
    try:
        cursor = conn.cursor()
        cursor.execute(f'PRAGMA table_info("{TABLE_NAME}")')
        cols = {row[1] for row in cursor.fetchall()}
        return "bar_time" in cols and "security_id" in cols
    except Exception:
        return False
    finally:
        conn.close()


def get_new_bars_today(sec_id: int, after_id: int) -> list:
    """
    Fetch today's completed bars for security_id where id > after_id.
    Returns list of (id, bar_time, open, high, low, close, volume, oi).
    """
    conn = db_connect()
    if conn is None:
        return []
    try:
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT id, bar_time, open, high, low, close, volume, oi, avg_price
            FROM   "{TABLE_NAME}"
            WHERE  security_id = ?
              AND  DATE(bar_time) = ?
              AND  id > ?
            ORDER  BY id ASC
        """, (sec_id, today_str(), after_id))
        return cursor.fetchall()
    except Exception as e:
        print(f"  [DB] sec_id={sec_id}: {e}")
        return []
    finally:
        conn.close()


# ── LIVE STATE ─────────────────────────────────────────────────────────────────

def read_live_state() -> dict:
    try:
        with open(LIVE_STATE_PATH, "r") as f:
            return json.load(f)
    except Exception:
        return {}


# ── PUSH HELPERS ───────────────────────────────────────────────────────────────

def push_quote(quotes, dt: datetime,
               open_: float, high: float, low: float,
               close: float, volume: float, oi: float,
               avg_price: float = 0.0) -> None:
    """
    Add or update one bar at the given datetime.
    quotes.Add(dt) returns the existing quote if one exists at that dt,
    so calling repeatedly with the same dt updates in-place (no duplicates).
    avg_price is stored in Aux1 for use in AmiBroker formulas.
    """
    q         = quotes.Add(dt)
    q.Open    = open_
    q.High    = high
    q.Low     = low
    q.Close   = close
    q.Volume  = volume
    q.OpenInt = oi
    q.Aux1    = avg_price


def clear_old_bars_for_ticker(AB, ticker: str) -> None:
    """
    One-time startup cleanup: remove bars that are not from today
    from AmiBroker's in-memory data for this ticker.
    Strategy: read all quotes, keep only today's, clear and re-push.
    """
    today = today_str()
    try:
        ab_stock = ensure_stock(AB, ticker)
        quotes   = ab_stock.Quotations
        count    = quotes.Count
        if count == 0:
            return

        to_keep = []
        for i in range(count):
            q = quotes.Item(i)
            if hasattr(q, "Date") and q.Date is not None:
                if q.Date.strftime("%Y-%m-%d") == today:
                    to_keep.append((
                        q.Date,
                        float(q.Open),    float(q.High),
                        float(q.Low),     float(q.Close),
                        float(q.Volume),  float(q.OpenInt),
                        float(q.Aux1),
                    ))

        if len(to_keep) == count:
            return   # all bars already today — nothing to remove

        quotes.Clear()
        for dt, o, h, l, c, v, oi, avg in to_keep:
            push_quote(quotes, dt, o, h, l, c, v, oi, avg)
        ab_stock.IsDirty = True
        removed = count - len(to_keep)
        print(f"  [CLEANUP] {ticker}: removed {removed} stale bar(s)")
    except Exception as e:
        print(f"  [CLEANUP] {ticker}: {e}")


# ── PUSH CYCLES ────────────────────────────────────────────────────────────────

def push_completed_bars(AB, last_ids: dict) -> tuple[dict, int]:
    """Push all newly completed bars from SQLite for every mapped security."""
    total = 0
    for sec_id, ticker in SECURITY_ID_MAP.items():
        rows = get_new_bars_today(sec_id, last_ids.get(sec_id, 0))
        if not rows:
            continue
        try:
            ab_stock = ensure_stock(AB, ticker)
            quotes   = ab_stock.Quotations

            for row_id, bar_time_str, open_, high, low, close, volume, oi, avg_price in rows:
                dt = parse_bar_time(bar_time_str)
                if dt is None:
                    print(f"  [WARN] {ticker}: bad bar_time '{bar_time_str}' — skipped")
                    continue
                push_quote(quotes, dt,
                           float(open_     or 0), float(high      or 0),
                           float(low       or 0), float(close     or 0),
                           float(volume    or 0), float(oi        or 0),
                           float(avg_price or 0))

            ab_stock.IsDirty = True
            last_ids[sec_id] = rows[-1][0]
            total           += len(rows)

            last = rows[-1]
            print(
                f"  [DONE] {ticker:<15} {len(rows)} bar(s) "
                f"| {last[1]}  "
                f"O={last[2]:.2f} H={last[3]:.2f} L={last[4]:.2f} C={last[5]:.2f} "
                f"OI={last[7]}"
            )
        except Exception as e:
            print(f"  [ERROR] {ticker}: push_completed_bars — {e}")

    return last_ids, total


def push_live_bars(AB, live_state: dict) -> int:
    """
    Push the current in-progress bar for every security.
    live_state keys are security_id as strings (written by collector v2).
    """
    updated = 0
    for sec_id_str, state in live_state.items():
        try:
            sec_id = int(sec_id_str)
        except (ValueError, TypeError):
            continue

        ticker = SECURITY_ID_MAP.get(sec_id)
        if ticker is None:
            continue
        if state.get("open") is None:
            continue

        # Only push today's data
        bar_time_str = state.get("bar_time", "")
        if not bar_time_str or bar_time_str[:10] != today_str():
            continue

        dt = parse_bar_time(bar_time_str)
        if dt is None:
            continue

        try:
            ab_stock = ensure_stock(AB, ticker)
            quotes   = ab_stock.Quotations
            push_quote(
                quotes, dt,
                float(state.get("open",      0) or 0),
                float(state.get("high",      0) or 0),
                float(state.get("low",       0) or 0),
                float(state.get("close",     0) or 0),
                float(state.get("volume",    0) or 0),
                float(state.get("oi",        0) or 0),
                float(state.get("avg_price", 0) or 0),
            )
            ab_stock.IsDirty = True
            updated += 1
        except Exception as e:
            print(f"  [ERROR] {ticker}: push_live_bars — {e}")

    return updated


# ── CLOCK-ALIGNED SLEEP ────────────────────────────────────────────────────────

def sleep_until_next_tick(interval: int) -> None:
    now       = time.time()
    next_tick = (now // interval + 1) * interval
    time.sleep(max(0, next_tick - now))


# ── MARKET HOURS HELPERS ──────────────────────────────────────────────────────

def is_market_open(now: datetime | None = None) -> bool:
    """Return True if 'now' is within NSE trading hours (09:15–15:30 IST)."""
    if "--ignore-market-hours" in sys.argv:
        return True
    t = (now or datetime.now()).time()
    return MARKET_OPEN <= t < MARKET_CLOSE


def wait_for_market_open() -> None:
    """Block until 09:15 IST, printing periodic updates."""
    if "--ignore-market-hours" in sys.argv:
        return

    while True:
        now = datetime.now()
        t   = now.time()
        if MARKET_OPEN <= t < MARKET_CLOSE:
            return

        if t >= MARKET_CLOSE:
            tomorrow_open = datetime.combine(
                date.today() + timedelta(days=1), MARKET_OPEN
            )
            wait_secs = (tomorrow_open - now).total_seconds()
            print(
                f"\n[MARKET] Market closed. Next open: "
                f"{tomorrow_open.strftime('%Y-%m-%d %H:%M')} IST "
                f"({wait_secs/3600:.1f}h).  Pusher sleeping…"
            )
        else:
            today_open = datetime.combine(date.today(), MARKET_OPEN)
            wait_secs  = (today_open - now).total_seconds()
            print(
                f"\n[MARKET] Pre-market. NSE opens at "
                f"{today_open.strftime('%H:%M')} IST "
                f"({wait_secs/60:.0f} min).  Pusher sleeping…"
            )
        time.sleep(min(30, max(1, wait_secs)))


# ── MAIN ───────────────────────────────────────────────────────────────────────

def main() -> None:
    global SECURITY_ID_MAP
    # ── Wait for security map from collector ─────────────────────────────────
    print("[INFO] Waiting for data_collector.py to generate security_id_map.json...")
    while True:
        SECURITY_ID_MAP = load_security_map()
        if SECURITY_ID_MAP:
            print(f"[OK] Loaded {len(SECURITY_ID_MAP)} securities from map.\n")
            break
        time.sleep(2)

    print("=" * 68)
    print("  NIFTY Pusher v2  —  SQLite → AmiBroker OLE")
    print(f"  Table       : {TABLE_NAME}  (single shared, keyed by security_id)")
    print(f"  Poll every  : {POLL_EVERY}s (clock-aligned)")
    print(f"  IST offset  : {IST_OFFSET_HOURS:+.1f}h applied to bar timestamps")
    print(f"  Today filter: only {today_str()} bars pushed / kept in AB")
    print(f"  Securities  : {len(SECURITY_ID_MAP)} mapped")
    if "--ignore-market-hours" in sys.argv:
        print("  Simulation  : IGNORING MARKET HOURS")
    print("=" * 68 + "\n")

    AB = connect_amibroker()

    # ── Wait for DB ────────────────────────────────────────────────────────────
    print("[INFO] Waiting for DB to be ready…", end=" ", flush=True)
    waited = 0
    while not check_schema():
        time.sleep(2); waited += 2
        if waited % 10 == 0:
            print(f"  still waiting ({waited}s)…", end=" ", flush=True)
    print("ready ✓\n")

    # ── Startup: purge yesterday's bars from AmiBroker ────────────────────────
    print(f"[STARTUP] Clearing stale bars from AmiBroker (keeping only {today_str()})…")
    for ticker in SECURITY_ID_MAP.values():
        clear_old_bars_for_ticker(AB, ticker)
    AB.RefreshAll()
    print("[STARTUP] Cleanup done.\n")

    last_ids: dict = {sec_id: 0 for sec_id in SECURITY_ID_MAP}

    # ── Wait for market hours ───────────────────────────────────────────────────
    wait_for_market_open()
    print(f"[MARKET] Market is OPEN — pusher starting.\n")

    # ── Align to clock grid ───────────────────────────────────────────────────
    print("[INFO] Waiting for next clock-aligned tick…", end=" ", flush=True)
    sleep_until_next_tick(POLL_EVERY)
    print(f"aligned at {datetime.now().strftime('%H:%M:%S')}\n")

    reconnect_needed = False

    while True:
        if reconnect_needed:
            print("[RECONNECT] AmiBroker lost — reconnecting…")
            AB = connect_amibroker()
            reconnect_needed = False

        now = datetime.now()

        # ── Market-hours gate ──────────────────────────────────────────────────
        if not is_market_open(now):
            print(
                f"[{now.strftime('%H:%M:%S')}]  "
                "Outside market hours (09:15–15:30 IST) — pusher paused."
            )
            wait_for_market_open()     # blocks until 09:15
            print(f"[MARKET] Market reopened — pusher resuming.\n")
            # Reset last_ids so we re-push everything fresh today
            last_ids = {sec_id: 0 for sec_id in SECURITY_ID_MAP}
            sleep_until_next_tick(POLL_EVERY)
            continue

        now_str = now.strftime("%H:%M:%S")
        print(f"[{now_str}]  ── Push cycle ─────────────────────────────────")

        try:
            # 1. Completed bars from SQLite (today only)
            last_ids, completed = push_completed_bars(AB, last_ids)

            # 2. Live in-progress bar from sidecar JSON (today only)
            live_state   = read_live_state()
            live_updated = push_live_bars(AB, live_state)

            # 3. Single RefreshAll after both pushes
            AB.RefreshAll()

            # Summary line
            live_bar_time = ""
            if live_state:
                sample = next(iter(live_state.values()), {})
                bt = sample.get("bar_time", "")
                if bt:
                    live_bar_time = f"  live_bar={bt}"

            print(
                f"[{now_str}]  completed={completed} bars  "
                f"live={live_updated} symbols{live_bar_time}\n"
            )

        except pywintypes.com_error as e:
            print(f"[COM ERROR] {e} — will reconnect next cycle")
            reconnect_needed = True
        except Exception as e:
            print(f"[ERROR] Unexpected: {e}")

        sleep_until_next_tick(POLL_EVERY)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[STOPPED] Pusher stopped cleanly.")