"""SQLite snapshots and short conversational history, local to this project."""
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path


class Store:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        with self.conn:
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS snapshots (
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, snapshot_id TEXT NOT NULL,
                    messages TEXT NOT NULL, updated_at TEXT NOT NULL
                );
            """)

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def save_snapshot(self, analysis):
        result = dict(analysis)
        result["snapshot_id"] = uuid.uuid4().hex
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT INTO snapshots VALUES (?, ?, ?)",
                (result["snapshot_id"], json.dumps(result, ensure_ascii=False, allow_nan=False), self.now()),
            )
        return result

    def snapshot(self, snapshot_id):
        with self.lock:
            row = self.conn.execute("SELECT payload FROM snapshots WHERE id = ?", (snapshot_id,)).fetchone()
        if not row:
            raise ValueError("分析快照不存在，请重新查询股票。")
        return json.loads(row[0])

    def session(self, session_id):
        if not session_id:
            return None
        with self.lock:
            row = self.conn.execute(
                "SELECT snapshot_id, messages FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        if not row:
            raise ValueError("会话不存在，请开始新会话。")
        return {"snapshot_id": row[0], "messages": json.loads(row[1])}

    def save_session(self, session_id, snapshot_id, messages):
        session_id = session_id or uuid.uuid4().hex
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET snapshot_id=excluded.snapshot_id, "
                "messages=excluded.messages, updated_at=excluded.updated_at",
                (session_id, snapshot_id, json.dumps(messages[-16:], ensure_ascii=False), self.now()),
            )
        return session_id

    def close(self):
        with self.lock:
            self.conn.close()
