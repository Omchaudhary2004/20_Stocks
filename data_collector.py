"""
data_collector.py  (v2 — unified schema)
-----------------------------------------
Fetches live quotes for NIFTY stock futures via Dhan API and aggregates
them into 30-second OHLCV bars stored in a SINGLE SQLite table: "bars".

SCHEMA CHANGE vs v1:
  v1 created one table PER stock (e.g. "RELIANCE", "TCS").
  v2 uses a single shared table "bars" with a security_id column.
  This matches what data_pusher.py v2 expects, and matches the DB
  screenshot (security_id 66713, 66721 etc. all in one table).

HOW TIMING WORKS:
  - Polls are clock-aligned to :00/:05/:10/:15/:20/:25/:30 marks
  - All ticks within a 30s window accumulate into one bar (O/H/L/C)
  - Bar flushes the moment the boundary crosses (before each poll)
  - high/low correctly reflect the FULL 30s window

LIVE STATE SIDECAR (nifty_live_state.json):
  After every tick the current open bar state is written to JSON.
  data_pusher.py reads this every 5s to update AmiBroker live.
  Keys are security_id integers (match SECURITY_ID_MAP in pusher).

TIME:
  All timestamps stored as IST wall-clock time (no UTC conversion).
  The machine must be set to IST (Asia/Kolkata).

NEW DAY HANDLING:
  On startup and on midnight crossing, the "bars" table is cleared.
  Only today's data is ever present in the DB.

Requirements:
    pip install pandas python-dotenv
"""

import http.client
import io
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

# ── ENV / AUTH ─────────────────────────────────────────────────────────────────
env_path = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=env_path)

ACCESS_TOKEN = os.environ.get("ACCESS_TOKEN", "")
CLIENT_ID    = os.environ.get("CLIENT_ID", "")

DHAN_HEADERS = {
    "access-token": ACCESS_TOKEN,
    "client-id":    CLIENT_ID,
    "Content-Type": "application/json",
    "Accept":       "application/json",
}

# ── CONFIG ─────────────────────────────────────────────────────────────────────
# All paths are relative to the folder this script lives in.
_HERE = Path(__file__).resolve().parent

DB_PATH         = str(_HERE / "nifty_live.db")
LIVE_STATE_PATH = str(_HERE / "nifty_live_state.json")
TABLE_NAME      = "bars"           # single shared table — matches pusher v2
TICK_INTERVAL   = 5                # seconds between API polls
BAR_SECONDS     = 30               # bar duration in seconds

# ── MARKET HOURS (IST) ────────────────────────────────────────────────────────
MARKET_OPEN  = dtime(9, 15, 0)    # 09:15:00 IST
MARKET_CLOSE = dtime(15, 30, 0)   # 15:30:00 IST

TARGET_STOCKS_FUT = {
    "RELIANCE": "RELIANCE FUT",
    "TCS": "TCS FUT",
    "HDFCBANK": "HDFC BANK FUT",
}

TARGET_STOCKS_EQ = {
    "RELIANCE": "RELIANCE",
    "TCS": "TCS",
    "HDFCBANK": "HDFC BANK",
    "INFY": "INFY",
    "ICICIBANK": "ICICIBANK",
    "HINDUNILVR": "HINDUNILVR",
    "ITC": "ITC",
    "SBIN": "SBIN",
    "BHARTIARTL": "BHARTIARTL",
    "KOTAKBANK": "KOTAKBANK",
    "LT": "LT",
    "HCLTECH": "HCLTECH",
    "AXISBANK": "AXISBANK",
    "BAJFINANCE": "BAJFINANCE",
    "WIPRO": "WIPRO",
    "ASIANPAINT": "ASIANPAINT",
    "MARUTI": "MARUTI",
    "TITAN": "TITAN",
    "ULTRACEMCO": "ULTRACEMCO",
    "NESTLEIND": "NESTLEIND",
}

assert BAR_SECONDS % TICK_INTERVAL == 0, (
    f"BAR_SECONDS ({BAR_SECONDS}) must be a multiple of TICK_INTERVAL ({TICK_INTERVAL})"
)
# ──────────────────────────────────────────────────────────────────────────────


