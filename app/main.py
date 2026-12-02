"""FraudLens API + web UI server."""
import asyncio, base64, hashlib, hmac, json, math, os, random, secrets, time
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .config import WEB, MODEL_VERSION, DB_PATH
from .engine import FEATURES, ts_to_dt
from .explain import llm_available
from .automation import Automation
from .live import Controller
from .rules import RULES
from .lab import Lab, SCENARIOS, pay_event
from .pipeline import Platform
from .replay import Replay


def clean(o):
    if isinstance(o, float): return None if (o != o or o in (float("inf"), float("-inf"))) else o
    if isinstance(o, dict): return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)): return [clean(v) for v in o]
    if isinstance(o, np.generic): return clean(o.item())
    if isinstance(o, np.ndarray): return clean(o.tolist())
    return o


class SafeJSON(JSONResponse):
    def render(self, content: Any) -> bytes:
        return json.dumps(clean(content), ensure_ascii=False, default=str, separators=(",", ":")).encode("utf-8")


class ScoreRequest(BaseModel):  # noqa
    """Pre-authorisation scoring request. Only sender, payee and amount are mandatory; everything else has sensible defaults."""
    model_config = ConfigDict(extra="allow")
    sender_user_id: str = Field(..., examples=["U000123"])
    payee_id: str = Field(..., examples=["PX000045"])
    amount: float = Field(..., gt=0)
    txn_id: Optional[str] = None
    timestamp: Optional[str] = None
    channel: str = "UPI"
    txn_type: str = "TRANSFER"
    merchant_category: Optional[str] = None
    remark: str = ""
    balance_before: Optional[float] = None
    device_id: Optional[str] = None
    device_type: str = "ANDROID"
    os_version: str = "Android 13"
    network_type: str = "4G"
    login_method: str = "PIN"
    is_new_device: int = 0
    device_age_days: float = 365.0
    is_rooted_or_emulator: int = 0
    remote_access_app_active: int = 0
    vpn_or_proxy_flag: int = 0
    failed_pin_attempts_last_10min: int = 0
    sim_change_days_ago: float = 400.0
    password_or_pin_reset_days_ago: float = 200.0
    time_since_login_sec: float = 45.0
    txn_city: Optional[str] = None
    txn_lat: Optional[float] = None
    txn_lon: Optional[float] = None
    ip_geo_lat: Optional[float] = None
    ip_geo_lon: Optional[float] = None
    payee_saved_beneficiary: int = 0
    explain: bool = False
    ifsc: Optional[str] = None
    currency: str = "INR"
    ip_address: Optional[str] = None
    use_real_ip: bool = False


class PayRequest(BaseModel):
    user_id: str
    payee_id: str
    amount: float = Field(..., gt=0)
    remark: str = ""
    channel: str = "UPI"
    payee_saved: bool = False
    payee_name: Optional[str] = None
    new_payee_age_days: Optional[float] = None
    ifsc: Optional[str] = None
    currency: str = "INR"
    use_real_ip: bool = False
    context: Dict[str, Any] = {}


class VerifyRequest(BaseModel):
    txn_id: str
    verified: bool
    reason: str = ""


class CreditRequest(BaseModel):
    sender_user_id: str
    amount: float
    timestamp: Optional[str] = None


class ActionRequest(BaseModel):
    action: str
    notes: str = ""
    analyst: str = "analyst"


class ConfigRequest(BaseModel):
    step_up: float
    block: float
    cost: Optional[Dict[str, float]] = None


class TextRequest(BaseModel):
    text: str


class AttackRequest(BaseModel):
    scenario: str
    repeat: int = 1


class SpeedRequest(BaseModel):
    speed: float


P: Platform = None; REPLAY: Replay = None; LAB: Lab = None; CTRL: Controller = None; AUTO: Automation = None


