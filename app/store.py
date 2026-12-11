import json
import sqlite3
from contextlib import closing


class Requests:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS requests (
                id INTEGER PRIMARY KEY, draft_id TEXT NOT NULL UNIQUE,
                created_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                scenario TEXT NOT NULL, fields TEXT NOT NULL)""")

    def save(self, draft_id, scenario, fields):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""INSERT INTO requests(draft_id, scenario, fields) VALUES (?, ?, ?)
                       ON CONFLICT(draft_id) DO NOTHING""",
                       (draft_id, scenario, json.dumps(fields, ensure_ascii=False)))
            return str(db.execute("SELECT id FROM requests WHERE draft_id=?", (draft_id,)).fetchone()[0])

    def entries(self):
        with closing(sqlite3.connect(self.path)) as db:
            for number, utc, scenario, fields in db.execute(
                    "SELECT id, created_utc, scenario, fields FROM requests ORDER BY id"):
                yield {"id": number, "created_utc": utc, "scenario": scenario, "fields": json.loads(fields)}


class Journal:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, role TEXT NOT NULL,
                text TEXT NOT NULL, intent TEXT, score REAL, status TEXT,
                created_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            db.execute("CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id, id)")

    def log(self, session_id, entries):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany(
                "INSERT INTO messages(session_id, role, text, intent, score, status) VALUES (?, ?, ?, ?, ?, ?)",
                [(session_id, e["role"], e["text"], e.get("intent"), e.get("score"), e.get("status"))
                 for e in entries])

    def recent(self, limit=200):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT id, session_id, role, text, intent, score, status, created_utc "
                              "FROM messages ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]
