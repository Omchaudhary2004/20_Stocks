# 📈 20-Stock NSE Futures Live Data System

A two-script pipeline that fetches **live OHLCV bars** for 20 Nifty stock futures via the **Dhan API**, stores them in a local **SQLite database**, and pushes them in real-time into **AmiBroker** over OLE automation.

---

## 🗂️ Folder Contents

```
20_stocks_simu - Copy/
│
├── data_collector.py          ← Script 1: Polls Dhan API → writes bars to SQLite
├── data_pusher.py             ← Script 2: Reads SQLite → pushes to AmiBroker OLE
│
├── .env                       ← Your Dhan API credentials (do NOT share this file)
│
├── export_to_excel.py         ← Optional: exports today's SQLite bars to Excel
├── export_nifty.bat           ← Double-click shortcut to run the Excel export
├── run_nifty.bat              ← (Optional) Batch file to launch both scripts together
│
├── README.md                  ← This file
│
└── [auto-generated at runtime]
    D:\AmiBroker\Data\
    ├── nifty_live.db           ← SQLite database (bars table)
    └── nifty_live_state.json   ← Live in-progress bar sidecar (read by pusher)
```

---

## ⚙️ Requirements

### Python packages
```powershell
pip install pandas python-dotenv pywin32
```

| Package | Used by | Purpose |
|---|---|---|
| `pandas` | collector | Parse Dhan scrip master CSV |
| `python-dotenv` | collector | Load `.env` credentials |
| `pywin32` | pusher | OLE automation to AmiBroker |

