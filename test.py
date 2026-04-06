"""
test.py — AmiBroker Data Flush Utility
========================================
Removes ALL historical quote data from AmiBroker autonomously so the database
is clean and ready for a fresh daily feed.

  Strategy 1  (default — fastest & most reliable):
    "Clean Slate" folder method — deletes the A-Z / 0-9 / _ data subfolders
    while keeping broker.master (symbol list) and broker.workspace.
    AmiBroker must be CLOSED when this runs.

  Strategy 2  (OLE — slower, works while AmiBroker is minimised):
    Connects via Windows COM / OLE, iterates every symbol and removes all
    quotations, then calls SaveDatabase().
    Requires AmiBroker to be OPEN and uses the 32-bit/64-bit COM registration
    that matches your AmiBroker installation.

Usage:
    python test.py                     # Smart auto-detect (folder method if AB closed)
    python test.py --folder            # Force folder method  (AB must be closed)
    python test.py --ole               # Force OLE method    (AB must be open)
    python test.py --dry-run           # Preview what would be deleted, no changes
"""

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from dotenv import load_dotenv               # pip install python-dotenv

# ── Load AB_DB_PATH from .env ──────────────────────────────────────────────────
_HERE = Path(__file__).resolve().parent
load_dotenv(_HERE / ".env")

AB_DB_PATH = os.getenv("AB_DB_PATH", r"D:\AmiBroker\20_stocks")
AB_DB = Path(AB_DB_PATH)

# Subfolders that hold quote data  (0-9 are stored as single-digit folder names)
_DATA_FOLDER_NAMES: list[str] = [
    *[str(d) for d in range(10)],        # "0" … "9"
    *[chr(c) for c in range(0x41, 0x5B)], # "A" … "Z"
    "_",
]

# Files that must NEVER be deleted
_PROTECTED = {"broker.master", "broker.workspace"}


# ══════════════════════════════════════════════════════════════════════════════
# Helper utilities
# ══════════════════════════════════════════════════════════════════════════════

def _is_amibroker_running() -> bool:
    """Return True if any AmiBroker process is running."""
    try:
        output = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq broker.exe", "/NH"],
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
        )
        return "broker.exe" in output.lower()
    except Exception:
        return False          # can't tell — assume not running


def _hr(char: str = "─", width: int = 60) -> str:
    return char * width


def _folder_size_mb(folder: Path) -> float:
    total = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
    return total / (1024 * 1024)


# ══════════════════════════════════════════════════════════════════════════════
# Strategy 1 — Clean Slate folder method
# ══════════════════════════════════════════════════════════════════════════════

def flush_folder_method(dry_run: bool = False) -> bool:
    """
    Delete A-Z / 0-9 / _ data subfolders from the AmiBroker database directory.
    Returns True on success.
    """
    print(_hr("═"))
    print("  STRATEGY: Clean Slate Folder Method")
    print(f"  Database : {AB_DB}")
    print(_hr("═"))

    if not AB_DB.is_dir():
        print(f"\n[ERROR] Database folder not found: {AB_DB}")
        print("        Check AB_DB_PATH in your .env file.")
        return False

    # Safety guard
    if _is_amibroker_running():
        print("\n[ERROR] AmiBroker (broker.exe) is currently running!")
        print("        Close AmiBroker completely before using the folder method.")
        return False

    # Scan which subfolders exist
    targets: list[Path] = []
    for name in _DATA_FOLDER_NAMES:
        p = AB_DB / name
        if p.is_dir():
            targets.append(p)

    if not targets:
        print("\n[OK] No data folders found — database is already clean.")
        return True

    # Show what will be removed
    print(f"\n  Found {len(targets)} data folder(s) to remove:\n")
    total_mb = 0.0
    for t in targets:
        mb = _folder_size_mb(t)
        total_mb += mb
        print(f"    {'[DRY-RUN] WOULD DELETE' if dry_run else 'DELETING':25s}  {t.name}/  ({mb:.1f} MB)")

    print(f"\n  Total to remove: {total_mb:.1f} MB")

    if dry_run:
        print("\n[DRY-RUN] No files were deleted.  Remove --dry-run to apply.")
        return True

    # Verify protected files exist before deleting anything
    missing = [p for p in _PROTECTED if not (AB_DB / p).exists()]
    if missing:
        print(f"\n[WARN] Protected file(s) not found in {AB_DB}:")
        for m in missing:
            print(f"       • {m}")
        answer = input("\n  Continue anyway? [y/N] ").strip().lower()
        if answer != "y":
            print("[ABORTED]")
            return False

    # Delete
    failed = []
    for t in targets:
        try:
            shutil.rmtree(t)
            print(f"  ✓  Deleted  {t.name}/")
        except Exception as e:
            print(f"  ✗  FAILED   {t.name}/  ({e})")
            failed.append(t)

    print()
    if failed:
        print(f"[WARN] {len(failed)} folder(s) could not be deleted (files in use?).")
        return False

    print(_hr())
    print("  ✅  AmiBroker data flushed successfully.")
    print("  Symbols are preserved in broker.master.")
    print("  Restart AmiBroker — charts will be empty, ready for fresh data.")
    print(_hr())
    return True