async def _ticker():
    """Push a stats snapshot to every connected browser once per second (keeps all tabs in sync)."""
    while True:
        await asyncio.sleep(1)
        try:
            k = await asyncio.to_thread(P.kpis); P.hub.publish("stats", dict(k=k, series=P.series_out(60), mode=CTRL.status(), open=P.open_cases, t1=P.t1, t2=P.t2))
        except Exception as e: print("ticker error:", repr(e))


@asynccontextmanager
async def lifespan(app):
    global P, REPLAY, LAB, CTRL, AUTO
    P = Platform(); REPLAY = Replay(P); LAB = Lab(P); CTRL = Controller(P, REPLAY, LAB); AUTO = Automation(P)
    asyncio.create_task(P.hub.pump()); asyncio.create_task(_ticker())
    mode = os.getenv("FRAUDLENS_MODE") or ("off" if os.getenv("FRAUDLENS_AUTOSTART") == "0" else "live")
    if os.getenv("FRAUDLENS_SPEED"): REPLAY.set_speed(float(os.getenv("FRAUDLENS_SPEED")))
    CTRL.set_mode(mode)
    yield
    REPLAY.stop = True; CTRL.stop = True; AUTO.stop = True; P.store.stop = True


app = FastAPI(title="FraudLens", version="1.0", default_response_class=SafeJSON, lifespan=lifespan,
              description="Real-time payment fraud prevention platform: pre-authorisation scoring, explanations, cases, network view, attack lab.")
_cors = [o.strip() for o in os.getenv("FRAUDLENS_CORS", "").split(",") if o.strip()]
if _cors: app.add_middleware(CORSMiddleware, allow_origins=_cors, allow_methods=["*"], allow_headers=["*"], allow_credentials=True)


# ----------------------------------------------------------------------------- optional password protection (set FRAUDLENS_PASSWORD when hosting publicly)
def _pw(): return os.getenv("FRAUDLENS_PASSWORD", "")
def _token(): return hmac.new(_pw().encode(), b"fraudlens-session", hashlib.sha256).hexdigest()


@app.middleware("http")
async def password_gate(request: Request, call_next):
    pw = _pw()
    if not pw or request.url.path in ("/api/health", "/favicon.ico"): return await call_next(request)
    if hmac.compare_digest(request.cookies.get("fl_auth", ""), _token()): return await call_next(request)
    h = request.headers.get("authorization", "")
    if h.lower().startswith("basic "):
        try: given = base64.b64decode(h[6:]).decode().split(":", 1)[1]
        except Exception: given = ""
        if hmac.compare_digest(given, pw):
            resp = await call_next(request); resp.set_cookie("fl_auth", _token(), httponly=True, samesite="lax", secure=request.url.scheme == "https", max_age=86400 * 14); return resp
    return JSONResponse({"detail": "Authentication required"}, status_code=401, headers={"WWW-Authenticate": 'Basic realm="FraudLens"'})



def nf(e): raise HTTPException(404, str(e).strip("'\""))


# ----------------------------------------------------------------------------- system
@app.get("/api/health", tags=["system"])
def health():
    return dict(ok=True, model=MODEL_VERSION, clock=str(ts_to_dt(P.replay_t)))


@app.get("/v1/system", tags=["system"])
def system():
    c = P.store.q_one("SELECT (SELECT COUNT(*) FROM decisions) d, (SELECT COUNT(*) FROM cases) c, (SELECT COUNT(*) FROM feedback) f")
    m = P.metrics
    return dict(model=MODEL_VERSION, features=len(FEATURES), kafka=P.kafka.status(), llm=dict(available=llm_available(), note="Optional local LLaMA 3 via Ollama; deterministic narratives are used otherwise."),
                db=c, db_path=str(DB_PATH), thresholds=dict(step_up=P.t1, block=P.t2), engine_clock=str(ts_to_dt(P.replay_t)),
                dataset=m["dataset"], splits=m["splits"], replay=REPLAY.status(), dynamic_payees=P.ref.dynamic)


# ----------------------------------------------------------------------------- scoring
def client_ip(request: Request):
    xf = request.headers.get("x-forwarded-for")
    return xf.split(",")[0].strip() if xf else (request.client.host if request.client else None)


