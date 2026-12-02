"""Platform core: normalise -> features -> model -> rules -> decision -> case/explain -> persist/broadcast."""
import json, math, random, threading, time
from collections import deque, OrderedDict, Counter
import numpy as np, pandas as pd

from . import textmodels
from .bridge import KafkaBridge
from .config import ART, DB_PATH, MODEL_VERSION, STEP_UP_FRAUD_STOP, STEP_UP_GENUINE_PASS, COST
from .engine import FEATURES, Reference, FeatureEngine, prepare, to_ts, ts_to_dt, load_snapshot
from .explain import reasons as make_reasons, infer_pattern, narrative_template, inr, llm_narrative, llm_available
from .graph import GraphTracker
from .hub import Hub
from .integrations import Integrations
from .metrics import threshold_stats
from .model import ScoringModel
from .rules import decide
from .store import Store


class Platform:
    def __init__(self, db_path=DB_PATH, art=ART):
        t0 = time.time()
        self.art = art
        self.ref = Reference(art); self.engine = FeatureEngine(self.ref)
        self.snapshot = load_snapshot(art / "engine_snapshot.pkl.gz"); self.engine.import_state(self.snapshot)
        self.base_clock = self.engine.clock; self.replay_t = self.engine.clock; self.boot = time.time()
        self.model = ScoringModel(art)
        self.remark = textmodels.load(art / "remark_model.pkl"); self.scanner = textmodels.load(art / "scam_scanner.pkl")
        self.metrics = json.loads((art / "metrics.json").read_text())
        sc = np.load(art / "scores.npz", allow_pickle=True); self.scores = {k: sc[k] for k in sc.files}
        self.store = Store(db_path); self.hub = Hub(); self.graph = GraphTracker(); self.kafka = KafkaBridge(); self.integ = Integrations(); self.alert_q = deque(maxlen=200)
        cfg = self.store.get_config("thresholds", None) or self.metrics["thresholds"]
        self.t1, self.t2 = float(cfg["step_up"]), float(cfg["block"])
        self.cost = self.store.get_config("cost", None) or dict(COST)
        self.lock = threading.RLock()
        self.recent = deque(maxlen=4000); self.vals_cache = OrderedDict(); self.lat = deque(maxlen=3000); self.feat_buf = deque(maxlen=3000)
        self.wall = deque(maxlen=4000); self.series = OrderedDict(); self.pending = {}; self.counter = 0
        self.reset_stats()
        self.open_cases = (self.store.q_one("SELECT COUNT(*) n FROM cases WHERE status='OPEN'") or {"n": 0})["n"]
        self.known = self._known_payees()
        self._restore_state()
        self.rng = random.Random(11)
        print(f"[platform] ready in {time.time() - t0:.1f}s | thresholds step-up>={self.t1:.3f} block>={self.t2:.3f} | clock={ts_to_dt(self.engine.clock)}")

    # ------------------------------------------------------------------ setup helpers
    def _known_payees(self):
        out = {}
        try:
            d = pd.read_parquet(self.art / "demo_events.parquet", columns=["sender_user_id", "payee_id", "direction", "payee_is_new_for_sender"])
            d = d[(d.direction == "debit") & (d.payee_is_new_for_sender == 0)]
            for u, g in d.groupby("sender_user_id", observed=True).payee_id:
                out[str(u)] = [str(x) for x in g.value_counts().head(6).index]
        except Exception as e:
            print("known payees unavailable:", e)
        return out

    def _restore_state(self):
        """Fresh demo run: drop stale replay rows, but keep analyst decisions and re-apply confirmed-fraud payee reports."""
        self.store.exec_now("DELETE FROM cases WHERE source='replay' AND status='OPEN'")
        self.store.exec_now("DELETE FROM decisions WHERE source='replay'")
        n = 0
        for r in self.store.q_all("SELECT c.payee FROM feedback f JOIN cases c ON c.txn_id=f.txn_id WHERE f.label=1"):
            pi = self.ref.pidx.get(r["payee"])
            if pi is not None: self.engine.report_payee(pi); n += 1
        if n: print(f"[platform] re-applied {n} analyst fraud reports to payee reputation")

    def reset_stats(self):
        self.st = Counter(); self.money = Counter(); self.series.clear(); self.lat.clear(); self.wall.clear(); self.recent.clear(); self.feat_buf.clear()
        self.by_scen = {}; self.started = time.time(); self.geo = {}; self.heat = [[0, 0] for _ in range(168)]

    def reset_engine(self, live=False):
        with self.lock:
            self.engine = FeatureEngine(self.ref); self.engine.import_state(self.snapshot); self.pending.clear(); self.replay_t = self.engine.clock
            if live: self.engine.pending = []   # do not apply the held-out period's scheduled fraud reports to a live clock

    def sim_clock(self):
        return self.replay_t + 1.0

    def balance_of(self, u):
        b = self.engine.bal.get(u)
        return float(b) if b is not None and b > 0 else float(self.ref.u_income[u]) * 1.2

    # ------------------------------------------------------------------ normalisation
    def normalize(self, ev):
        ref = self.ref
        if ev.get("sender_user_id") not in ref.uidx: raise KeyError(f"unknown sender_user_id {ev.get('sender_user_id')}")
        u = ref.uidx[ev["sender_user_id"]]
        pid = ev.get("payee_id")
        if pid not in ref.pidx:
            if not pid: raise KeyError("payee_id required")
            ref.register_payee(pid, ev.get("payee_type", "person_external"), ev.get("payee_age_days", 45.0), ev.get("payee_verified", 0), ev.get("payee_name", ""))
        self.counter += 1
        ev.setdefault("txn_id", f"LIVE{self.counter:08d}")
        if not ev.get("timestamp"): ev["timestamp"] = ts_to_dt(self.sim_clock())
        ev.setdefault("device_id", ref.u_device[u]); ev.setdefault("channel", "UPI"); ev.setdefault("txn_type", "TRANSFER")
        if ev.get("balance_before") is None: ev["balance_before"] = self.balance_of(u)
        if ev.get("_remark_risk") is None: ev["_remark_risk"] = self.remark.risk(ev.get("remark") or "")
        return prepare(ref, ev)

    # ------------------------------------------------------------------ core scoring
    def score(self, ev, source="api", truth=None, scenario=None, explain=False, hold_stepup=False):
        with self.lock:
            tt0 = time.perf_counter()
            ev = self.normalize(ev); eng = self.engine
            eng.apply_reports(ev["_t"])
            vals = eng.compute(ev); prob = self.model.predict(vals)
            fd = dict(zip(FEATURES, vals)); fdr = dict(fd); fdr.update(ev.get("_ctx") or {}); decision, hits = decide(prob, fdr, self.t1, self.t2)
            lat = (time.perf_counter() - tt0) * 1000
            eng.observe(ev)
            u, p = ev["_u"], ev["_p"]; ref = self.ref
            rec = dict(txn_id=ev["txn_id"], sim_ts=str(ev["_dt"]), ts=time.time(), sender=ref.user_ids[u], payee=ref.payee_ids[p], payee_node=("U" + ref.payee_ids[p][2:]) if ref.payee_ids[p].startswith("PV") else ref.payee_ids[p], payee_name=ref.p_name[p] or ref.payee_ids[p],
                       payee_kind=("merchant", "account", "external")[ref.p_type[p]] if ref.p_type[p] == 0 else "person", amount=float(ev["amount"]), score=round(prob * 100, 1),
                       prob=prob, decision=decision, source=source, truth=truth, scenario=scenario, latency_ms=round(lat, 2), device=ev["device_id"],
                       city=ev.get("txn_city"), channel=ev.get("channel"), rules=[h["id"] for h in hits], remark=ev.get("remark") or "")
            # ---- outcome (what actually happens to the money)
            status = ev.get("status", "SUCCESS"); passed = None; executed = False
            if decision == "ALLOW": executed = status == "SUCCESS"
            elif decision == "STEP_UP":
                if source == "api" and hold_stepup:
                    executed = False; passed = None
                else:
                    ok_p = STEP_UP_GENUINE_PASS if not truth else (1 - STEP_UP_FRAUD_STOP)
                    passed = self.rng.random() < ok_p; executed = passed and status == "SUCCESS"
            if source == "api" and decision == "ALLOW" and ev["amount"] > ev["balance_before"]: executed = False; status = "FAILED_INSUFFICIENT_FUNDS"
            rec["status"] = status; rec["challenge_passed"] = passed
            if executed: eng.commit(ev, ev.get("balance_after"))
            rec["executed"] = bool(executed)
            # ---- explanation / case
            top = None; res_reasons = None; case_id = None
            vkey = ev["txn_id"]
            self.vals_cache[vkey] = (vals, dict(sender=rec["sender"], payee=rec["payee"], amount=rec["amount"], sim_ts=rec["sim_ts"], truth=truth, scenario=scenario, source=source,
                                                  remark=rec["remark"], city=rec["city"], decision=decision, score=rec["score"], status=status))
            if len(self.vals_cache) > 6000: self.vals_cache.popitem(last=False)
            if decision != "ALLOW" or explain:
                contribs, _ = self.model.contrib(vals)
                pos, neg = make_reasons(contribs, FEATURES, fd)
                res_reasons = dict(risk=pos, protective=neg); top = pos[0]["text"] if pos else None
                rec["top_reason"] = top
                if decision != "ALLOW":
                    pattern, advice = infer_pattern(fd)
                    ctx = f"{inr(rec['amount'])} to {rec['payee_name']} ({ref.u_segname[u]} customer)."
                    narr = narrative_template(rec["score"], decision, pattern, advice, pos, ctx)
                    pr = "CRITICAL" if decision == "BLOCK" and rec["amount"] >= 10000 else "HIGH" if decision == "BLOCK" else "MEDIUM"
                    case = dict(txn_id=ev["txn_id"], priority=pr, score=rec["score"], decision=decision, amount=rec["amount"], sender=rec["sender"], payee=rec["payee"], pattern=pattern,
                                advice=advice, narrative=narr, narrative_source="template", features={k: (None if v != v else round(float(v), 4)) for k, v in fd.items()},
                                reasons=res_reasons, rules=hits, truth=truth, scenario=scenario, source=source, created=time.time(), sim_ts=rec["sim_ts"],
                                challenge=("passed" if passed else "failed") if passed is not None else ("pending" if decision == "STEP_UP" else None))
                    self.store.add_case(case); case_id = ev["txn_id"]; rec["pattern"] = pattern; self.open_cases += 1
                    if decision == "BLOCK": self.alert_q.append(dict(txn_id=ev["txn_id"], amount=rec["amount"], score=rec["score"], sender=rec["sender"], payee=rec["payee_name"], pattern=pattern, source=source, why=top))
                    self.kafka.publish("fraud.alerts", rec["sender"], dict(rec, reasons=res_reasons, pattern=pattern))
            rec["case_id"] = case_id
            self.store.add_decision(dict(rec, reasons=res_reasons["risk"][:3] if res_reasons else [], rules=hits))
            self.kafka.publish("fraud.decisions", rec["sender"], rec)
            # ---- stats / live feed
            self._account(rec, truth, executed, passed, vals)
            self.graph.add(rec)
            self.hub.publish("txn", self._feed_item(rec))
            out = dict(rec, risk_score=rec["score"], probability=round(prob, 5), thresholds=dict(step_up=self.t1, block=self.t2), reasons=res_reasons, rules_fired=hits,
                       model_version=MODEL_VERSION, features=fd if explain else None)
            if decision == "STEP_UP" and source == "api" and hold_stepup: self.pending[ev["txn_id"]] = (ev, vals, truth)
            return out

    def _feed_item(self, r):
        return dict(id=r["txn_id"], c=r.get("city"), ch=r.get("channel"), t=r["sim_ts"][11:19], d=r["decision"], s=r["score"], a=round(r["amount"]), u=r["sender"], p=r["payee_name"][:28], sc=r.get("scenario"),
                    tr=r.get("truth"), src=r["source"], why=r.get("top_reason"), lat=r["latency_ms"], case=r.get("case_id"), ex=r.get("executed"))

    def _account(self, r, truth, executed, passed, vals):
        st, m = self.st, self.money; now = time.time(); d = r["decision"]; a = r["amount"]
        st["total"] += 1; st[d] += 1; self.lat.append(r["latency_ms"]); self.wall.append(now); self.feat_buf.append(vals)
        c = r.get("city") or "?"; g = self.geo.setdefault(c, [0, 0]); g[0] += 1; g[1] += d != "ALLOW"
        hh = self.heat[ts_to_dt(self.replay_t).weekday() * 24 + ts_to_dt(self.replay_t).hour]; hh[0] += 1; hh[1] += d != "ALLOW"
        sec = int(now); b = self.series.setdefault(sec, [0, 0, 0, 0])
        b[{"ALLOW": 0, "STEP_UP": 1, "BLOCK": 2}[d]] += 1
        if truth: b[3] += 1
        while len(self.series) > 150: self.series.popitem(last=False)
        self.recent.append(r)
        if truth is not None:
            if truth:
                st["fraud"] += 1; m["fraud_amount"] += a
                if d == "ALLOW": st["fn"] += 1; m["missed"] += a
                else: st["tp"] += 1
                if d == "BLOCK" or (d == "STEP_UP" and passed is False): m["prevented"] += a
                elif executed: m["missed"] += a
                sc = r.get("scenario") or "unknown"; s = self.by_scen.setdefault(sc, dict(n=0, flagged=0, blocked=0)); s["n"] += 1; s["flagged"] += d != "ALLOW"; s["blocked"] += d == "BLOCK"
            else:
                st["genuine"] += 1
                if d == "BLOCK": st["fp_block"] += 1; m["blocked_genuine_amount"] += a
                elif d == "STEP_UP": st["fp_step"] += 1
                if d != "ALLOW": st["fp"] += 1
                else: st["tn"] += 1

    def refresh_open(self):
        self.open_cases = (self.store.q_one("SELECT COUNT(*) n FROM cases WHERE status='OPEN'") or {"n": 0})["n"]

    # ------------------------------------------------------------------ KPIs
    def kpis(self):
        st, m = self.st, self.money
        with self.lock:
            lat = sorted(self.lat); now = time.time()
            w = [x for x in self.wall if now - x <= 5]; tps = len(w) / 5.0 if w else 0.0
            def pct(q): return round(lat[min(int(q * len(lat)), len(lat) - 1)], 2) if lat else 0.0
            fr, ge = st["fraud"], st["genuine"]
            return dict(total=st["total"], allow=st["ALLOW"], step_up=st["STEP_UP"], block=st["BLOCK"], tps=round(tps, 1), p50=pct(.5), p95=pct(.95), p99=pct(.99),
                        fraud_seen=fr, fraud_caught=st["tp"], fraud_missed=st["fn"], recall=round(st["tp"] / fr, 4) if fr else None,
                        alert_precision=round(st["tp"] / max(st["tp"] + st["fp"], 1), 4) if (st["tp"] + st["fp"]) else None,
                        false_positive_rate=round(st["fp"] / ge, 5) if ge else None, genuine_blocked=st["fp_block"], genuine_stepped=st["fp_step"],
                        fraud_amount=round(m["fraud_amount"]), prevented=round(m["prevented"]), missed=round(m["missed"]),
                        prevented_pct=round(m["prevented"] / m["fraud_amount"], 4) if m["fraud_amount"] else None, uptime=round(now - self.started),
                        clock=str(ts_to_dt(self.replay_t)), by_scenario={k: dict(v) for k, v in self.by_scen.items()}, open_cases=self.open_cases, geo={k: list(v) for k, v in self.geo.items()})

    def series_out(self, n=90):
        now = int(time.time()); out = []
        for s in range(now - n + 1, now + 1):
            b = self.series.get(s, [0, 0, 0, 0]); out.append(dict(t=s, allow=b[0], step=b[1], block=b[2], fraud=b[3]))
        return out

    # ------------------------------------------------------------------ step-up completion (customer response)
    def complete_stepup(self, txn_id, verified, reason=""):
        with self.lock:
            item = self.pending.pop(txn_id, None)
            if not item: raise KeyError("no pending challenge for this transaction")
            ev, vals, truth = item
            if verified:
                if ev["amount"] <= ev["balance_before"]: self.engine.commit(ev, None); status = "EXECUTED"
                else: status = "FAILED_INSUFFICIENT_FUNDS"
            else: status = "CANCELLED"
            self.store.audit("customer", "stepup_" + ("passed" if verified else "failed"), f"{txn_id} {reason}")
            self.store.w("UPDATE decisions SET status=? WHERE txn_id=?", (status, txn_id))
            self.store.w("UPDATE cases SET challenge=? WHERE txn_id=?", ("passed" if verified else "failed", txn_id))
            self.hub.publish("stepup", dict(id=txn_id, status=status))
            return dict(txn_id=txn_id, status=status)

    # ------------------------------------------------------------------ explanation on demand
    def explain_txn(self, txn_id):
        item = self.vals_cache.get(txn_id)
        if item:
            vals, meta = item; fd = dict(zip(FEATURES, vals)); contribs, bias = self.model.contrib(vals)
            pos, neg = make_reasons(contribs, FEATURES, fd); pattern, advice = infer_pattern(fd)
            return dict(txn_id=txn_id, meta=meta, features={k: (None if v != v else round(float(v), 4)) for k, v in fd.items()}, reasons=dict(risk=pos, protective=neg),
                        pattern=pattern, advice=advice, contributions=sorted([(FEATURES[i], round(float(contribs[i]), 3)) for i in range(len(FEATURES))], key=lambda x: -abs(x[1]))[:14])
        c = self.store.q_one("SELECT * FROM cases WHERE txn_id=?", (txn_id,))
        if c:
            return dict(txn_id=txn_id, meta=dict(sender=c["sender"], payee=c["payee"], amount=c["amount"], sim_ts=c["sim_ts"], truth=c["truth"], scenario=c["scenario"], decision=c["decision"], score=c["score"]),
                        features=json.loads(c["features"]), reasons=json.loads(c["reasons"]), pattern=c["pattern"], advice=c["advice"], contributions=[])
        raise KeyError("transaction not found")

    # ------------------------------------------------------------------ analyst feedback
    def case_action(self, txn_id, action, notes="", analyst="analyst"):
        c = self.store.q_one("SELECT * FROM cases WHERE txn_id=?", (txn_id,))
        if not c: raise KeyError("case not found")
        status = {"confirm_fraud": "CLOSED_FRAUD", "false_positive": "CLOSED_LEGIT", "escalate": "ESCALATED"}.get(action)
        if not status: raise ValueError("unknown action")
        with self.lock:
            self.store.exec_now("UPDATE cases SET status=?, analyst_label=?, notes=?, assigned=?, closed=? WHERE txn_id=?", (status, action, notes, analyst, time.time(), txn_id))
            if action in ("confirm_fraud", "false_positive"):
                lab = 1 if action == "confirm_fraud" else 0
                self.store.exec_now("INSERT INTO feedback(txn_id,label,source,analyst,ts) VALUES(?,?,?,?,?)", (txn_id, lab, "analyst", analyst, time.time()))
                if lab == 1:
                    pi = self.ref.pidx.get(c["payee"])
                    if pi is not None: self.engine.report_payee(pi)  # payee reputation updates instantly
                self.kafka.publish("analyst.feedback", c["sender"], dict(txn_id=txn_id, label=lab, analyst=analyst))
            self.store.audit(analyst, action, f"{txn_id} {notes}"); self.refresh_open()
            self.hub.publish("case", dict(id=txn_id, status=status))
        return dict(txn_id=txn_id, status=status)

    def llm_for_case(self, txn_id):
        c = self.store.q_one("SELECT * FROM cases WHERE txn_id=?", (txn_id,))
        if not c: raise KeyError("case not found")
        facts = dict(decision=c["decision"], risk_score=c["score"], amount_inr=c["amount"], pattern=c["pattern"], reasons=[r["text"] for r in json.loads(c["reasons"])["risk"][:5]],
                     rules=[r["name"] for r in json.loads(c["rules"])], advice=c["advice"])
        text = llm_narrative(facts)
        if text:
            self.store.exec_now("UPDATE cases SET narrative=?, narrative_source=? WHERE txn_id=?", (text, "llama3 (Ollama)", txn_id)); return dict(narrative=text, source="llama3 (Ollama)")
        return dict(narrative=c["narrative"], source="template", note="Ollama not reachable; showing the deterministic template. Start Ollama with a llama3 model to enable LLM narratives.")

    # ------------------------------------------------------------------ model lab helpers
    def threshold_explorer(self, t1, t2, split="test", cost=None):
        s = self.scores; mk = s["split"] == (2 if split == "test" else 1)
        c = dict(self.cost); c.update(cost or {})
        return threshold_stats(s["score"][mk].astype(float), s["y"][mk].astype(int), s["amt"][mk].astype(float), t1, t2, c)

    def drift(self):
        out = []; buf = list(self.feat_buf)
        if len(buf) < 200: return dict(ready=False, n=len(buf), features=[])
        A = np.array(buf, dtype=float)
        for name, base in self.metrics["drift"].items():
            if name == "hour": continue  # time-of-day is seasonal over a short replay window
            edges = np.array(base["edges"]); p0 = np.array(base["p"])
            if name == "__score__": v = np.array([r["prob"] for r in list(self.recent)[-len(buf):]])
            else: v = A[:, FEATURES.index(name)]; v = v[~np.isnan(v)]
            if len(v) < 50: continue
            cnt = np.histogram(np.clip(v, edges[0], edges[-1]), bins=edges)[0]; p1 = cnt / max(cnt.sum(), 1)
            e = 1e-4; psi = float(np.sum((p1 - p0) * np.log((p1 + e) / (p0 + e))))
            out.append(dict(feature="model score" if name == "__score__" else name, psi=round(psi, 4), status="stable" if psi < 0.1 else "watch" if psi < 0.25 else "drift"))
        out.sort(key=lambda x: -x["psi"]); return dict(ready=True, n=len(buf), features=out)