# ══════════════════════════════════════════════════════════════════════════════
# Strategy 2 — OLE / COM method
# ══════════════════════════════════════════════════════════════════════════════

def flush_ole_method(dry_run: bool = False) -> bool:
    """
    Use AmiBroker's COM automation (OLE) to remove all quotations and save.
    AmiBroker must be OPEN and the COM server registered.
    Returns True on success.
    """
    print(_hr("═"))
    print("  STRATEGY: OLE / COM Automation Method")
    print(f"  Database : {AB_DB}")
    print(_hr("═"))

    try:
        import win32com.client          # pip install pywin32
    except ImportError:
        print("\n[ERROR] pywin32 is not installed.")
        print("        Run:  pip install pywin32")
        return False

    if not _is_amibroker_running():
        print("\n[ERROR] AmiBroker does not appear to be running.")
        print("        Start AmiBroker with your database open, then retry.")
        return False

    print("\n  Connecting to AmiBroker via OLE…")
    try:
        ab = win32com.client.Dispatch("Broker.Application")
    except Exception as e:
        print(f"\n[ERROR] Could not connect to AmiBroker COM server: {e}")
        print("        Make sure AmiBroker is open and COM registration matches")
        print("        (32-bit vs 64-bit).  Run regsvr32 broker.exe if needed.")
        return False

    stocks = ab.Stocks
    total  = stocks.Count
    print(f"  Connected. Found {total} symbol(s).\n")

    if dry_run:
        print(f"[DRY-RUN] Would remove all quotes from {total} symbol(s).")
        print("[DRY-RUN] No changes were made.  Remove --dry-run to apply.")
        return True

    removed_count = 0
    fail_count    = 0
    start         = time.time()

    for i in range(total):
        try:
            stk    = stocks.Item(i)
            quotes = stk.Quotations
            n      = quotes.Count
            # Remove from end to avoid index shifting
            for j in range(n - 1, -1, -1):
                quotes.Remove(j)
            removed_count += n
            elapsed = time.time() - start
            print(f"\r  [{i+1:4d}/{total}]  {stk.Ticker:12s}  cleared {n:6d} bars"
                  f"  —  {elapsed:.0f}s elapsed", end="", flush=True)
        except Exception as e:
            fail_count += 1
            print(f"\n  [WARN] Failed on symbol {i}: {e}")

    print()   # newline after progress

    print("\n  Saving database…")
    try:
        ab.SaveDatabase()
        ab.RefreshAll()
        print("  ✓  SaveDatabase() and RefreshAll() called successfully.")
    except Exception as e:
        print(f"  [WARN] SaveDatabase failed: {e}")

    elapsed = time.time() - start
    print()
    print(_hr())
    print(f"  ✅  OLE flush complete in {elapsed:.1f}s.")
    print(f"  Bars removed : {removed_count:,}")
    print(f"  Symbols      : {total - fail_count}/{total} succeeded")
    if fail_count:
        print(f"  [WARN] {fail_count} symbol(s) failed — check AmiBroker logs.")
    print(_hr())
    return True


# ══════════════════════════════════════════════════════════════════════════════
# Smart auto-detect
# ══════════════════════════════════════════════════════════════════════════════

def auto_flush(dry_run: bool = False) -> bool:
    """Choose the best strategy automatically."""
    running = _is_amibroker_running()
    print(_hr("═"))
    print("  AUTO-DETECT MODE")
    print(f"  AmiBroker running : {'YES — using OLE method' if running else 'NO  — using Folder method'}")
    print(_hr("═"))
    print()
    if running:
        return flush_ole_method(dry_run=dry_run)
    else:
        return flush_folder_method(dry_run=dry_run)


# ══════════════════════════════════════════════════════════════════════════════
# Entry point
# ══════════════════════════════════════════════════════════════════════════════

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Flush all historical quote data from an AmiBroker database.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--folder", action="store_true",
        help="Force folder-delete method (AmiBroker must be closed)",
    )
    group.add_argument(
        "--ole", action="store_true",
        help="Force OLE/COM method (AmiBroker must be open)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Preview what would be deleted without making any changes",
    )
    args = parser.parse_args()

    print()
    print(_hr("═"))
    print("  AmiBroker Data Flush Utility")
    print(f"  DB Path   : {AB_DB}")
    print(_hr("═"))
    print()

    ok: bool
    if args.folder:
        ok = flush_folder_method(dry_run=args.dry_run)
    elif args.ole:
        ok = flush_ole_method(dry_run=args.dry_run)
    else:
        ok = auto_flush(dry_run=args.dry_run)

    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