def enrich_event(ev, body, ip):
    """Free-API enrichment (IFSC, link safety, IP intelligence, FX). Never blocks scoring: failures degrade to local checks."""
    info = {}; ctx = ev.setdefault("_ctx", {}); I = P.integ
    if body.get("ifsc"):
        r = I.ifsc_lookup(body["ifsc"]); info["ifsc"] = r
        if r.get("valid_format") is False or r.get("found") is False: ctx["ifsc_invalid"] = 1
    links = I.check_text(ev.get("remark") or "")
    if links:
        info["links"] = links
        if any(l["risk"] >= .7 for l in links): ctx["phish_link"] = 1
        if any(l["feed_hit"] or l.get("safe_browsing") for l in links): ctx["phish_feed"] = 1
    if body.get("use_real_ip") or body.get("ip_address"):
        r = I.ip_lookup(body.get("ip_address") or ip); info["ip"] = r
        if r.get("ok"):
            if r.get("proxy") or r.get("hosting"): ev["vpn_or_proxy_flag"] = 1
            if r.get("lat") is not None: ev["ip_geo_lat"], ev["ip_geo_lon"] = r["lat"], r["lon"]
    cur = (body.get("currency") or "INR").upper()
    if cur != "INR":
        fx = I.fx_rate(cur); info["fx"] = dict(fx, currency=cur, original_amount=ev["amount"])
        if fx.get("rate"): ev["amount"] = round(float(ev["amount"]) * fx["rate"], 2)
    return info


@app.post("/v1/score", tags=["scoring"], summary="Pre-authorisation fraud decision")
def score(req: ScoreRequest, request: Request):
    body = req.model_dump(exclude_none=True); ev = dict(body); explain = ev.pop("explain", False)
    for k in ("ifsc", "currency", "ip_address", "use_real_ip"): ev.pop(k, None)
    if body.get("sender_user_id") not in P.ref.uidx: raise HTTPException(404, f"unknown sender_user_id {body.get('sender_user_id')}")
    info = enrich_event(ev, body, client_ip(request))
    try: out = P.score(ev, source="api", explain=explain or bool(info), hold_stepup=True)
    except KeyError as e: nf(e)
    if len(P.pending) > 5000:
        for k in list(P.pending)[:1000]: P.pending.pop(k, None)
    out["enrichment"] = info; return out


@app.post("/v1/pay", tags=["scoring"], summary="Friendly payment endpoint used by the customer simulator page")
def pay(req: PayRequest, request: Request):
    body = req.model_dump()
    try: ev = pay_event(LAB, body)
    except KeyError as e: nf(e)
    info = enrich_event(ev, body, client_ip(request))
    out = P.score(ev, source="api", explain=True, hold_stepup=True)
    ref = P.ref; pi = ref.pidx[req.payee_id]
    out["payee"] = dict(id=req.payee_id, name=ref.p_name[pi] or req.payee_id, kind=("merchant", "account", "person")[ref.p_type[pi]]); out["enrichment"] = info
    out["customer_message"] = {"ALLOW": "Payment approved.", "STEP_UP": "For your safety, please confirm this payment.",
                               "BLOCK": "We stopped this payment to protect your money. A specialist may call you."}[out["decision"]]
    return out


@app.post("/v1/stepup/verify", tags=["scoring"], summary="Customer's answer to a step-up challenge")
def verify(req: VerifyRequest):
    try: return P.complete_stepup(req.txn_id, req.verified, req.reason)
    except KeyError as e: nf(e)


@app.post("/v1/events/credit", tags=["scoring"], summary="Report money arriving in an account (salary, refund)")
def credit(req: CreditRequest):
    ref = P.ref
    if req.sender_user_id not in ref.uidx: raise HTTPException(404, "unknown user")
    from .engine import to_ts
    with P.lock:
        t = to_ts(req.timestamp) if req.timestamp else P.sim_clock(); P.engine.apply_reports(t); P.engine.credit(ref.uidx[req.sender_user_id], t, req.amount)
    return dict(ok=True)


