"""Mini task-tracker API (mock project for the Unit 4 multi-agent exercises).

Stdlib only. Run with:  python main.py
Then try:               curl -X POST localhost:8000/login -d "username=alice&password=alice123"

NOTE: This code contains *deliberate* security and performance problems so the
security-reviewer and performance-reviewer subagents have something to find.
Don't use it for anything real.
"""

import hashlib
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

DB_PATH = "app.db"
SECRET_KEY = "super-secret-key-123"  # hardcoded secret
SESSIONS = {}  # token -> username, in-memory, never expires


# ---------------------------------------------------------------- database ---

def get_db():
    # Opens a new connection on every call (no pooling / reuse)
    return sqlite3.connect(DB_PATH)


def init_db():
    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT UNIQUE,
            password TEXT,          -- stored as unsalted md5
            is_admin INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY,
            owner_id INTEGER,       -- no index on this column
            title TEXT,
            done INTEGER DEFAULT 0
        );
        """
    )
    if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        for name, pw, admin in [("alice", "alice123", 1), ("bob", "hunter2", 0)]:
            db.execute(
                "INSERT INTO users (username, password, is_admin) VALUES (?, ?, ?)",
                (name, hashlib.md5(pw.encode()).hexdigest(), admin),
            )
        for i in range(50):
            db.execute(
                "INSERT INTO tasks (owner_id, title) VALUES (?, ?)",
                (1 + i % 2, f"Task #{i}"),
            )
    db.commit()
    db.close()


# -------------------------------------------------------------------- auth ---

def login(username, password):
    db = get_db()
    hashed = hashlib.md5(password.encode()).hexdigest()
    # SQL injection: user input formatted straight into the query
    query = f"SELECT id FROM users WHERE username = '{username}' AND password = '{hashed}'"
    row = db.execute(query).fetchone()
    db.close()
    if not row:
        return None
    # Predictable token derived from username + static secret
    token = hashlib.sha1((username + SECRET_KEY).encode()).hexdigest()
    SESSIONS[token] = username
    return token


def current_user(headers):
    token = headers.get("Authorization", "").replace("Bearer ", "")
    return SESSIONS.get(token)


# ------------------------------------------------------------------- tasks ---

def list_tasks_with_owners():
    """Return all tasks with their owner's name."""
    db = get_db()
    tasks = db.execute("SELECT id, owner_id, title, done FROM tasks").fetchall()
    result = []
    for task_id, owner_id, title, done in tasks:
        # N+1 query: one extra lookup per task
        owner = db.execute(
            "SELECT username FROM users WHERE id = ?", (owner_id,)
        ).fetchone()[0]
        result.append({"id": task_id, "title": title, "done": bool(done), "owner": owner})
    db.close()
    return result


def search_tasks(term):
    # Loads every row into Python, then filters (instead of WHERE ... LIKE)
    return [t for t in list_tasks_with_owners() if term.lower() in t["title"].lower()]


def delete_task(task_id):
    # No ownership / admin check before deleting
    db = get_db()
    db.execute(f"DELETE FROM tasks WHERE id = {task_id}")
    db.commit()
    db.close()


# -------------------------------------------------------------------- http ---

class Handler(BaseHTTPRequestHandler):
    def _send(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")  # wide-open CORS
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == "/login":
            length = int(self.headers.get("Content-Length", 0))
            form = parse_qs(self.rfile.read(length).decode())
            token = login(form.get("username", [""])[0], form.get("password", [""])[0])
            if token:
                return self._send(200, {"token": token})
            return self._send(401, {"error": "invalid credentials"})
        self._send(404, {"error": "not found"})

    def do_GET(self):
        url = urlparse(self.path)
        user = current_user(self.headers)
        if url.path == "/tasks":
            if not user:
                return self._send(401, {"error": "login required"})
            q = parse_qs(url.query).get("q", [None])[0]
            return self._send(200, search_tasks(q) if q else list_tasks_with_owners())
        if url.path == "/debug":
            # Leaks secrets and all active sessions, no auth
            return self._send(200, {"secret": SECRET_KEY, "sessions": SESSIONS})
        self._send(404, {"error": "not found"})

    def do_DELETE(self):
        if self.path.startswith("/tasks/"):
            if not current_user(self.headers):
                return self._send(401, {"error": "login required"})
            delete_task(self.path.rsplit("/", 1)[-1])
            return self._send(204, {})
        self._send(404, {"error": "not found"})


if __name__ == "__main__":
    init_db()
    print("Listening on http://localhost:8000")
    HTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
