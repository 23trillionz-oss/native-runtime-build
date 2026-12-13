#!/usr/bin/env python3
import json
import sqlite3
import tempfile
from pathlib import Path

if sqlite3.sqlite_version != "3.53.4":
    raise SystemExit(f"wrong SQLite runtime: {sqlite3.sqlite_version}")
with tempfile.TemporaryDirectory(prefix="v11-sqlite-smoke-") as td:
    db = Path(td) / "probe.sqlite3"
    con = sqlite3.connect(db)
    con.execute("PRAGMA foreign_keys=ON")
    mode = con.execute("PRAGMA journal_mode=WAL").fetchone()[0]
    if mode.lower() != "wal":
        raise SystemExit(f"WAL unavailable: {mode}")
    con.executescript("CREATE TABLE parent(id INTEGER PRIMARY KEY); CREATE TABLE child(pid INTEGER REFERENCES parent(id));")
    con.execute("INSERT INTO parent(id) VALUES (?)", (7,))
    con.execute("INSERT INTO child(pid) VALUES (?)", (7,))
    con.commit()
    try:
        con.execute("INSERT INTO child(pid) VALUES (999)")
    except sqlite3.IntegrityError:
        con.rollback()
    else:
        raise SystemExit("foreign-key enforcement absent")
    con.execute("PRAGMA wal_checkpoint(FULL)")
    if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
        raise SystemExit("quick_check failed")
    con.close()
    with sqlite3.connect(db) as check:
        if check.execute("SELECT count(*) FROM child").fetchone() != (1,):
            raise SystemExit("committed row did not survive close/reopen")
        if check.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise SystemExit("integrity_check failed")
print(json.dumps({"python_sqlite_version": sqlite3.sqlite_version, "wal": "PASS",
                  "foreign_keys": "PASS", "checkpoint": "PASS", "reopen": "PASS",
                  "integrity": "PASS"}, sort_keys=True))