# ----------------------------------------------------------------------------- decisions & cases
@app.get("/v1/decisions", tags=["decisions"])
def decisions(limit: int = Query(60, le=500), decision: str = "", sender: str = "", only_flagged: bool = False):
    rows = [r for r in reversed(P.recent)]
    if decision: rows = [r for r in rows if r["decision"] == decision]
    if sender: rows = [r for r in rows if r["sender"] == sender]
    if only_flagged: rows = [r for r in rows if r["decision"] != "ALLOW"]
    return [P._feed_item(r) for r in rows[:limit]]


@app.get("/v1/decisions/{txn_id}", tags=["decisions"])
def decision_detail(txn_id: str):
    try: d = P.explain_txn(txn_id)
    except KeyError as e: nf(e)
    row = P.store.q_one("SELECT * FROM decisions WHERE txn_id=?", (txn_id,)); d["decision_row"] = row
    return d


@app.get("/v1/cases", tags=["cases"])
def cases(status: str = "OPEN", decision: str = "", q: str = "", limit: int = Query(50, le=300), offset: int = 0, sort: str = "recent"):
    where, par = [], []
    if status and status != "ALL":
        if status == "CLOSED": where.append("status LIKE 'CLOSED%'")
        else: where.append("status=?"); par.append(status)
    if decision: where.append("decision=?"); par.append(decision)
    if q: where.append("(txn_id LIKE ? OR sender LIKE ? OR payee LIKE ? OR pattern LIKE ?)"); par += [f"%{q}%"] * 4
    order = {"recent": "created DESC", "score": "score DESC", "amount": "amount DESC"}.get(sort, "created DESC")
    sql = ("SELECT txn_id,status,priority,score,decision,amount,sender,payee,pattern,analyst_label,truth,scenario,source,created,sim_ts FROM cases"
           + (" WHERE " + " AND ".join(where) if where else "") + f" ORDER BY {order} LIMIT ? OFFSET ?")
    total = P.store.q_one("SELECT COUNT(*) n FROM cases" + (" WHERE " + " AND ".join(where) if where else ""), tuple(par))["n"]
    return dict(total=total, items=P.store.q_all(sql, tuple(par) + (limit, offset)))


@app.get("/v1/cases/summary", tags=["cases"])
def case_summary():
    rows = P.store.q_all("SELECT status, COUNT(*) n, ROUND(SUM(amount)) amount FROM cases GROUP BY status")
    pri = P.store.q_all("SELECT priority, COUNT(*) n FROM cases WHERE status='OPEN' GROUP BY priority")
    fb = P.store.q_one("SELECT SUM(label) fraud, COUNT(*) n FROM feedback")
    return dict(by_status=rows, open_by_priority=pri, feedback=fb)


@app.get("/v1/cases/{txn_id}", tags=["cases"])
def case_detail(txn_id: str):
    c = P.store.q_one("SELECT * FROM cases WHERE txn_id=?", (txn_id,))
    if not c: raise HTTPException(404, "case not found")
    for k in ("features", "reasons", "rules"): c[k] = json.loads(c[k]) if c[k] else None
    rec = P.store.q_all("SELECT txn_id,sim_ts,payee,amount,score,decision,scenario FROM decisions WHERE sender=? ORDER BY ts DESC LIMIT 12", (c["sender"],))
    ref = P.ref; pi = ref.pidx.get(c["payee"]); prof = None
    if pi is not None:
        prof = dict(id=c["payee"], name=ref.p_name[pi] or c["payee"], kind=("merchant", "on-platform account", "external person")[ref.p_type[pi]], age_days=round(ref.p_age0[pi] + P.engine.clock / 86400),
                    reports=P.engine.reports.get(pi, 0), verified=ref.p_ver[pi], inbound_24h=len({s for _, s in P.engine.P.get(pi, [])}))
    c["sender_recent"] = rec; c["payee_profile"] = prof
    ui = ref.uidx.get(c["sender"])
    if ui is not None: c["sender_profile"] = dict(segment=ref.u_segname[ui], home_city=ref.city_names[ref.u_home[ui]], avg_payment=round(ref.u_bmean[ui]), monthly_income=round(ref.u_income[ui]))
    return c


