"""Only the trade loop writes to this connection."""
import json
import sqlite3

from .strategy import day


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS trades(
            id TEXT PRIMARY KEY, created INTEGER, state TEXT, data TEXT);
        CREATE UNIQUE INDEX IF NOT EXISTS single_active
            ON trades((1)) WHERE state IN ('pending','open','closing');
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
        """)

    def get(self, key, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (key, json.dumps(value)))

    def save(self, trade):
        with self.db:
            self.db.execute("""INSERT INTO trades VALUES (?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET state=excluded.state,data=excluded.data""",
                (trade["id"], trade["created"], trade["state"], json.dumps(trade, allow_nan=False)))

    def find(self, key):
        row = self.db.execute("SELECT data FROM trades WHERE id=?", (key,)).fetchone()
        if row:
            return json.loads(row[0])

    def active(self):
        row = self.db.execute("SELECT data FROM trades WHERE state IN ('pending','open','closing')").fetchone()
        if row:
            return json.loads(row[0])

    def recent(self):
        rows = self.db.execute("""SELECT data FROM trades WHERE state='closed'
                               ORDER BY created DESC LIMIT 100""")
        return [json.loads(r[0]) for r in rows]

    def limits(self, ts, equity, cfg):
        today = day(ts)
        baseline = self.get("baseline", {})
        if baseline.get("date") != today and equity > 0:
            baseline = dict(date=today, equity=equity, capital=min(float(cfg.capital), equity))
            self.set("baseline", baseline)
        cap = baseline.get("capital", 0)
        history = self.recent()
        realized = sum(t["pnl"] for t in history if day(t["closed"]) == today)
        used = max(0, -realized, baseline.get("equity", equity) - equity)
        count = sum(day(t["created"]) == today for t in history)
        trade = self.active()
        count += int(bool(trade and day(trade["created"]) == today))
        limit = float(cfg.loss) * cap
        return dict(count=count, max=cfg.trades, realized=realized, used=used,
                    limit=limit, left=max(0, limit-used), capital=cap,
                    risk=float(cfg.risk)*100, loss=float(cfg.loss)*100)
