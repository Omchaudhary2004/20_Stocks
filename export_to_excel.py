"""
export_to_excel.py
------------------
Exports TODAY's bars from the NIFTY live SQLite database into a single
Excel workbook — one sheet per stock (security).

Usage:
    python export_to_excel.py
    python export_to_excel.py --db "D:\\path\\to\\nifty_live.db" --out my_export.xlsx
    python export_to_excel.py --all     # export ALL dates, not just today

Requirements:
    pip install pandas openpyxl
"""

import argparse
import sqlite3
import os
from datetime import datetime, date
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter


# ── CONFIG ─────────────────────────────────────────────────────────────────────
# Default DB is in the same folder as this script.
_HERE        = Path(__file__).resolve().parent
DB_PATH      = str(_HERE / "nifty_live.db")
DEFAULT_OUT  = f"nifty_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
TABLE_NAME   = "bars"
# ──────────────────────────────────────────────────────────────────────────────

HEADER_FILL  = PatternFill("solid", start_color="1F4E79", end_color="1F4E79")
HEADER_FONT  = Font(bold=True, color="FFFFFF", name="Arial", size=10)
DATA_FONT    = Font(name="Arial", size=10)
ALT_FILL     = PatternFill("solid", start_color="DCE6F1", end_color="DCE6F1")

MAP_PATH = str(_HERE / "security_id_map.json")

def load_security_names() -> dict[int, str]:
    import json
    if not os.path.exists(MAP_PATH):
        print(f"[WARN] {MAP_PATH} not found. Sheets will be named 'Stock_<id>'.")
        return {}
    try:
        with open(MAP_PATH, "r") as f:
            data = json.load(f)
            return {int(k): v for k, v in data.items()}
    except Exception as e:
        print(f"[WARN] Error reading security_id_map.json: {e}")
        return {}

SECURITY_NAMES = load_security_names()

def style_sheet(ws):
    """Apply professional styling to a worksheet."""
    for cell in ws[1]:
        cell.font      = HEADER_FONT
        cell.fill      = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for row_idx, row in enumerate(ws.iter_rows(min_row=2), start=2):
        fill = ALT_FILL if row_idx % 2 == 0 else None
        for cell in row:
            cell.font = DATA_FONT
            if fill:
                cell.fill = fill
            if isinstance(cell.value, (int, float)):
                cell.alignment = Alignment(horizontal="right")

    for col_idx, col in enumerate(ws.columns, start=1):
        max_len = max(
            (len(str(cell.value)) if cell.value is not None else 0 for cell in col),
            default=10,
        )
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 30)

    ws.freeze_panes = "A2"


def export_today(db_path: str, output_excel: str, today_only: bool = True) -> None:
    if not os.path.exists(db_path):
        print(f"[ERROR] Database not found: {db_path}")
        return

    today_str = str(date.today())
    conn      = sqlite3.connect(db_path)

    # ── Fetch all distinct security_ids ──────────────────────────────────────
    if today_only:
        query = f"""
            SELECT DISTINCT security_id
            FROM   "{TABLE_NAME}"
            WHERE  DATE(bar_time) = '{today_str}'
            ORDER  BY security_id
        """
        date_label = f"today ({today_str})"
    else:
        query = f"""
            SELECT DISTINCT security_id
            FROM   "{TABLE_NAME}"
            ORDER  BY security_id
        """
        date_label = "ALL dates"

    sec_ids = pd.read_sql_query(query, conn)["security_id"].tolist()

    if not sec_ids:
        print(f"[WARN] No data found for {date_label} in '{TABLE_NAME}'.")
        conn.close()
        return

    print(f"[INFO] Exporting {date_label} — {len(sec_ids)} stock(s) found.\n")

    sheets_written = 0
    with pd.ExcelWriter(output_excel, engine="openpyxl") as writer:
        for sec_id in sec_ids:
            ticker     = SECURITY_NAMES.get(sec_id, f"Stock_{sec_id}")
            sheet_name = ticker[:31]            # Excel sheet name limit

            if today_only:
                df = pd.read_sql_query(
                    f"""
                    SELECT bar_time, open, high, low, close, volume, oi, avg_price, net_change
                    FROM   "{TABLE_NAME}"
                    WHERE  security_id = ?
                      AND  DATE(bar_time) = ?
                    ORDER  BY bar_time ASC
                    """,
                    conn,
                    params=(sec_id, today_str),
                )
            else:
                df = pd.read_sql_query(
                    f"""
                    SELECT bar_time, open, high, low, close, volume, oi, avg_price, net_change
                    FROM   "{TABLE_NAME}"
                    WHERE  security_id = ?
                    ORDER  BY bar_time ASC
                    """,
                    conn,
                    params=(sec_id,),
                )

            if df.empty:
                print(f"  [SKIP] {ticker} — no rows")
                continue

            if "bar_time" in df.columns:
                df["bar_time"] = pd.to_datetime(df["bar_time"], errors="coerce")

            df.to_excel(writer, sheet_name=sheet_name, index=False)
            print(f"  ✓ {ticker:<15}  {len(df)} bars")
            sheets_written += 1

    conn.close()

    if sheets_written == 0:
        print("[WARN] No sheets written — output file may be empty.")
        return

    # Apply styling after all sheets are written
    wb = load_workbook(output_excel)
    for sname in wb.sheetnames:
        style_sheet(wb[sname])
    wb.save(output_excel)

    abs_path = os.path.abspath(output_excel)
    print(f"\n[SUCCESS] {sheets_written} sheet(s) → {abs_path}")


def main():
    parser = argparse.ArgumentParser(description="Export NIFTY SQLite DB to Excel")
    parser.add_argument("--db",  default=DB_PATH,    help="Path to SQLite database")
    parser.add_argument("--out", default=DEFAULT_OUT, help="Output Excel filename")
    parser.add_argument("--all", action="store_true",
                        help="Export ALL dates instead of today only")
    args = parser.parse_args()

    today_only = not args.all
    print("=" * 62)
    print("  NIFTY DB Exporter  —  SQLite → Excel")
    print(f"  DB     : {args.db}")
    print(f"  Out    : {args.out}")
    print(f"  Filter : {'Today only (' + str(date.today()) + ')' if today_only else 'ALL dates'}")
    print("=" * 62 + "\n")

    export_today(args.db, args.out, today_only=today_only)


if __name__ == "__main__":
    main()