@app.post("/v1/cases/{txn_id}/action", tags=["cases"])
def case_action(txn_id: str, req: ActionRequest):
    try: return P.case_action(txn_id, req.action, req.notes, req.analyst)
    except KeyError as e: nf(e)
    except ValueError as e: raise HTTPException(400, str(e))


@app.post("/v1/cases/{txn_id}/narrative", tags=["cases"], summary="Generate the analyst narrative with local LLaMA 3 (if Ollama is running)")
def case_llm(txn_id: str):
    try: return P.llm_for_case(txn_id)
    except KeyError as e: nf(e)


@app.get("/v1/feedback/export", tags=["cases"], summary="Analyst labels as CSV (txn_id,label) for scripts/train.py --feedback")
def feedback_export():
    rows = P.store.q_all("SELECT txn_id, label FROM feedback ORDER BY id")
    return PlainTextResponse("txn_id,label\n" + "\n".join(f"{r['txn_id']},{r['label']}" for r in rows), media_type="text/csv")


# ----------------------------------------------------------------------------- live stats
@app.get("/v1/stats", tags=["live"])
def stats(): return P.kpis()


@app.get("/v1/series", tags=["live"])
def series(n: int = 90): return P.series_out(n)


@app.get("/v1/replay/status", tags=["live"])
def replay_status(): return REPLAY.status()


@app.get("/v1/mode", tags=["live"], summary="Current traffic mode: live stream, benchmark replay or paused")
def get_mode(): return CTRL.status()


class ModeRequest(BaseModel):
    mode: str
    rate: Optional[float] = None
    attacks_per_min: Optional[float] = None


@app.post("/v1/mode", tags=["live"], summary="Switch between live stream, benchmark replay and paused")
def set_mode(req: ModeRequest):
    try: return CTRL.set_mode(req.mode, req.rate, req.attacks_per_min)
    except ValueError as e: raise HTTPException(400, str(e))


@app.post("/v1/replay/{action}", tags=["live"])
def replay_ctl(action: str, req: Optional[SpeedRequest] = None):
    if action == "start": CTRL.set_mode("replay")
    elif action == "pause": CTRL.set_mode("off")
    elif action == "reset":
        CTRL.set_mode("off"); REPLAY.reset(); P.hub.publish("mode", CTRL.status())
    elif action == "speed" and req: REPLAY.set_speed(req.speed)
    else: raise HTTPException(400, "action must be start, pause, reset or speed")
    return REPLAY.status()


@app.get("/v1/lab/scenarios", tags=["lab"])
def lab_scenarios(): return SCENARIOS


@app.post("/v1/lab/attack", tags=["lab"], summary="Launch a fresh attack episode through the live pipeline")
def lab_attack(req: AttackRequest):
    try: return LAB.run(req.scenario, req.repeat)
    except KeyError as e: nf(e)


@app.get("/v1/graph", tags=["network"])
def graph(): return P.graph.snapshot()


# ----------------------------------------------------------------------------- model lab
@app.get("/v1/model/metrics", tags=["model"])
def model_metrics():
    m = dict(P.metrics); m.pop("drift", None); m["thresholds_live"] = dict(step_up=P.t1, block=P.t2); m["cost"] = P.cost; return m


@app.get("/v1/model/threshold", tags=["model"], summary="What-if: metrics for a (step-up, block) threshold pair on held-out data")
def model_threshold(t1: float, t2: float, split: str = "test"):
    if not (0 <= t1 <= t2 <= 1): raise HTTPException(400, "need 0 <= t1 <= t2 <= 1")
    return P.threshold_explorer(t1, t2, split)


