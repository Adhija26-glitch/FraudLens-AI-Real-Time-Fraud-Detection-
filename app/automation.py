"""Automation engine: policy rules that run continuously without an analyst (every 3 s)."""
import json, os, threading, time
from collections import deque

from .engine import ts_to_dt

DEFAULTS = {
    "auto_clear_stepup": dict(enabled=True, max_score=30, title="Auto-clear passed step-ups", icon="🧹",
                              desc="Closes STEP_UP cases when the customer passed the challenge and the risk score is below the limit, so analysts only see what needs a human.", params=dict(max_score="Risk score below")),
    "sla_escalation": dict(enabled=True, critical_min=10, high_min=30, title="SLA escalation", icon="⏱️",
                           desc="Escalates open CRITICAL and HIGH cases that wait longer than their service-level limit and alerts the team.", params=dict(critical_min="CRITICAL after (min)", high_min="HIGH after (min)")),
    "alert_blocks": dict(enabled=True, min_amount=20000, max_per_min=6, title="Alert on large blocks", icon="🚨",
                         desc="Sends Telegram / webhook alerts (and the in-app bell) when a payment above the amount limit is blocked. De-duplicated and rate-limited.", params=dict(min_amount="Amount at least (₹)", max_per_min="Max alerts / minute")),
    "auto_report_mule_hubs": dict(enabled=True, title="Auto-report mule hubs", icon="🕸️",
                                  desc="When the network graph finds a collector account that forwards money, its reputation is raised automatically so later payments to it are challenged.", params={}),
    "drift_guard": dict(enabled=True, psi=0.25, title="Drift guard", icon="📉",
                        desc="Watches the score distribution against training (PSI) and warns the team when it drifts for three checks in a row.", params=dict(psi="PSI limit")),
    "daily_digest": dict(enabled=False, every_min=60, title="Periodic digest", icon="📰",
                         desc="Sends a summary of volume, fraud caught and open cases to your alert channel.", params=dict(every_min="Every (min)")),
}


