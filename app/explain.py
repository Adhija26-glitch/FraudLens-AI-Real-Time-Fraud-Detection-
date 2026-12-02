"""Human-readable reasons (from SHAP-style tree contributions), pattern inference and the analyst narrative.
The LLM (optional, local LLaMA 3 through Ollama) only rephrases verified facts; it never decides anything."""
import json, time, urllib.request
from .config import OLLAMA_URL, OLLAMA_MODEL


def inr(x):
    return "₹{:,.0f}".format(x)


def _nan(v):
    return v != v


def _mins(v):
    if _nan(v): return "no earlier activity"
    return f"{v:.0f} min" if v < 120 else f"{v / 60:.1f} h" if v < 2880 else f"{v / 1440:.1f} days"


CH = ["UPI", "card", "net banking", "wallet"]; PT = ["a merchant", "an on-platform account", "an external person"]
DESC = {
    "amount": lambda v, f: f"Payment amount {inr(v)}",
    "amount_zscore": lambda v, f: (f"Amount is {f['amount_to_avg_ratio']:.1f}× this customer's usual payment" if f["amount_to_avg_ratio"] >= 1.6
                                    else "Amount is in line with the customer's usual spending"),
    "amount_to_avg_ratio": lambda v, f: (f"Amount is {v:.1f}× this customer's usual payment" if v >= 1.6 else "Amount is in line with the customer's usual spending"),
    "amount_to_balance_ratio": lambda v, f: ("Amount not comparable to balance" if _nan(v) else f"Payment uses {min(v, 9.99) * 100:.0f}% of the available balance"),
    "amount_vs_income": lambda v, f: f"Amount is {v * 100:.0f}% of estimated monthly income",
    "channel_c": lambda v, f: f"Paid via {CH[int(v)]}", "txn_type_c": lambda v, f: "Collect-request approval" if v == 4 else "Standard payment flow",
    "category_c": lambda v, f: "Payment category", "payee_type_c": lambda v, f: f"Payee is {PT[int(v)]}",
    "payee_verified": lambda v, f: "Verified merchant" if v == 1 else ("Unverified merchant" if v == 0 else "Payee is a person, not a merchant"),
    "payee_internal": lambda v, f: "Payee holds an account on this platform" if v else "Payee is outside the platform",
    "payee_age_days": lambda v, f: f"Payee account is {v:.0f} days old" if v < 365 else "Payee account is long-established",
    "device_type_c": lambda v, f: "Device type", "os_major": lambda v, f: "Operating-system version", "network_c": lambda v, f: "Network type",
    "login_c": lambda v, f: "Logged in with password + OTP" if v == 2 else "Logged in with biometric/PIN",
    "hour": lambda v, f: f"Payment made at {int(v):02d}:{int((v % 1) * 60):02d}", "day_of_week": lambda v, f: "Day of week", "is_weekend": lambda v, f: "Weekend payment" if v else "Weekday payment",
    "is_night": lambda v, f: "Payment made at night (before 6 am)" if v else "Payment made during the day",
    "hour_dev": lambda v, f: f"Made {v:.1f} h away from the customer's usual active time" if v >= 3 else "Made around the customer's usual time",
    "segment_c": lambda v, f: "Customer segment", "kyc_c": lambda v, f: "Minimum-KYC account" if v == 0 else "Full-KYC account",
    "sender_age_days": lambda v, f: f"Sender account is {v:.0f} days old",
    "failed_pin": lambda v, f: f"{int(v)} wrong PIN attempt(s) in the last 10 minutes" if v > 0 else "No failed PIN attempts",
    "sim_days": lambda v, f: f"SIM was changed {v:.1f} days ago" if v < 14 else "No recent SIM change",
    "pin_days": lambda v, f: f"PIN/password was reset {v:.1f} days ago" if v < 14 else "No recent PIN/password reset",
    "rooted": lambda v, f: "Rooted or emulated device" if v else "Genuine, unmodified device",
    "remote": lambda v, f: "Screen-sharing / remote-access app active during payment" if v else "No remote-access app detected",
    "vpn": lambda v, f: "VPN or proxy in use" if v else "No VPN or proxy",
    "time_since_login": lambda v, f: f"Payment started {v:.0f} s after login",
    "is_new_device": lambda v, f: "Payment from a device never seen on this account" if v else "Payment from a trusted device",
    "device_age_days": lambda v, f: f"Device has been on the account for {v:.0f} days" if v >= 1 else "Brand-new device on the account",
    "balance_before": lambda v, f: f"Balance before payment {inr(v)}",
    "distance_from_home_km": lambda v, f: f"Payment made {v:.0f} km from home city" if v > 50 else "Payment made in the home city",
    "ip_geo_distance_km": lambda v, f: f"IP location is {v:.0f} km from the payment location" if v > 50 else "IP location matches payment location",
    "sender_txn_count_1min": lambda v, f: f"{int(v)} other attempt(s) in the last minute", "sender_txn_count_10min": lambda v, f: f"{int(v)} other attempt(s) in the last 10 minutes",
    "sender_txn_count_1h": lambda v, f: f"{int(v)} other attempt(s) in the last hour", "sender_txn_count_24h": lambda v, f: f"{int(v)} other attempt(s) in the last 24 hours",
    "sender_amount_sum_1h": lambda v, f: f"{inr(v)} attempted in the last hour", "sender_amount_sum_24h": lambda v, f: f"{inr(v)} attempted in the last 24 hours",
    "sender_distinct_payees_1h": lambda v, f: f"{int(v)} different payee(s) paid in the last hour",
    "device_txn_count_1h": lambda v, f: f"{int(v)} other attempt(s) from this device in the last hour",
    "device_distinct_accounts_24h": lambda v, f: f"Device used by {int(v)} other account(s) in 24 h" if v >= 1 else "Device used by this account only",
    "payee_inbound_txn_count_1h": lambda v, f: f"Payee received {int(v)} payment(s) in the last hour", "payee_inbound_txn_count_24h": lambda v, f: f"Payee received {int(v)} payment(s) in 24 hours",
    "payee_inbound_unique_senders_1h": lambda v, f: f"{int(v)} different senders paid this payee in the last hour",
    "payee_inbound_unique_senders_24h": lambda v, f: f"{int(v)} different senders paid this payee in 24 hours",
    "payee_times_reported_before": lambda v, f: f"Payee reported for fraud {int(v)} time(s)" if v > 0 else "Payee has no fraud reports",
    "payee_is_new_for_sender": lambda v, f: "First-time payee, not a saved beneficiary" if v else "Known or saved payee",
    "minutes_since_last_txn": lambda v, f: f"Previous attempt was {_mins(v)} ago", "distance_from_last_txn_km": lambda v, f: ("No earlier location" if _nan(v) else f"{v:.0f} km from the previous payment location"),
    "implied_speed_kmph": lambda v, f: ("No earlier location" if _nan(v) else (f"Implied travel speed {v:.0f} km/h (impossible travel)" if v > 800 else "Travel speed is plausible")),
    "minutes_since_last_credit": lambda v, f: ("No recent incoming credit" if _nan(v) else f"Money last arrived in this account {_mins(v)} ago"),
    "remark_risk": lambda v, f: f"Payment note looks scam-like ({v * 100:.0f}% text risk)" if v >= 0.5 else "Payment note looks harmless",
    "has_remark": lambda v, f: "Sender typed a payment note" if v else "No payment note",
}