@app.get("/v1/model/drift", tags=["model"])
def model_drift(): return P.drift()


@app.get("/v1/config", tags=["model"])
def get_config(): return dict(step_up=P.t1, block=P.t2, cost=P.cost, defaults=P.metrics["thresholds"])


@app.put("/v1/config", tags=["model"])
def put_config(req: ConfigRequest):
    if not (0 <= req.step_up <= req.block <= 1): raise HTTPException(400, "need 0 <= step_up <= block <= 1")
    with P.lock:
        P.t1, P.t2 = req.step_up, req.block; P.store.set_config("thresholds", dict(step_up=req.step_up, block=req.block))
        if req.cost: P.cost.update(req.cost); P.store.set_config("cost", P.cost)
    P.store.audit("admin", "update_thresholds", f"{req.step_up}/{req.block}"); return get_config()


@app.post("/v1/scan-text", tags=["model"], summary="Scam message scanner")
def scan(req: TextRequest):
    if not req.text.strip(): raise HTTPException(400, "text required")
    p, terms = P.scanner.explain(req.text)
    links = P.integ.check_text(req.text)
    if any(l["verdict"] in ("known phishing", "dangerous") for l in links): p = max(p, 0.9)
    elif any(l["verdict"] == "suspicious" for l in links): p = max(p, 0.55)
    return dict(scam_probability=round(p, 4), verdict="Likely scam" if p >= .7 else "Suspicious" if p >= .4 else "Looks genuine", terms=terms, links=links, model_metrics=P.metrics["scanner"])


# ----------------------------------------------------------------------------- lookups for the UI
@app.get("/v1/users", tags=["lookup"])
def users(q: str = "", limit: int = 12, random_pick: bool = False):
    ref = P.ref; ids = ref.user_ids
    if random_pick: idx = [i for i in random.sample(range(len(ids)), 60) if not ref.u_mule[i]][:limit]
    elif q: idx = [i for i, x in enumerate(ids) if q.upper() in x][:limit]
    else: idx = random.sample(range(len(ids)), limit)
    return [dict(id=ids[i], segment=ref.u_segname[i], home_city=ref.city_names[ref.u_home[i]], avg_payment=round(ref.u_bmean[i]), income=round(ref.u_income[i])) for i in idx]


@app.get("/v1/users/{uid}", tags=["lookup"])
def user_detail(uid: str):
    ref = P.ref
    if uid not in ref.uidx: raise HTTPException(404, "unknown user")
    i = ref.uidx[uid]
    known = [dict(id=p, name=ref.p_name[ref.pidx[p]] or p, kind=("merchant", "account", "person")[ref.p_type[ref.pidx[p]]]) for p in P.known.get(uid, []) if p in ref.pidx]
    rec = [r for r in reversed(P.recent) if r["sender"] == uid][:8]
    return dict(id=uid, segment=ref.u_segname[i], home_city=ref.city_names[ref.u_home[i]], avg_payment=round(ref.u_bmean[i]), income=round(ref.u_income[i]), balance=round(P.balance_of(i)),
                known_payees=known, recent=[P._feed_item(r) for r in rec], device=ref.u_device[i], typical_hour=round(ref.u_center[i], 1))


@app.get("/v1/payees/search", tags=["lookup"])
def payee_search(q: str = "", kind: str = "", limit: int = 10):
    ref = P.ref; out = []; ql = q.lower()
    kinds = {"merchant": 0, "account": 1, "external": 2}
    for i, pid in enumerate(ref.payee_ids):
        if kind in kinds and ref.p_type[i] != kinds[kind]: continue
        if ql and ql not in pid.lower() and ql not in (ref.p_name[i] or "").lower(): continue
        out.append(dict(id=pid, name=ref.p_name[i] or pid, kind=("merchant", "account", "person")[ref.p_type[i]], age_days=round(ref.p_age0[i]), verified=ref.p_ver[i]))
        if len(out) >= limit: break
    return out


