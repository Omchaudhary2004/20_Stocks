"""
simulated_collector.py  (v2 — compatible with data_pusher.py v2)
-----------------------------------------------------------------
Simulates live market data for 20 Nifty stock futures WITHOUT
needing a Dhan API token.  Perfect for testing the full pipeline
(collector → SQLite → pusher → AmiBroker) during off-market hours.

Simulates:
  • trend phases + mean reversion
  • volatility clustering
  • sector correlation (banks / IT move together)
  • random price spikes
  • realistic volume + OI

HOW IT FITS IN:
  • Writes to the SAME nifty_live.db (single "bars" table, security_id key)
  • Writes the SAME nifty_live_state.json (keyed by security_id string)
  • data_pusher.py reads both — no changes needed there
  • Smart date-flush: only deletes old data if last entry is from a past day

USAGE:
  Run INSTEAD OF data_collector.py (not alongside it):
      python simulated_collector.py

  Then start data_pusher.py as normal.
"""

import json
import math
import os
import random
import sqlite3
import time
from datetime import datetime
from pathlib import Path

# ── PATHS (same folder as this script, matching data_collector.py) ─────────────
_HERE           = Path(__file__).resolve().parent
DB_PATH         = str(_HERE / "nifty_live.db")
LIVE_STATE_PATH = str(_HERE / "nifty_live_state.json")

TABLE_NAME    = "bars"   # must match data_collector.py and data_pusher.py
TICK_INTERVAL = 30        # seconds between ticks
BAR_SECONDS   = 30       # bar duration

# ── SECURITY ID MAP ────────────────────────────────────────────────────────────
# Must match what data_pusher.py has in its SECURITY_ID_MAP.
# These are the same IDs printed by data_collector.py on first run.
SECURITY_ID_MAP: dict[int, str] = {
    67003: "RELIANCE FUT",
    67025: "TCS FUT",
    66846: "HDFC BANK FUT",      
    2885: "RELIANCE",
    11536: "TCS",
    1333: "HDFC BANK",
    1594: "INFY",
    4963: "ICICIBANK",
    1394: "HINDUNILVR",
    1660: "ITC",
    3045: "SBIN",
    10604: "BHARTIARTL",
    1922: "KOTAKBANK",
    11483: "LT",
    7229: "HCLTECH",
    5900: "AXISBANK",
    317: "BAJFINANCE",
    3787: "WIPRO",
    236: "ASIANPAINT",
    10999: "MARUTI",
    3506: "TITAN",
    11532: "ULTRACEMCO",
    17963: "NESTLEIND",
}

# Reverse map: name → security_id
_NAME_TO_ID = {name: sid for sid, name in SECURITY_ID_MAP.items()}

# ── BASE PRICES ────────────────────────────────────────────────────────────────
BASE_PRICES: dict[str, float] = {
    "RELIANCE FUT": 2950, "TCS FUT": 3950,     "HDFC BANK FUT":  1650, "INFY":    1520,
    "RELIANCE": 2940,     "TCS": 3940,         "HDFC BANK":  1640,
    "ICICIBANK": 1050, "HINDUNILVR": 2500, "ITC":    420,  "SBIN":    720,
    "BHARTIARTL": 1250, "KOTAKBANK": 1750, "LT":    3600, "HCLTECH": 1450,
    "AXISBANK": 1100, "BAJFINANCE": 7100,  "WIPRO":   520, "ASIANPAINT": 3200,
    "MARUTI": 11000,  "TITAN":       3800, "ULTRACEMCO": 9200, "NESTLEIND": 24000,
}

BANKS = {"HDFC BANK FUT", "HDFC BANK", "ICICIBANK", "SBIN", "AXISBANK", "KOTAKBANK", "BAJFINANCE"}
IT    = {"TCS FUT", "TCS", "INFY", "HCLTECH", "WIPRO"}


# ── DATABASE ───────────────────────────────────────────────────────────────────

def init_db() -> None:
    """Create the single shared 'bars' table — identical schema to data_collector.py."""
    parent = os.path.dirname(DB_PATH)
    if parent:
        os.makedirs(parent, exist_ok=True)

    conn = sqlite3.connect(DB_PATH)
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
    print(f"[DB]  SQLite ready → {DB_PATH}  (table: {TABLE_NAME})\n")


def get_last_entry_date() -> str | None:
    """Return date of most recent bar (YYYY-MM-DD), or None if table is empty."""
    if not os.path.exists(DB_PATH):
        return None
    try:
        conn   = sqlite3.connect(DB_PATH, timeout=3)
        cursor = conn.cursor()
        cursor.execute(f'SELECT MAX(bar_time) FROM "{TABLE_NAME}"')
        row = cursor.fetchone()
        conn.close()
        return row[0][:10] if row and row[0] else None
    except Exception:
        return None


