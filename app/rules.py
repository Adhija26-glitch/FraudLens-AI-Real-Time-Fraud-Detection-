"""Deterministic policy rules layered on top of the ML score (analyst-readable, audit friendly).
Predicates use only & and comparisons so the same function works on scalars and numpy columns."""
import numpy as np

RULES = [
    dict(id="R1", name="Person/account payee already reported for fraud 3+ times", min_action="STEP_UP", fn=lambda f: (f["payee_times_reported_before"] >= 3) & (f["payee_type_c"] >= 1)),
    dict(id="R2", name="3+ wrong PIN attempts on a brand-new device", min_action="STEP_UP", fn=lambda f: (f["failed_pin"] >= 3) & (f["is_new_device"] >= 1)),
    dict(id="R3", name="Screen-sharing app active during a first-time, above-normal payment", min_action="STEP_UP",
         fn=lambda f: (f["remote"] >= 1) & (f["payee_is_new_for_sender"] >= 1) & (f["amount_to_avg_ratio"] >= 3)),
    dict(id="R4", name="Rapid-fire payments: 8+ attempts in 10 minutes", min_action="STEP_UP", fn=lambda f: f["sender_txn_count_10min"] >= 8),
    dict(id="R5", name="Payee IFSC is invalid or missing from the RBI bank directory", min_action="STEP_UP", fn=lambda f: f.get("ifsc_invalid", 0) >= 1),
    dict(id="R6", name="Payment note links to a suspicious or look-alike website", min_action="STEP_UP", fn=lambda f: f.get("phish_link", 0) >= 1),
    dict(id="R7", name="Payment note links to a known phishing site", min_action="BLOCK", fn=lambda f: f.get("phish_feed", 0) >= 1),
]
ORDER = {"ALLOW": 0, "STEP_UP": 1, "BLOCK": 2}


def evaluate_rules_batch(rule, cols):
    n = len(next(iter(cols.values())))
    with np.errstate(invalid="ignore"):
        return np.broadcast_to(np.asarray(rule["fn"](cols), dtype=bool), (n,)).copy()


def apply_rules(f):
    """f: dict feature->float. Returns list of dicts for rules that fired."""
    hits = []
    for r in RULES:
        try:
            if bool(r["fn"](f)):
                hits.append(dict(id=r["id"], name=r["name"], min_action=r["min_action"]))
        except Exception:
            pass
    return hits


def decide(prob, f, t1, t2):
    d = "BLOCK" if prob >= t2 else "STEP_UP" if prob >= t1 else "ALLOW"
    hits = apply_rules(f)
    for h in hits:
        if ORDER[h["min_action"]] > ORDER[d]: d = h["min_action"]
    return d, hits
