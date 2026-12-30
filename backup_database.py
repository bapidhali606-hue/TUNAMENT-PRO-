"""Create a consistent SQLite backup of the ZX OM FF database."""
from datetime import datetime
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "instance" / "tournament.db"
BACKUP_DIR = ROOT / "backups"

def main():
    if not SOURCE.exists():
        raise SystemExit(f"Database not found: {SOURCE}")
    BACKUP_DIR.mkdir(exist_ok=True)
    target = BACKUP_DIR / f"tournament-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    with sqlite3.connect(f"file:{SOURCE}?mode=ro", uri=True) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    print(f"Database backup created: {target}")

if __name__ == "__main__":
    main()
