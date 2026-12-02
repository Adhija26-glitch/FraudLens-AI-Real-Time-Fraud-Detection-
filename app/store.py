"""SQLite persistence: decisions, cases, analyst feedback, audit log, config. All writes go through one writer thread."""
import json, queue, sqlite3, threading, time

SCHEMA = """
PRAGMA journal_mode=WAL; PRAGMA synchronous=OFF;
CREATE TABLE IF NOT EXISTS decisions(txn_id TEXT PRIMARY KEY, ts REAL, sim_ts TEXT, sender TEXT, payee TEXT, amount REAL, score REAL, decision TEXT, source TEXT,
  truth INTEGER, scenario TEXT, latency_ms REAL, reasons TEXT, rules TEXT, status TEXT);
CREATE INDEX IF NOT EXISTS ix_dec_sender ON decisions(sender, ts);
CREATE INDEX IF NOT EXISTS ix_dec_decision ON decisions(decision, ts);
CREATE TABLE IF NOT EXISTS cases(txn_id TEXT PRIMARY KEY, status TEXT, priority TEXT, score REAL, decision TEXT, amount REAL, sender TEXT, payee TEXT, pattern TEXT,
  advice TEXT, narrative TEXT, narrative_source TEXT, features TEXT, reasons TEXT, rules TEXT, assigned TEXT, analyst_label TEXT, notes TEXT, truth INTEGER, scenario TEXT,
  source TEXT, created REAL, sim_ts TEXT, closed REAL);
CREATE INDEX IF NOT EXISTS ix_case_status ON cases(status, created);
CREATE INDEX IF NOT EXISTS ix_dec_ts ON decisions(ts);
CREATE INDEX IF NOT EXISTS ix_case_created ON cases(created);
CREATE TABLE IF NOT EXISTS feedback(id INTEGER PRIMARY KEY AUTOINCREMENT, txn_id TEXT, label INTEGER, source TEXT, analyst TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, actor TEXT, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY, value TEXT);
"""


class Store:
    def __init__(self, path):
        self.path = str(path)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = [r[1] for r in self.db.execute("PRAGMA table_info(cases)").fetchall()]
        if "challenge" not in cols: self.db.execute("ALTER TABLE cases ADD COLUMN challenge TEXT"); self.db.commit()
        self.lock = threading.RLock(); self.q = queue.Queue(); self.stop = False
        self.t = threading.Thread(target=self._writer, daemon=True); self.t.start()

    def reset(self):
        with self.lock:
            for t in ("decisions", "cases", "feedback", "audit"): self.db.execute(f"DELETE FROM {t}")
            self.db.commit()

    def _writer(self):
        while not self.stop:
            items = []
            try:
                items.append(self.q.get(timeout=0.3))
                while len(items) < 500: items.append(self.q.get_nowait())
            except queue.Empty: pass
            if not items: continue
            with self.lock:
                try:
                    for sql, params in items: self.db.execute(sql, params)
                    self.db.commit()
                except Exception as e:
                    print("store writer error:", e)

    def w(self, sql, params=()):
        self.q.put((sql, params))

    def flush(self):
        while not self.q.empty(): time.sleep(0.05)
        time.sleep(0.4)

    # --- decisions / cases
    def add_decision(self, d):
        self.w("INSERT OR REPLACE INTO decisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (d["txn_id"], d["ts"], d["sim_ts"], d["sender"], d["payee"], d["amount"], d["score"], d["decision"], d["source"], d.get("truth"), d.get("scenario"),
                d["latency_ms"], json.dumps(d.get("reasons", [])), json.dumps(d.get("rules", [])), d.get("status", "")))

    def add_case(self, c):
        self.w("INSERT OR IGNORE INTO cases(txn_id,status,priority,score,decision,amount,sender,payee,pattern,advice,narrative,narrative_source,features,reasons,rules,truth,scenario,source,created,sim_ts,challenge) "
               "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (c["txn_id"], "OPEN", c["priority"], c["score"], c["decision"], c["amount"], c["sender"], c["payee"], c["pattern"], c["advice"], c["narrative"], c["narrative_source"],
                json.dumps(c["features"]), json.dumps(c["reasons"]), json.dumps(c["rules"]), c.get("truth"), c.get("scenario"), c["source"], c["created"], c["sim_ts"], c.get("challenge")))

    def q_all(self, sql, params=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, params).fetchall()]

    def q_one(self, sql, params=()):
        with self.lock:
            r = self.db.execute(sql, params).fetchone(); return dict(r) if r else None

    def exec_now(self, sql, params=()):
        with self.lock:
            cur = self.db.execute(sql, params); self.db.commit(); return cur.rowcount

    def prune(self, keep_decisions=200000, keep_cases=20000, keep_audit=5000):
        """Retention: keep the newest N rows per table so a 24x7 deployment never fills the disk. Returns rows deleted."""
        n = 0
        with self.lock:
            for tbl, col, keep in (("decisions", "ts", keep_decisions), ("cases", "created", keep_cases), ("audit", "ts", keep_audit)):
                r = self.db.execute(f"SELECT {col} FROM {tbl} ORDER BY {col} DESC LIMIT 1 OFFSET ?", (int(keep),)).fetchone()
                if r: n += self.db.execute(f"DELETE FROM {tbl} WHERE {col} < ?", (r[0],)).rowcount
            self.db.commit()
        return n

    def audit(self, actor, action, detail=""):
        self.w("INSERT INTO audit(ts,actor,action,detail) VALUES(?,?,?,?)", (time.time(), actor, action, detail))

    def get_config(self, key, default=None):
        r = self.q_one("SELECT value FROM config WHERE key=?", (key,)); return json.loads(r["value"]) if r else default

    def set_config(self, key, value):
        self.exec_now("INSERT OR REPLACE INTO config VALUES(?,?)", (key, json.dumps(value)))