@app.get("/v1/payee-presets", tags=["lookup"], summary="Ready-made payees for the Pay page")
def payee_presets(user: str = ""):
    ref = P.ref; R = random
    def row(i, label): return dict(id=ref.payee_ids[i], name=ref.p_name[i] or ref.payee_ids[i], label=label, age_days=round(ref.p_age0[i]), verified=ref.p_ver[i])
    out = []
    for pid in P.known.get(user, [])[:3]:
        if pid in ref.pidx: out.append(dict(row(ref.pidx[pid], "Saved payee"), saved=True))
    out.append(dict(row(R.choice(LAB.merch), "Verified merchant"), saved=False))
    out.append(dict(row(R.choice(LAB.ext), "New person (first time)"), saved=False))
    out.append(dict(row(R.choice(LAB.mules), "Young account (days old)"), saved=False))
    out.append(dict(row(R.choice(LAB.fake), "Unverified look-alike merchant"), saved=False))
    return out


# ----------------------------------------------------------------------------- automation & calibration
@app.get("/v1/automation", tags=["automation"])
def automation(): return AUTO.public()


class AutoRequest(BaseModel):
    model_config = ConfigDict(extra="allow")


@app.put("/v1/automation/{rule}", tags=["automation"])
def automation_update(rule: str, req: AutoRequest):
    try: return AUTO.update(rule, req.model_dump())
    except KeyError: raise HTTPException(404, "unknown automation rule")


@app.get("/v1/calibration", tags=["automation"], summary="Threshold advisor based on recent labelled live decisions")
def calibration(): return AUTO.calibration()


@app.get("/v1/rules", tags=["model"])
def rules():
    audit = {r["id"]: r for r in P.metrics.get("rules", [])}
    return [dict(id=r["id"], name=r["name"], min_action=r["min_action"], audit=audit.get(r["id"])) for r in RULES]


# ----------------------------------------------------------------------------- free-API integrations
@app.get("/v1/integrations", tags=["integrations"], summary="Status of every free API / alert channel")
def integrations(): return P.integ.status(llm_available())


@app.get("/v1/enrich/ip", tags=["integrations"], summary="IP intelligence (ip-api.com); defaults to the caller's IP")
def enrich_ip(request: Request, ip: Optional[str] = None): return P.integ.ip_lookup(ip or client_ip(request))


@app.get("/v1/enrich/ifsc/{code}", tags=["integrations"], summary="IFSC lookup (ifsc.razorpay.com) with offline format check")
def enrich_ifsc(code: str): return P.integ.ifsc_lookup(code)


@app.get("/v1/enrich/pincode/{pin}", tags=["integrations"])
def enrich_pin(pin: str): return P.integ.pincode_lookup(pin)


@app.get("/v1/enrich/fx", tags=["integrations"], summary="Convert a foreign-currency amount to INR (frankfurter.app)")
def enrich_fx(frm: str = "USD", amount: float = 1.0):
    r = P.integ.fx_rate(frm); return dict(r, currency=frm.upper(), amount=amount, inr=round(amount * r["rate"], 2) if r.get("rate") else None)


@app.post("/v1/enrich/url", tags=["integrations"], summary="Check the links in a message (OpenPhish feed + heuristics + optional Safe Browsing)")
def enrich_url(req: TextRequest): return P.integ.check_text(req.text)


@app.post("/v1/alerts/test", tags=["integrations"], summary="Send a test alert to Telegram / webhook")
def alerts_test(): return P.integ.test_notify()