def describe(feature, f):
    fn = DESC.get(feature)
    try:
        return fn(f[feature], f) if fn else feature.replace("_", " ")
    except Exception:
        return feature.replace("_", " ")


def reasons(contribs, features, fdict, k_risk=6, k_ok=3, min_abs=0.04):
    pos, neg, seen = [], [], set()
    order = sorted(range(len(features)), key=lambda i: -contribs[i])
    for i in order:
        c = float(contribs[i])
        if c < min_abs or len(pos) >= k_risk: break
        t = describe(features[i], fdict)
        if t not in seen: seen.add(t); pos.append(dict(feature=features[i], text=t, impact=round(c, 3)))
    for i in order[::-1]:
        c = float(contribs[i])
        if c > -min_abs or len(neg) >= k_ok: break
        t = describe(features[i], fdict)
        if t not in seen: seen.add(t); neg.append(dict(feature=features[i], text=t, impact=round(c, 3)))
    return pos, neg


def infer_pattern(f):
    """Heuristic label for the analyst; derived from verified features only."""
    nd = f["is_new_device"] >= 1
    if nd and (f["failed_pin"] >= 1 or f["sim_days"] < 3 or f["pin_days"] < 3 or f["rooted"] >= 1):
        return "Account takeover", "Credentials or SIM likely compromised: contact the customer on the registered number and freeze the session."
    if f["payee_inbound_unique_senders_24h"] >= 3 or f["minutes_since_last_credit"] <= 30 and f["payee_is_new_for_sender"] >= 1 and f["amount_to_balance_ratio"] >= 0.8:
        return "Mule account activity", "Money is being collected or passed through quickly: hold the payee account and trace onward transfers."
    if f["sender_txn_count_10min"] >= 4 or f["device_txn_count_1h"] >= 6:
        return "Velocity / card-testing burst", "Many rapid attempts: throttle the session and review the device."
    if (f["implied_speed_kmph"] == f["implied_speed_kmph"]) and f["implied_speed_kmph"] > 800:
        return "Impossible travel", "Two payments from far-apart locations in minutes: likely cloned credentials."
    if f["txn_type_c"] == 4:
        return "Collect-request scam", "Customer is approving a collect request, a common refund/prize scam: confirm the customer expects money."
    if f["remote"] >= 1 or (f["payee_is_new_for_sender"] >= 1 and f["amount_to_avg_ratio"] >= 2):
        return "Possible authorised-push-payment scam", "Customer may be coached by a fraudster: call them, ask who they are paying and why."
    return "Anomalous payment", "Behaviour deviates from the customer's baseline: verify with the customer."