def flush_old_data(today: str) -> None:
    """Delete all rows and reset autoincrement counter."""
    print(f"\n{'='*60}")
    print(f"  NEW DAY: {today} — clearing '{TABLE_NAME}' table")
    print(f"{'='*60}\n")
    conn = sqlite3.connect(DB_PATH)
    conn.execute(f'DELETE FROM "{TABLE_NAME}"')
    conn.execute(f'DELETE FROM sqlite_sequence WHERE name="{TABLE_NAME}"')
    conn.commit()
    conn.close()
    print(f"[DB]  Table cleared for {today}.\n")


def flush_bar(sec_id: int, state: dict) -> None:
    """Write one completed bar to the shared 'bars' table."""
    if state["open"] is None:
        return
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.execute(f"""
        INSERT INTO "{TABLE_NAME}"
            (security_id, bar_time, open, high, low, close,
             volume, oi, avg_price, net_change, inserted_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        sec_id,
        state["bar_time"].strftime("%Y-%m-%d %H:%M:%S"),
        state["open"],
        state["high"],
        state["low"],
        state["close"],
        state["volume"],
        state["oi"],
        state["close"],                          # avg_price ≈ close in simulation
        round(state["close"] - state["open"], 2),
        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    ))
    conn.commit()
    conn.close()


# ── LIVE STATE SIDECAR ─────────────────────────────────────────────────────────
# Keys are security_id as strings — identical format to data_collector.py.

def write_live_state(bar_states: dict) -> None:
    """Atomically write open bar state for all stocks; keyed by security_id string."""
    snapshot: dict[str, dict] = {}
    for name, state in bar_states.items():
        if state["open"] is None:
            continue
        sec_id = _NAME_TO_ID[name]
        bt     = state["bar_time"]
        snapshot[str(sec_id)] = {
            "stock":    name,
            "bar_time": bt.strftime("%Y-%m-%d %H:%M:%S") if bt else None,
            "open":     state["open"],
            "high":     state["high"],
            "low":      state["low"],
            "close":    state["close"],
            "volume":   state["volume"],
            "oi":       state["oi"],
        }

    tmp = LIVE_STATE_PATH + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(snapshot, f)
        os.replace(tmp, LIVE_STATE_PATH)
    except Exception as e:
        print(f"  [WARN] Could not write live state: {e}")


# ── PRICE ENGINE ───────────────────────────────────────────────────────────────

class MarketEngine:
    def __init__(self) -> None:
        self.prices     = BASE_PRICES.copy()
        self.trend      = {s: random.uniform(-0.02, 0.02) for s in BASE_PRICES}
        self.volatility = {s: random.uniform(0.05, 0.25)  for s in BASE_PRICES}

    def tick(self) -> dict[str, float]:
        bank_bias = random.uniform(-0.15, 0.15)
        it_bias   = random.uniform(-0.12, 0.12)

        for s in BASE_PRICES:
            base = self.prices[s]

            self.trend[s]      += random.uniform(-0.002, 0.002)
            self.volatility[s] += random.uniform(-0.01,  0.01)
            self.volatility[s]  = max(0.03, min(self.volatility[s], 0.5))

            drift = self.trend[s] * 0.1
            noise = random.gauss(0, self.volatility[s])
            move  = drift + noise

            if s in BANKS:
                move += bank_bias
            if s in IT:
                move += it_bias

            if random.random() < 0.01:       # occasional spike
                move += random.uniform(-2, 2)

            move += (BASE_PRICES[s] - base) * 0.0003   # mean reversion

            self.prices[s] = max(1, round(base + move, 2))

        return self.prices


# ── HELPERS ────────────────────────────────────────────────────────────────────

def floor_to_bar(dt: datetime) -> datetime:
    epoch   = int(dt.timestamp())
    floored = (epoch // BAR_SECONDS) * BAR_SECONDS
    return datetime.fromtimestamp(floored).replace(microsecond=0)


def sleep_until_next_tick(interval: int) -> None:
    now       = time.time()
    next_tick = (now // interval + 1) * interval
    time.sleep(max(0, next_tick - now))


def make_empty_state() -> dict:
    return {
        "bar_time": None,
        "open":     None,
        "high":     None,
        "low":      None,
        "close":    None,
        "volume":   0,
        "oi":       random.randint(100_000, 200_000),
    }


# ── MAIN ───────────────────────────────────────────────────────────────────────

# Module-level so KeyboardInterrupt handler can flush partial bars
bar_states: dict[str, dict] = {}


def main() -> None:
    global bar_states
    stocks = list(BASE_PRICES.keys())


    print("=" * 60)
    print("  NIFTY Simulated Collector  v2  —  Sim → SQLite")
    print(f"  Table      : {TABLE_NAME}  (single shared, security_id key)")
    print(f"  Poll every : {TICK_INTERVAL}s  |  Bar size: {BAR_SECONDS}s")
    print(f"  Stocks     : {len(stocks)}")
    print(f"  DB         : {DB_PATH}")
    print(f"  Live state : {LIVE_STATE_PATH}")
    print("=" * 60 + "\n")

    # ── Init DB ───────────────────────────────────────────────────────────────
    init_db()

    # ── Smart date-flush (same logic as data_collector.py) ───────────────────
    today         = str(datetime.now().date())
    last_date_str = get_last_entry_date()

    if last_date_str is None:
        print(f"[DB]  DB is empty — starting fresh for {today}.\n")
    elif last_date_str == today:
        print(f"[DB]  Existing data is from TODAY ({today}) — resuming.\n")
    else:
        print(f"[DB]  Last entry is from {last_date_str} (not today) — flushing…")
        flush_old_data(today)

    # ── Write SECURITY_ID_MAP so pusher/exporter can read it dynamically ───────
    map_path = os.path.join(os.path.dirname(DB_PATH), "security_id_map.json")
    try:
        import json
        with open(map_path, "w") as f:
            json.dump(SECURITY_ID_MAP, f, indent=4)
        print(f"[INFO] Saved dynamic SECURITY_ID_MAP to {map_path}\n")
    except Exception as e:
        print(f"[WARN] Could not save security_id_map.json: {e}\n")

    # ── Init bar states ───────────────────────────────────────────────────────
    bar_states   = {name: make_empty_state() for name in stocks}
    current_date = datetime.now().date()

    engine         = MarketEngine()
    ticks_per_bar  = BAR_SECONDS // TICK_INTERVAL

    print(f"[INFO] {ticks_per_bar} ticks per {BAR_SECONDS}s bar")
    print("[INFO] Press Ctrl+C to stop.\n")

    # ── Align to clock grid ───────────────────────────────────────────────────
    print("[INFO] Waiting for next clock-aligned tick…", end=" ", flush=True)
    sleep_until_next_tick(TICK_INTERVAL)
    print(f"aligned at {datetime.now().strftime('%H:%M:%S')}\n")

    current_bar_time = None

    while True:
        now      = datetime.now()
        bar_time = floor_to_bar(now)

        # ── Midnight / new-day check ──────────────────────────────────────────
        if now.date() != current_date:
            for name, state in bar_states.items():
                if state["open"] is not None:
                    flush_bar(_NAME_TO_ID[name], state)
            current_date     = now.date()
            flush_old_data(str(current_date))
            bar_states       = {name: make_empty_state() for name in stocks}
            current_bar_time = None

        # ── Bar boundary crossed → flush completed bars ───────────────────────
        if current_bar_time is not None and bar_time != current_bar_time:
            flushed = 0
            for name, state in bar_states.items():
                if state["open"] is not None:
                    flush_bar(_NAME_TO_ID[name], state)
                    flushed += 1
                bar_states[name] = make_empty_state()

            print(
                f"[{now.strftime('%H:%M:%S')}]  "
                f"✦ Bar {current_bar_time.strftime('%H:%M:%S')} closed — "
                f"flushed {flushed}/{len(stocks)} bars\n"
            )

        current_bar_time = bar_time

        # ── Simulate tick & accumulate ────────────────────────────────────────
        prices = engine.tick()
        for name, price in prices.items():
            st = bar_states[name]
            if st["open"] is None:
                st["bar_time"] = bar_time
                st["open"]     = price
                st["high"]     = price
                st["low"]      = price
            st["close"]  = price
            st["high"]   = max(st["high"], price)
            st["low"]    = min(st["low"],  price)
            st["volume"] += random.randint(50, 300)
            st["oi"]     += random.randint(-20, 20)

        write_live_state(bar_states)

        # ── Status line ───────────────────────────────────────────────────────
        tick_num   = int((now.timestamp() % BAR_SECONDS) // TICK_INTERVAL) + 1
        next_flush = bar_time.replace(second=bar_time.second + BAR_SECONDS
                                      if bar_time.second + BAR_SECONDS < 60
                                      else bar_time.second + BAR_SECONDS - 60)
        rel_price  = bar_states["RELIANCE FUT"]["close"]
        tcs_price  = bar_states["TCS FUT"]["close"]
        print(
            f"[{now.strftime('%H:%M:%S')}]  "
            f"Bar {bar_time.strftime('%H:%M:%S')}  tick {tick_num}/{ticks_per_bar}  |  "
            f"RELIANCE={rel_price:.2f}  TCS={tcs_price:.2f}"
        )

        sleep_until_next_tick(TICK_INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[STOPPING] Flushing partial bars…")
        for name, state in bar_states.items():
            if state["open"] is not None:
                flush_bar(_NAME_TO_ID[name], state)
                print(f"  ✓ Flushed partial bar for {name}")
        print("[STOPPED] Simulated collector stopped cleanly.")
        try:
            if os.path.exists(LIVE_STATE_PATH):
                os.remove(LIVE_STATE_PATH)
        except Exception:
            pass