class Automation:
    def __init__(self, plat):
        self.P = plat; self.cfg = json.loads(json.dumps(DEFAULTS))
        saved = plat.store.get_config("automation", None) or {}
        for k, v in saved.items():
            if k in self.cfg: self.cfg[k].update({a: b for a, b in v.items() if a in self.cfg[k] and a not in ("title", "icon", "desc", "params")})
        self.log = deque(maxlen=250); self.counts = {k: 0 for k in self.cfg}; self.reported = set(); self.sent_times = deque(maxlen=50)
        self.drift_hits = 0; self.last = {k: 0.0 for k in self.cfg}; self.stop = False; self.ticks = 0
        threading.Thread(target=self._loop, daemon=True).start()

    # ------------------------------------------------------------- config
    def public(self):
        return dict(rules=self.cfg, counts=self.counts, log=list(self.log)[::-1][:80], channels=self.P.integ.channels(), ticks=self.ticks)

    def update(self, rule, body):
        if rule not in self.cfg: raise KeyError(rule)
        c = self.cfg[rule]
        for k, v in body.items():
            if k in c and k not in ("title", "icon", "desc", "params"): c[k] = bool(v) if k == "enabled" else float(v)
        self.P.store.set_config("automation", {k: {a: b for a, b in v.items() if a not in ("title", "icon", "desc", "params")} for k, v in self.cfg.items()})
        self._note(rule, f"{'Enabled' if c['enabled'] else 'Disabled'} / updated by an operator", "info"); return c

    def _note(self, rule, text, level="action", **extra):
        e = dict(t=time.time(), rule=rule, text=text, level=level, **extra); self.log.append(e)
        self.P.store.audit("automation", rule, text); self.P.hub.publish("auto", e); return e

    # ------------------------------------------------------------- loop
    def _loop(self):
        while not self.stop:
            time.sleep(3)
            try: self.tick()
            except Exception as e: self.log.append(dict(t=time.time(), rule="engine", text="tick error: " + repr(e)[:120], level="error"))

    def tick(self):
        P, c, now = self.P, self.cfg, time.time(); self.ticks += 1; changed = False
        # 1. auto-clear passed step-ups
        r = c["auto_clear_stepup"]
        if r["enabled"]:
            n = P.store.exec_now("UPDATE cases SET status='CLOSED_AUTO', analyst_label='auto_cleared', assigned='automation', closed=?, notes='Customer passed the step-up challenge; risk below limit' "
                                 "WHERE status='OPEN' AND decision='STEP_UP' AND challenge='passed' AND score < ? AND created < ?", (now, r["max_score"], now - 4))
            if n: self.counts["auto_clear_stepup"] += n; changed = True; self._note("auto_clear_stepup", f"Auto-cleared {n} step-up case(s) the customer verified (risk < {r['max_score']:.0f})")
        # 2. SLA escalation
        r = c["sla_escalation"]
        if r["enabled"]:
            tot = 0
            for pri, mins in (("CRITICAL", r["critical_min"]), ("HIGH", r["high_min"])):
                n = P.store.exec_now("UPDATE cases SET status='ESCALATED', assigned='automation', notes=COALESCE(notes,'') || 'Auto-escalated: SLA exceeded' WHERE status='OPEN' AND priority=? AND created < ?", (pri, now - mins * 60)); tot += n
            if tot:
                self.counts["sla_escalation"] += tot; changed = True; self._note("sla_escalation", f"Escalated {tot} case(s) that exceeded their SLA")
                P.integ.notify(f"⏱️ FraudLens: {tot} case(s) auto-escalated after exceeding SLA. Open cases: {P.open_cases}", key="sla", severity="warn")
        # 3. alert on large blocks
        r = c["alert_blocks"]; sent = 0
        while P.alert_q:
            a = P.alert_q.popleft()
            if not r["enabled"] or a["amount"] < r["min_amount"] or a["source"] == "replay" and False: continue
            while self.sent_times and now - self.sent_times[0] > 60: self.sent_times.popleft()
            if len(self.sent_times) >= r["max_per_min"]: continue
            self.sent_times.append(now); sent += 1
            txt = f"🚨 BLOCKED ₹{a['amount']:,.0f} · risk {a['score']} · {a['pattern']}\n{a['sender']} → {a['payee']}\n{a['why'] or ''}"
            delivered = P.integ.notify(txt, key="blk:" + a["txn_id"], severity="critical")
            P.hub.publish("alert", dict(id=a["txn_id"], amount=a["amount"], score=a["score"], pattern=a["pattern"], sender=a["sender"], payee=a["payee"], delivered=delivered))
        if sent: self.counts["alert_blocks"] += sent; self._note("alert_blocks", f"Raised {sent} large-block alert(s)" + ("" if P.integ.channels()["telegram"] or P.integ.channels()["webhook"] else " (in-app only: no Telegram/webhook configured)"))
        # 4. auto-report mule hubs
        r = c["auto_report_mule_hubs"]
        if r["enabled"] and now - self.last["auto_report_mule_hubs"] > 15:
            self.last["auto_report_mule_hubs"] = now
            for ring in P.graph.snapshot()["rings"]:
                if not ring["forwarding"]: continue
                for hub in ring["hubs"]:
                    pid = "PV" + hub[1:] if hub.startswith("U") else hub
                    if pid in self.reported or pid not in P.ref.pidx: continue
                    self.reported.add(pid)
                    with P.lock: P.engine.report_payee(P.ref.pidx[pid]); P.engine.report_payee(P.ref.pidx[pid])
                    self.counts["auto_report_mule_hubs"] += 1; self._note("auto_report_mule_hubs", f"Reported collector account {pid}: receives from many senders and forwards the money", account=pid)
                    P.integ.notify(f"🕸️ FraudLens: mule hub {pid} auto-reported (ring of {ring['size']} nodes, ₹{ring['amount']:,})", key="hub:" + pid, severity="critical")
        # 5. drift guard
        r = c["drift_guard"]
        if r["enabled"] and now - self.last["drift_guard"] > 20:
            self.last["drift_guard"] = now; d = P.drift()
            if d.get("ready"):
                sc = next((f for f in d["features"] if f["feature"] == "model score"), None)
                self.drift_hits = self.drift_hits + 1 if sc and sc["psi"] >= r["psi"] else 0
                if self.drift_hits == 3:
                    self.counts["drift_guard"] += 1; self._note("drift_guard", f"Score distribution drifted (PSI {sc['psi']:.2f} ≥ {r['psi']}). Consider retraining.", level="warn")
                    P.integ.notify(f"📉 FraudLens drift warning: score PSI {sc['psi']:.2f}", key="drift", severity="warn")
        # 7. retention (keeps the database bounded on a 24x7 host)
        if now - self.last.get("_prune", 0) > 120:
            self.last["_prune"] = now
            n = P.store.prune(int(os.getenv("FRAUDLENS_KEEP_DECISIONS", "200000")), int(os.getenv("FRAUDLENS_KEEP_CASES", "20000")))
            if n: P.refresh_open(); self._note("retention", f"Pruned {n:,} old rows (keeps the newest {os.getenv('FRAUDLENS_KEEP_DECISIONS', '200000')} decisions and {os.getenv('FRAUDLENS_KEEP_CASES', '20000')} cases)", level="info")
        # 6. digest
        r = c["daily_digest"]
        if r["enabled"] and now - self.last["daily_digest"] > r["every_min"] * 60:
            first = self.last["daily_digest"] == 0.0; self.last["daily_digest"] = now
            if not first:
                k = P.kpis(); P.integ.notify(f"📰 FraudLens digest: {k['total']:,} payments, {k['block']:,} blocked, {k['step_up']:,} challenged, fraud caught {k['fraud_caught']}/{k['fraud_seen']}, open cases {P.open_cases}", key="digest", force=True)
                self.counts["daily_digest"] += 1; self._note("daily_digest", "Digest sent")
        if changed: P.refresh_open()

    # ------------------------------------------------------------- calibration advisor (suggests, never applies by itself)
    def calibration(self):
        import numpy as np
        from .metrics import threshold_stats, select_thresholds
        P = self.P
        rows = [r for r in list(P.recent) if r.get("truth") is not None]
        if len(rows) < 400 or sum(1 for r in rows if r["truth"]) < 8:
            return dict(ready=False, n=len(rows), note="Needs at least 400 labelled live decisions including 8 fraud cases.")
        p = np.array([r["prob"] for r in rows]); y = np.array([1 if r["truth"] else 0 for r in rows]); a = np.array([r["amount"] for r in rows])
        cur = threshold_stats(p, y, a, P.t1, P.t2, P.cost); best = select_thresholds(p, y, a, P.cost)
        gain = cur["net_cost"] - best["net_cost"]
        fb = P.store.q_one("SELECT SUM(label) f, COUNT(*) n FROM feedback")
        return dict(ready=True, n=len(rows), frauds=int(y.sum()), current=dict(step_up=P.t1, block=P.t2, recall=cur["recall_flagged"], fpr=cur["false_positive_rate"], cost_per_1000=cur["cost_per_1000"]),
                    suggested=dict(step_up=best["t1"], block=best["t2"], recall=best["recall_flagged"], fpr=best["false_positive_rate"], cost_per_1000=best["cost_per_1000"]), saving_per_1000=gain / max(len(rows), 1) * 1000,
                    worthwhile=bool(gain / max(cur["net_cost"], 1) > 0.05), analyst_labels=dict(confirmed_fraud=int(fb["f"] or 0), total=int(fb["n"] or 0)))
