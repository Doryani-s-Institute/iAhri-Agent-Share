"""Versioned, append-only local catalog. No network calls."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

DB = Path(__file__).resolve().parents[1] / "local" / "catalog.sqlite3"
FIELDS = set("game version id source name_zh name_tw name_en desc_zh desc_tw desc_en".split())


def validate(row):
    if not isinstance(row, dict) or row.keys() != FIELDS or not all(
        isinstance(v, str) and v.strip() for v in row.values()
    ):
        raise ValueError("Expected complete trilingual record")
    url = urlsplit(row["source"])
    if row["game"] not in ("poe1", "poe2") or url.scheme != "https" or not url.hostname or any(
        v is not None for v in (url.username, url.password)
    ) or url.query or url.fragment:
        raise ValueError("Check game and public source URL")


def add(db, row):
    validate(row)
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        with con:
            con.execute("CREATE TABLE IF NOT EXISTS entries(game TEXT, version TEXT, body TEXT)")
            body = dict(row, collected_at=datetime.now(timezone.utc).isoformat())
            con.execute("INSERT INTO entries VALUES(?,?,?)", (row["game"], row["version"], json.dumps(body)))
    finally:
        con.close()


def find(db, game, version, term):
    if not db.exists():
        return []
    con = sqlite3.connect(db)
    try:
        rows = con.execute("SELECT body FROM entries WHERE game=? AND version=? ORDER BY rowid DESC", (game, version))
        records = (json.loads(body) for (body,) in rows)
        fields = FIELDS - {"source", "version", "game"}
        return [row for row in records if any(term.casefold() in row[k].casefold() for k in fields)]
    finally:
        con.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    commands = cli.add_subparsers(dest="mode", required=True)
    commands.add_parser("add").add_argument("file", type=Path)
    search = commands.add_parser("find")
    search.add_argument("game", choices=("poe1", "poe2"))
    search.add_argument("version")
    search.add_argument("term")
    args = cli.parse_args()
    if args.mode == "add":
        add(DB, json.loads(args.file.read_text(encoding="utf-8-sig")))
    else:
        print(json.dumps(find(DB, args.game, args.version, args.term), ensure_ascii=False, indent=2))