# ── SCRIP MASTER ──────────────────────────────────────────────────────────────

def get_security_ids(fut_map: dict[str, str], eq_map: dict[str, str]) -> dict[int, str]:
    """
    Download Dhan scrip master CSV and resolve each stock name to its
    nearest-expiry FUTSTK security_id on NSE, and specific EQUITY security_ids.
    Returns {security_id: display_name}.
    """
    import urllib.request
    print("[SCRIP] Downloading scrip master CSV…")
    url = "https://images.dhan.co/api-data/api-scrip-master.csv"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw_csv = resp.read().decode("utf-8")

    df = pd.read_csv(io.StringIO(raw_csv), low_memory=False)
    df["SEM_EXPIRY_DATE"] = pd.to_datetime(df["SEM_EXPIRY_DATE"], errors="coerce")
    today   = pd.Timestamp(datetime.now().date())
    
    # Futures
    futstk  = df[
        (df["SEM_INSTRUMENT_NAME"].str.strip() == "FUTSTK") &
        (df["SEM_EXM_EXCH_ID"].str.strip()     == "NSE") &
        (df["SEM_EXPIRY_DATE"]                 >= today)
    ].copy()

    # Equities
    equity = df[
        (df["SEM_INSTRUMENT_NAME"].str.strip() == "EQUITY") &
        (df["SEM_EXM_EXCH_ID"].str.strip()     == "NSE")
    ].copy()

    print(f"[SCRIP] {len(futstk)} live FUTSTK contracts on NSE. {len(equity)} EQUITY contracts.\n")

    id_to_name: dict[int, str] = {}
    not_found: list[str] = []

    # Map Futures
    for search_prefix, display_name in fut_map.items():
        mask    = futstk["SEM_TRADING_SYMBOL"].str.upper().str.startswith(search_prefix.upper())
        matched = futstk[mask].sort_values("SEM_EXPIRY_DATE")
        if matched.empty:
            not_found.append(f"{search_prefix} (FUT)")
            continue
        row    = matched.iloc[0]
        sec_id = int(row["SEM_SMST_SECURITY_ID"])
        sym    = row["SEM_TRADING_SYMBOL"]
        exp    = row["SEM_EXPIRY_DATE"].strftime("%Y-%m-%d")
        id_to_name[sec_id] = display_name
        print(f"  ✓ {display_name:<15} secId={sec_id:<8} symbol={sym:<25} exp={exp}")

    # Map Equities
    for search_prefix, display_name in eq_map.items():
        mask    = equity["SEM_TRADING_SYMBOL"].str.upper() == search_prefix.upper()
        matched = equity[mask]
        if matched.empty:
            not_found.append(f"{search_prefix} (EQ)")
            continue
        row    = matched.iloc[0]
        sec_id = int(row["SEM_SMST_SECURITY_ID"])
        sym    = row["SEM_TRADING_SYMBOL"]
        id_to_name[sec_id] = display_name
        print(f"  ✓ {display_name:<15} secId={sec_id:<8} symbol={sym:<25} (SPOT)")

    if not_found:
        print(f"\n  [WARN] Not found in scrip master: {not_found}\n")
    print(f"\n[SCRIP] Resolved {len(id_to_name)}/{len(fut_map) + len(eq_map)} instruments.\n")
    return id_to_name


# ── DATABASE ──────────────────────────────────────────────────────────────────