def narrative_template(score, decision, pattern, advice, pos, ev_ctx):
    drivers = "; ".join(p["text"] for p in pos[:4]) or "no single dominant signal"
    return (f"Risk {score:.0f}/100, decision: {decision.replace('_', ' ')}. Likely pattern: {pattern}. "
            f"{ev_ctx} Main drivers: {drivers}. Recommended action: {advice}")


_llm = dict(ok=None, t=0.0)


def llm_available():
    if time.time() - _llm["t"] < 30 and _llm["ok"] is not None: return _llm["ok"]
    try:
        urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=0.8).read(); _llm["ok"] = True
    except Exception:
        _llm["ok"] = False
    _llm["t"] = time.time(); return _llm["ok"]


def llm_narrative(facts):
    """Rephrase verified facts for an analyst with local LLaMA 3 (Ollama). Returns None if unavailable."""
    if not llm_available(): return None
    prompt = ("You are a fraud analyst assistant. Using ONLY the JSON facts below, write 3 short sentences explaining why this payment was flagged and what the analyst should do. "
              "Do not invent facts, do not change the decision.\nFACTS: " + json.dumps(facts, ensure_ascii=False))
    try:
        req = urllib.request.Request(OLLAMA_URL + "/api/generate", data=json.dumps(dict(model=OLLAMA_MODEL, prompt=prompt, stream=False, options=dict(temperature=0.2))).encode(),
                                     headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req, timeout=20).read())["response"].strip()
    except Exception:
        _llm["ok"] = False; return None