### Other requirements
- **AmiBroker** must be installed and running before starting `data_pusher.py`
- **Dhan account** with API access — get your token from [Dhan Developer Portal](https://developer.dhan.co)
- **Windows machine** set to **IST timezone** (Asia/Kolkata)
- Folder `D:\AmiBroker\Data\` must exist (created automatically by collector)

---

## 🔑 Credentials Setup (`.env`)

Edit the `.env` file in this folder:
```
ACCESS_TOKEN = eyJ0eXAiOiJKV1Qi...   ← paste your Dhan access token
CLIENT_ID    = 1110899963             ← your Dhan client ID
```

> ⚠️ Tokens expire every ~24 hours. If you get API errors, generate a new token from the Dhan portal and update `.env`.

---

## 🚀 How to Start (Step by Step)

### Step 1 — Open AmiBroker
- Open AmiBroker
- Load your database: `D:\AmiBroker\20_stocks`

### Step 2 — Start the Collector (Terminal 1)
```powershell
cd "d:\Nifty option chain\GIG2\20_stocks_simu - Copy"
python data_collector.py
```

Watch the startup output. It will print a dict like:
```
[INFO] Copy this into data_pusher.py → SECURITY_ID_MAP:
SECURITY_ID_MAP = {
    67003: "RELIANCE",
    67025: "TCS",
    ...
}
```

> ✅ If you already have this pasted in `data_pusher.py`, skip to Step 3.  
> 📋 If not, copy the printed dict and paste it into `data_pusher.py` at the `SECURITY_ID_MAP = {` section.

### Step 3 — Start the Pusher (Terminal 2)
```powershell
cd "d:\Nifty option chain\GIG2\20_stocks_simu - Copy"
python data_pusher.py
```

### Step 4 — Watch AmiBroker
Bars for all 20 stocks will start appearing in AmiBroker every 5 seconds.

---

## 🔄 Data Flush Logic (Smart Day Detection)

### SQLite DB (`data_collector.py`)
On every startup, the collector checks the **date of the last bar** in the database:

| Scenario | Action |
|---|---|
| DB is **empty / new** | Start fresh, no deletion needed |
| Last entry is **TODAY** | ✅ Resume — keep existing bars, no data lost |
| Last entry is a **PAST DAY** | 🗑️ Delete ALL rows, reset counter, start today fresh |

> Example: Today is **6 April**. DB has data from **5 April** → all rows deleted, fresh start.  
> Example: Script restarted mid-day on **6 April**. DB already has 6 April bars → kept, collection resumes.

Also during runtime: at **midnight**, any partial open bar is flushed, then the table is cleared for the new day.

### AmiBroker (`data_pusher.py`)
On startup, the pusher scans all tickers in AmiBroker and **removes any bars that are not from today**. This keeps AmiBroker clean with only today's session data.

---

## ⚙️ Key Configuration Options

### `data_collector.py`
| Variable | Default | Description |
|---|---|---|
| `DB_PATH` | `D:\AmiBroker\Data\nifty_live.db` | SQLite file location |
| `LIVE_STATE_PATH` | `D:\AmiBroker\Data\nifty_live_state.json` | Sidecar JSON for live bar |
| `TICK_INTERVAL` | `5` | Seconds between API polls |
| `BAR_SECONDS` | `30` | Bar duration (must be multiple of TICK_INTERVAL) |
| `TARGET_STOCKS` | 20 stocks | List of NSE stock names to track |

### `data_pusher.py`
| Variable | Default | Description |
|---|---|---|
| `DB_PATH` | same as above | Must match collector |
| `AB_DB_PATH` | `D:\AmiBroker\20_stocks` | AmiBroker database folder |
| `POLL_EVERY` | `5` | Seconds between push cycles |
| `IST_OFFSET_HOURS` | `5.5` | Pre-adds 5h30m so AB displays IST correctly |
| `SECURITY_ID_MAP` | paste from collector | Maps Dhan security ID → AB ticker name |

---

## 📊 What Else You Can Keep in This Folder

| File | Purpose |
|---|---|
| `export_to_excel.py` | Export today's bars from SQLite to Excel for review |
| `export_nifty.bat` | Batch shortcut to run the export |
| `run_nifty.bat` | Batch file to open both scripts in separate windows |
| `backtest_data/` | Folder to store historical SQLite dumps per date |
| `logs/` | Folder to redirect console output for debugging |
| `analysis.py` | Custom script to query the live DB for stats |
| `alert_monitor.py` | Script to watch for price events and send notifications |

---

## 🛑 How to Stop

- **Collector**: Press `Ctrl+C` — it will flush any partial open bar before stopping cleanly.
- **Pusher**: Press `Ctrl+C` — stops immediately, AmiBroker retains pushed data.

---

## 🐛 Common Problems

| Symptom | Cause | Fix |
|---|---|---|
| `SECURITY_ID_MAP is empty!` | Map not pasted in pusher | Copy dict from collector output → paste in `data_pusher.py` |
| `Cannot connect to AmiBroker` | AmiBroker not open | Open AmiBroker first |
| API returns `{"status": "fail"}` | Token expired | Get new token from Dhan portal, update `.env` |
| Wrong time in AmiBroker (5h30m behind) | IST offset | Set `IST_OFFSET_HOURS = 5.5` in `data_pusher.py` |
| DB not found | Path doesn't exist | Ensure `D:\AmiBroker\Data\` folder exists |
| `pip install pywin32` needed | Missing dependency | Run `pip install pywin32` |

---

## 📐 Data Flow

```
Dhan API (NSE_FNO)
      │
      │  every 5s (TICK_INTERVAL)
      ▼
data_collector.py
      │  accumulates ticks into 30s bars
      │
      ├──▶ nifty_live.db          (completed bars, SQLite)
      │         bars table
      │         security_id | bar_time | O | H | L | C | volume | OI
      │
      └──▶ nifty_live_state.json  (current open bar, updated every tick)

data_pusher.py  (polls every 5s)
      │
      ├── reads nifty_live.db     → pushes completed bars to AmiBroker
      └── reads nifty_live_state.json → pushes live in-progress bar to AmiBroker

AmiBroker
      └── displays real-time 30s OHLCV bars for all 20 stocks
```