def init_db(db_path: str) -> None:
    """Create the single shared 'bars' table if it doesn't exist."""
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    conn = sqlite3.connect(db_path)
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS "{TABLE_NAME}" (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            security_id INTEGER NOT NULL,
            bar_time    TEXT    NOT NULL,
            open        REAL    DEFAULT 0,
            high        REAL    DEFAULT 0,
            low         REAL    DEFAULT 0,
            close       REAL    DEFAULT 0,
            volume      INTEGER DEFAULT 0,
            oi          INTEGER DEFAULT 0,
            avg_price   REAL    DEFAULT 0,
            net_change  REAL    DEFAULT 0,
            inserted_at TEXT    NOT NULL
        )
    """)
    conn.execute(f"""
        CREATE INDEX IF NOT EXISTS "idx_bars_security_bar"
        ON "{TABLE_NAME}" (security_id, bar_time)
    """)
    conn.execute(f"""
        CREATE INDEX IF NOT EXISTS "idx_bars_id"
        ON "{TABLE_NAME}" (id)
    """)
    conn.commit()
    conn.close()
    print(f"[DB]  SQLite ready → {db_path}  (table: {TABLE_NAME})\n")


def flush_all_for_new_day(db_path: str, new_date: str) -> None:
    """Delete all rows from 'bars' and reset the autoincrement counter."""
    print(f"\n{'='*62}")
    print(f"  NEW DAY: {new_date} — flushing '{TABLE_NAME}' table")
    print(f"{'='*62}\n")
    conn = sqlite3.connect(db_path)
    conn.execute(f'DELETE FROM "{TABLE_NAME}"')
    conn.execute(f'DELETE FROM sqlite_sequence WHERE name="{TABLE_NAME}"')
    conn.commit()
    conn.close()
    print(f"[DB]  '{TABLE_NAME}' cleared for {new_date}.\n")


def get_last_entry_date(db_path: str) -> str | None:
    """
    Return the date (YYYY-MM-DD) of the most recent bar stored in the DB,
    or None if the table is empty or doesn't exist yet.
    """
    if not os.path.exists(db_path):
        return None
    try:
        conn = sqlite3.connect(db_path, timeout=3)
        cursor = conn.cursor()
        cursor.execute(f'SELECT MAX(bar_time) FROM "{TABLE_NAME}"')
        row = cursor.fetchone()
        conn.close()
        if row and row[0]:
            return row[0][:10]   # YYYY-MM-DD
        return None
    except Exception:
        return None


def flush_bar(db_path: str, state: dict) -> None:
    """Write one completed bar to the shared 'bars' table."""
    if state["open"] is None:
        return
    conn = sqlite3.connect(db_path, timeout=5)
    conn.execute(f"""
        INSERT INTO "{TABLE_NAME}"
            (security_id, bar_time, open, high, low, close,
             volume, oi, avg_price, net_change, inserted_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        state["security_id"],
        state["bar_time"].strftime("%Y-%m-%d %H:%M:%S"),
        state["open"],
        state["high"],
        state["low"],
        state["close"],
        state["volume"],
        state["oi"],
        state["avg_price"],
        state["net_change"],
        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    ))
    conn.commit()
    conn.close()


# ── LIVE STATE SIDECAR ────────────────────────────────────────────────────────

def write_live_state(path: str, bar_states: dict[str, dict]) -> None:
    """
    Atomically write current open bar state for all stocks to JSON.
    Keys are security_id integers (as strings, for JSON compatibility).
    The pusher resolves them via its SECURITY_ID_MAP.
    Written via temp-file + atomic rename — pusher never sees partial data.
    """
    snapshot: dict[str, dict] = {}
    for stock, state in bar_states.items():
        if state["open"] is None:
            continue
        bt = state["bar_time"]
        snapshot[str(state["security_id"])] = {
            "stock":    stock,
            "bar_time": bt.strftime("%Y-%m-%d %H:%M:%S") if bt else None,
            "open":     state["open"],
            "high":     state["high"],
            "low":      state["low"],
            "close":    state["close"],
            "volume":   state["volume"],
            "oi":       state["oi"],
        }

    tmp_path = path + ".tmp"
    try:
        with open(tmp_path, "w") as f:
            json.dump(snapshot, f)
        os.replace(tmp_path, path)   # atomic
    except Exception as e:
        print(f"  [WARN] Could not write live state: {e}")


# ── BAR STATE ─────────────────────────────────────────────────────────────────

def make_empty_state(sec_id: int) -> dict:
    return {
        "security_id": sec_id,
        "bar_time":    None,
        "open":        None,
        "high":        None,
        "low":         None,
        "close":       None,
        "volume":      0,
        "oi":          0,
        "avg_price":   0.0,
        "net_change":  0.0,
    }