# ----------------------------------------------------------------------------- investigation
@app.get("/v1/search", tags=["lookup"])
def search(q: str = Query(..., min_length=2), limit: int = 6):
    ref = P.ref; ql = q.strip(); up = ql.upper(); res = dict(users=[], payees=[], transactions=[])
    for i, uid in enumerate(ref.user_ids):
        if up in uid: res["users"].append(dict(id=uid, segment=ref.u_segname[i], home_city=ref.city_names[ref.u_home[i]]));
        if len(res["users"]) >= limit: break
    low = ql.lower()
    for i, pid in enumerate(ref.payee_ids):
        if up in pid or (len(low) >= 3 and low in (ref.p_name[i] or "").lower()):
            res["payees"].append(dict(id=pid, name=ref.p_name[i] or pid, kind=("merchant", "account", "person")[ref.p_type[i]]))
            if len(res["payees"]) >= limit: break
    for k in reversed(list(P.vals_cache.keys())):
        if up in k.upper():
            m = P.vals_cache[k][1]; res["transactions"].append(dict(id=k, sender=m["sender"], payee=m["payee"], amount=m["amount"], decision=m["decision"], score=m["score"]))
            if len(res["transactions"]) >= limit: break
    return res


@app.get("/v1/users/{uid}/timeline", tags=["lookup"])
def user_timeline(uid: str, limit: int = Query(120, le=500)):
    if uid not in P.ref.uidx: raise HTTPException(404, "unknown user")
    rows = P.store.q_all("SELECT txn_id,sim_ts,payee,amount,score,decision,scenario,truth,status,source FROM decisions WHERE sender=? ORDER BY ts DESC LIMIT ?", (uid, limit))
    return rows[::-1]


@app.get("/v1/payees/{pid}", tags=["lookup"])
def payee_detail(pid: str):
    ref = P.ref
    if pid not in ref.pidx: raise HTTPException(404, "unknown payee")
    i = ref.pidx[pid]; inbound = P.store.q_all("SELECT txn_id,sim_ts,sender,amount,score,decision,scenario,truth FROM decisions WHERE payee=? ORDER BY ts DESC LIMIT 40", (pid,))
    senders = {r["sender"] for r in inbound}; q = P.engine.P.get(i, [])
    return dict(id=pid, name=ref.p_name[i] or pid, kind=("merchant", "on-platform account", "external person")[ref.p_type[i]], age_days=round(ref.p_age0[i] + P.replay_t / 86400), verified=ref.p_ver[i],
                reports=P.engine.reports.get(i, 0), inbound_24h=len(q), senders_24h=len({s for _, s in q}), inbound=inbound, distinct_senders_recent=len(senders),
                flagged_inbound=sum(1 for r in inbound if r["decision"] != "ALLOW"), total_inbound_amount=round(sum(r["amount"] for r in inbound)))


@app.get("/v1/heatmap", tags=["live"], summary="Flagged share by weekday and hour")
def heatmap(): return dict(cells=[dict(dow=i // 24, hour=i % 24, total=v[0], flagged=v[1]) for i, v in enumerate(P.heat)])


@app.get("/v1/export/decisions.csv", tags=["cases"], summary="Download recent decisions as CSV")
def export_decisions():
    rows = P.store.q_all("SELECT txn_id,sim_ts,sender,payee,amount,score,decision,source,truth,scenario,latency_ms,status FROM decisions ORDER BY ts DESC LIMIT 20000")
    head = "txn_id,sim_ts,sender,payee,amount,score,decision,source,truth,scenario,latency_ms,status"
    return PlainTextResponse(head + "\n" + "\n".join(",".join("" if r[k] is None else str(r[k]) for k in head.split(",")) for r in rows), media_type="text/csv")


# ----------------------------------------------------------------------------- websocket + static
@app.websocket("/ws")
async def ws(sock: WebSocket):
    if _pw() and not hmac.compare_digest(sock.cookies.get("fl_auth", ""), _token()):
        await sock.close(code=1008); return
    await sock.accept(); P.hub.clients.add(sock)
    try:
        while True: await sock.receive_text()
    except WebSocketDisconnect: pass
    except Exception: pass
    finally: P.hub.clients.discard(sock)


app.mount("/static", StaticFiles(directory=str(WEB)), name="static")


@app.get("/", include_in_schema=False)
def index(): return FileResponse(str(WEB / "index.html"))