def floor_to_bar(dt: datetime, bar_seconds: int) -> datetime:
    """Floor a datetime to the nearest bar boundary using epoch arithmetic."""
    epoch   = int(dt.timestamp())
    floored = (epoch // bar_seconds) * bar_seconds
    return datetime.fromtimestamp(floored).replace(microsecond=0)


def update_state(state: dict, ltp: float, volume: int, oi: int,
                 avg_price: float, net_change: float,
                 bar_time: datetime) -> None:
    if state["bar_time"] is None:
        state["bar_time"] = bar_time
    if state["open"] is None:
        state["open"] = ltp
    state["high"]       = max(state["high"] or ltp, ltp)
    state["low"]        = min(state["low"]  or ltp, ltp)
    state["close"]      = ltp
    state["volume"]     = volume
    state["oi"]         = oi
    state["avg_price"]  = avg_price
    state["net_change"] = net_change


# ── CLOCK-ALIGNED SLEEP ───────────────────────────────────────────────────────

def sleep_until_next_tick(interval: int) -> None:
    now       = time.time()
    next_tick = (now // interval + 1) * interval
    time.sleep(max(0, next_tick - now))


# ── MARKET HOURS HELPERS ──────────────────────────────────────────────────────

def is_market_open(now: datetime | None = None) -> bool:
    """Return True if 'now' is within NSE trading hours (09:15–15:30 IST)."""
    t = (now or datetime.now()).time()
    return MARKET_OPEN <= t < MARKET_CLOSE


def wait_for_market_open() -> None:
    """
    If called outside market hours, print a message and sleep until
    the next 09:15:00.  Returns immediately if already in market hours.
    """
    while True:
        now = datetime.now()
        t   = now.time()
        if MARKET_OPEN <= t < MARKET_CLOSE:
            return   # we're in market hours — go ahead

        if t >= MARKET_CLOSE:
            # After close today — wait until tomorrow's open
            from datetime import date, timedelta
            tomorrow_open = datetime.combine(
                date.today() + timedelta(days=1), MARKET_OPEN
            )
            wait_secs = (tomorrow_open - now).total_seconds()
            print(
                f"\n[MARKET] Market closed for today (15:30 IST passed).\n"
                f"         Next open: {tomorrow_open.strftime('%Y-%m-%d %H:%M:%S')} IST\n"
                f"         Sleeping {wait_secs/3600:.1f}h …"
            )
        else:
            # Before today's open
            today_open = datetime.combine(date.today(), MARKET_OPEN)
            wait_secs  = (today_open - now).total_seconds()
            print(
                f"\n[MARKET] Pre-market.  NSE opens at "
                f"{today_open.strftime('%H:%M:%S')} IST "
                f"({wait_secs/60:.0f} min away).  Sleeping…"
            )

        # Sleep in 30-second chunks so we can re-check and print updates
        time.sleep(min(30, max(1, wait_secs)))


# ── DHAN API ──────────────────────────────────────────────────────────────────

def fetch_quotes(security_ids: list[int]) -> dict:
    """POST to Dhan market feed and return {sec_id_str: quote_dict}."""
    payload = json.dumps({"NSE_FNO": security_ids})
    try:
        conn = http.client.HTTPSConnection("api.dhan.co", timeout=10)
        conn.request("POST", "/v2/marketfeed/quote", payload, DHAN_HEADERS)
        res  = conn.getresponse()
        body = res.read().decode()
        conn.close()

        raw = json.loads(body)
        if raw.get("status") != "success":
            print(f"  [API WARN] {body[:200]}")
            return {}
        fno_data = raw.get("data", {}).get("NSE_FNO", {})
        if not fno_data:
            print(f"  [API WARN] NSE_FNO key missing: {body[:200]}")
        return fno_data
    except Exception as e:
        print(f"  [API ERROR] {e}")
        return {}


# ── MAIN ──────────────────────────────────────────────────────────────────────

# Module-level so KeyboardInterrupt handler can flush partial bars
bar_states: dict[str, dict] = {}


def main() -> None:
    global bar_states

    print("=" * 66)
    print("  NIFTY Stock Futures Collector  v2  —  Dhan API → SQLite")
    print(f"  DB table    : {TABLE_NAME}  (single shared table, security_id key)")
    print(f"  Poll every  : {TICK_INTERVAL}s  |  Bar size: {BAR_SECONDS}s")
    print(f"  Live state  : {LIVE_STATE_PATH}")
    print(f"  Day handling: table cleared at startup + each midnight")
    print("=" * 66 + "\n")

    if not ACCESS_TOKEN:
        print("[ERROR] DHAN_ACCESS_TOKEN not set in .env")
        sys.exit(1)
    if not CLIENT_ID:
        print("[ERROR] DHAN_CLIENT_ID not set in .env")
        sys.exit(1)

    # ── Resolve security IDs ──────────────────────────────────────────────────
    id_to_name   = get_security_ids(TARGET_STOCKS_FUT, TARGET_STOCKS_EQ)
    security_ids = list(id_to_name.keys())
    if not security_ids:
        print("[ERROR] No security IDs resolved — check scrip master / stock names.")
        sys.exit(1)

    # Write the mapping so data_pusher.py and export_to_excel.py can read it dynamically
    map_path = os.path.join(os.path.dirname(DB_PATH), "security_id_map.json")
    try:
        with open(map_path, "w") as f:
            json.dump(id_to_name, f, indent=4)
        print(f"\n[INFO] Saved dynamic SECURITY_ID_MAP to {map_path}\n")
    except Exception as e:
        print(f"\n[WARN] Could not save security_id_map.json: {e}\n")

    # ── Init DB ───────────────────────────────────────────────────────────────
    init_db(DB_PATH)

    # ── Smart date-based flush ────────────────────────────────────────────────
    # Read the last bar's date from DB.
    #  • If DB is empty / brand-new   → nothing to flush, start fresh.
    #  • If last entry is TODAY       → keep existing bars, resume collection.
    #  • If last entry is a PAST DAY  → previous-day data; delete all & restart.
    current_date = datetime.now().date()
    last_date_str = get_last_entry_date(DB_PATH)

    if last_date_str is None:
        print(f"[DB]  DB is empty — starting fresh for {current_date}.\n")
    elif last_date_str == str(current_date):
        print(f"[DB]  Existing data is from TODAY ({current_date}) — "
              f"resuming without flush.\n")
    else:
        print(f"[DB]  Last entry is from {last_date_str} (not today: {current_date}) "
              f"— flushing stale data…")
        flush_all_for_new_day(DB_PATH, str(current_date))

    # ── Init bar states ───────────────────────────────────────────────────────
    bar_states = {
        name: make_empty_state(sec_id)
        for sec_id, name in id_to_name.items()
    }

    ticks_per_bar = BAR_SECONDS // TICK_INTERVAL
    print(f"[INFO] Tracking {len(security_ids)} instruments")
    print(f"[INFO] {ticks_per_bar} ticks per {BAR_SECONDS}s bar")
    print(f"[INFO] Market hours : {MARKET_OPEN.strftime('%H:%M')} – {MARKET_CLOSE.strftime('%H:%M')} IST")
    print("[INFO] Press Ctrl+C to stop.\n")

    # ── Wait for market open if needed ────────────────────────────────────────
    wait_for_market_open()
    print(f"[MARKET] Market is OPEN — starting data collection.\n")

    # ── Align to clock grid ───────────────────────────────────────────────────
    print("[INFO] Waiting for next clock-aligned tick…", end=" ", flush=True)
    sleep_until_next_tick(TICK_INTERVAL)
    print(f"aligned at {datetime.now().strftime('%H:%M:%S')}\n")

    current_bar_time: datetime | None = None

    while True:
        now      = datetime.now()
        bar_time = floor_to_bar(now, BAR_SECONDS)

        # ── Market-hours gate ─────────────────────────────────────────────────
        if not is_market_open(now):
            # Flush any partial bar that was open when market closed
            flushed_close = 0
            for stock, state in bar_states.items():
                if state["open"] is not None:
                    flush_bar(DB_PATH, state)
                    bar_states[stock] = make_empty_state(state["security_id"])
                    flushed_close += 1
            if flushed_close:
                print(
                    f"[{now.strftime('%H:%M:%S')}]  "
                    f"Market closed — flushed {flushed_close} partial bar(s).\n"
                )
            # Clear live state so pusher knows we're done
            try:
                if os.path.exists(LIVE_STATE_PATH):
                    os.remove(LIVE_STATE_PATH)
            except Exception:
                pass
            print(f"[{now.strftime('%H:%M:%S')}]  Outside market hours — sleeping…")
            wait_for_market_open()          # blocks until 09:15 next day
            print(f"[MARKET] Market reopened — resuming.\n")
            sleep_until_next_tick(TICK_INTERVAL)
            current_bar_time = None
            continue

        # ── Midnight / new-day check ──────────────────────────────────────────
        if now.date() != current_date:
            # Flush any partial bar before clearing
            for state in bar_states.values():
                if state["open"] is not None:
                    flush_bar(DB_PATH, state)
            current_date = now.date()
            flush_all_for_new_day(DB_PATH, str(current_date))
            bar_states = {
                name: make_empty_state(sec_id)
                for sec_id, name in id_to_name.items()
            }
            current_bar_time = None

        # ── Bar boundary crossed → flush completed bar ────────────────────────
        if current_bar_time is not None and bar_time != current_bar_time:
            flushed = 0
            for stock, state in bar_states.items():
                if state["open"] is not None:
                    flush_bar(DB_PATH, state)
                    flushed += 1
                bar_states[stock] = make_empty_state(state["security_id"])

            print(
                f"[{now.strftime('%H:%M:%S')}]  "
                f"✦ Bar {current_bar_time.strftime('%H:%M:%S')} closed — "
                f"flushed {flushed}/{len(bar_states)} bars\n"
            )

        current_bar_time = bar_time

        # ── Fetch ticks & accumulate ──────────────────────────────────────────
        fno_data = fetch_quotes(security_ids)

        if fno_data:
            updated = 0
            for sec_id_str, quote in fno_data.items():
                sec_id = int(sec_id_str)
                stock  = id_to_name.get(sec_id)
                if not stock:
                    continue
                ltp = float(quote.get("last_price", 0) or 0)
                if not ltp:
                    continue
                update_state(
                    state      = bar_states[stock],
                    ltp        = ltp,
                    volume     = int(quote.get("volume",        0) or 0),
                    oi         = int(quote.get("oi",            0) or 0),
                    avg_price  = float(quote.get("average_price", 0) or 0),
                    net_change = float(quote.get("net_change",    0) or 0),
                    bar_time   = bar_time,
                )
                updated += 1

            # Write sidecar JSON for pusher (keyed by security_id)
            write_live_state(LIVE_STATE_PATH, bar_states)

            next_flush = bar_time + timedelta(seconds=BAR_SECONDS)
            tick_num   = int((now.timestamp() % BAR_SECONDS) // TICK_INTERVAL) + 1
            print(
                f"[{now.strftime('%H:%M:%S')}]  "
                f"Bar {bar_time.strftime('%H:%M:%S')}  "
                f"tick {tick_num}/{ticks_per_bar}  |  "
                f"{updated}/{len(security_ids)} stocks  "
                f"(closes {next_flush.strftime('%H:%M:%S')})"
            )
        else:
            print(f"[{now.strftime('%H:%M:%S')}]  No data this tick.")

        sleep_until_next_tick(TICK_INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[STOPPING] Flushing partial bars…")
        conn = sqlite3.connect(DB_PATH, timeout=5)
        for stock, state in bar_states.items():
            if state["open"] is not None:
                flush_bar(DB_PATH, state)
                print(f"  ✓ Flushed partial bar for {stock}")
        print("[STOPPED] Collector stopped cleanly.")
        # Clear live state so pusher knows we've stopped
        try:
            if os.path.exists(LIVE_STATE_PATH):
                os.remove(LIVE_STATE_PATH)
        except Exception:
            pass