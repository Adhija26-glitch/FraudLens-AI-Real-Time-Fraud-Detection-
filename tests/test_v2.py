"""v2 features: live stream, automation, enrichment rules, investigation endpoints, websocket push."""
import json, os, sys, tempfile, time
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["FRAUDLENS_DB"] = str(Path(tempfile.mkdtemp()) / "v2.db"); os.environ["FRAUDLENS_MODE"] = "off"; os.environ["FRAUDLENS_OFFLINE"] = "1"
from fastapi.testclient import TestClient
from app import main as M


@pytest.fixture(scope="module")
def c():
    with TestClient(M.app) as cl:
        yield cl


def test_live_stream_end_to_end(c):
    r = c.post("/v1/mode", json=dict(mode="live", rate=60, attacks_per_min=40)).json(); assert r["mode"] == "live"
    for _ in range(60):                       # wait (up to 30 s) until enough traffic and attacks have flowed
        time.sleep(0.5); k = c.get("/v1/stats").json()
        if k["total"] > 250 and k["fraud_seen"] >= 10: break
    assert k["total"] > 200 and k["fraud_seen"] >= 8, k
    assert k["recall"] >= 0.8, k["recall"]
    assert k["false_positive_rate"] < 0.06, k["false_positive_rate"]
    assert k["p95"] < 25
    assert c.get("/v1/mode").json()["generated"] > 100 and c.get("/v1/mode").json()["attacks"] >= 1


def test_automation_tick_and_log(c):
    for _ in range(30):                       # let a few cases pile up, then tick manually
        if c.get("/v1/cases/summary").json(): pass
        time.sleep(0.2)
    M.AUTO.tick(); a = c.get("/v1/automation").json()
    assert set(a["rules"]) >= {"auto_clear_stepup", "sla_escalation", "alert_blocks", "auto_report_mule_hubs", "drift_guard"}
    r = c.put("/v1/automation/sla_escalation", json=dict(enabled=False)).json(); assert r["enabled"] is False
    c.put("/v1/automation/sla_escalation", json=dict(enabled=True)); assert c.put("/v1/automation/nope", json={}).status_code == 404
    # force-clear: a passed, low-risk step-up case older than 4 s
    M.P.store.exec_now("INSERT OR REPLACE INTO cases(txn_id,status,priority,score,decision,amount,sender,payee,pattern,advice,narrative,narrative_source,features,reasons,rules,source,created,sim_ts,challenge) VALUES('T-AUTO','OPEN','MEDIUM',10,'STEP_UP',100,'U000001','PX000001','x','x','x','t','{}','{}','[]','api',?,'2026',?)", (time.time() - 60, "passed"))
    M.AUTO.tick(); st = M.P.store.q_one("SELECT status, assigned FROM cases WHERE txn_id='T-AUTO'"); assert st["status"] == "CLOSED_AUTO" and st["assigned"] == "automation"
    assert any(e["rule"] == "auto_clear_stepup" for e in c.get("/v1/automation").json()["log"])


def test_calibration_advisor(c):
    cal = c.get("/v1/calibration").json(); assert "ready" in cal
    if cal["ready"]: assert 0 <= cal["suggested"]["step_up"] <= cal["suggested"]["block"] <= 1


def test_enrichment_rules_fire_offline(c):
    c.post("/v1/mode", json=dict(mode="off"))
    u = c.get("/v1/users?random_pick=true&limit=1").json()[0]; pre = c.get("/v1/payee-presets?user=" + u["id"]).json(); sv = [p for p in pre if p["label"].startswith("Verified")][0]
    base = dict(user_id=u["id"], payee_id=sv["id"], amount=100, payee_saved=True)
    ok = c.post("/v1/pay", json=base).json()
    bad = c.post("/v1/pay", json=dict(base, ifsc="BAD123")).json()
    assert any(r["id"] == "R5" for r in bad["rules_fired"]) and bad["decision"] in ("STEP_UP", "BLOCK") and bad["enrichment"]["ifsc"]["valid_format"] is False
    link = c.post("/v1/pay", json=dict(base, remark="pay at http://hdfc-secure-kyc.top/verify now")).json()
    assert any(r["id"] == "R6" for r in link["rules_fired"]) and link["enrichment"]["links"][0]["verdict"] in ("dangerous", "known phishing")
    fx = c.post("/v1/pay", json=dict(base, currency="USD", amount=10)).json(); assert fx["enrichment"]["fx"]["currency"] == "USD" and abs(fx["amount"] - 10 * fx["enrichment"]["fx"]["rate"]) < 1
    raw = c.post("/v1/score", json=dict(sender_user_id=u["id"], payee_id=sv["id"], amount=500, ifsc="ZZZZ0999999", remark="www.bit.ly/x")).json(); assert "enrichment" in raw


def test_integration_endpoints_degrade_gracefully(c):
    st = c.get("/v1/integrations").json(); assert len(st) >= 8 and all("state" in s for s in st)
    assert c.get("/v1/enrich/ifsc/abc").json()["valid_format"] is False
    assert c.get("/v1/enrich/fx?frm=USD&amount=5").json()["inr"] > 100
    assert c.get("/v1/enrich/ip").json()["ok"] is False        # offline mode
    assert c.post("/v1/enrich/url", json=dict(text="open bit.ly/kyc77")).json()[0]["risk"] >= .35
    assert c.post("/v1/alerts/test").json()["configured"] is False
    s = c.post("/v1/scan-text", json=dict(text="Update KYC at http://sbi-kyc-update.xyz/login now")).json(); assert s["links"] and s["scam_probability"] >= 0.55


def test_investigation_endpoints(c):
    c.post("/v1/mode", json=dict(mode="live", rate=40, attacks_per_min=30)); time.sleep(5); c.post("/v1/mode", json=dict(mode="off")); M.P.store.flush()
    cs = c.get("/v1/cases?status=ALL&limit=3").json()["items"]; assert cs
    cid = cs[0]; sender, payee = cid["sender"], cid["payee"]
    tl = c.get(f"/v1/users/{sender}/timeline").json(); assert isinstance(tl, list) and tl
    pd_ = c.get(f"/v1/payees/{payee}").json(); assert pd_["id"] == payee and "inbound" in pd_
    q = c.get("/v1/search?q=" + sender[:5]).json(); assert q["users"]
    assert c.get("/v1/search?q=" + cid["txn_id"][:6]).json()["transactions"] is not None
    assert len(c.get("/v1/heatmap").json()["cells"]) == 168
    rl = c.get("/v1/rules").json(); assert {r["id"] for r in rl} >= {"R1", "R5", "R7"}
    assert c.get("/v1/export/decisions.csv").text.startswith("txn_id,")
    assert c.get("/v1/users/NOPE/timeline").status_code == 404 and c.get("/v1/payees/NOPE").status_code == 404


def test_websocket_pushes_stats_and_txns(c):
    c.post("/v1/mode", json=dict(mode="live", rate=20, attacks_per_min=10))
    with c.websocket_connect("/ws") as ws:
        kinds = set(); t = time.time()
        while time.time() - t < 6 and not {"stats", "txn"} <= kinds:
            for m in json.loads(ws.receive_text()): kinds.add(m["k"])
    assert {"stats", "txn"} <= kinds, kinds
    c.post("/v1/mode", json=dict(mode="off"))


def test_mode_validation(c):
    assert c.post("/v1/mode", json=dict(mode="warp")).status_code == 400


def test_password_gate(c):
    os.environ["FRAUDLENS_PASSWORD"] = "s3cret"
    try:
        assert c.get("/api/health").status_code == 200                      # health stays open for load balancers
        assert c.get("/v1/stats").status_code == 401 and "Basic" in c.get("/v1/stats").headers["www-authenticate"]
        import base64
        bad = {"Authorization": "Basic " + base64.b64encode(b"u:wrong").decode()}; assert c.get("/v1/stats", headers=bad).status_code == 401
        good = {"Authorization": "Basic " + base64.b64encode(b"admin:s3cret").decode()}; r = c.get("/v1/stats", headers=good); assert r.status_code == 200 and "fl_auth" in r.headers.get("set-cookie", "")
        assert c.get("/v1/stats").status_code == 200                        # cookie now present in the client
        c.cookies.clear()
        with pytest.raises(Exception):
            with c.websocket_connect("/ws") as ws: ws.receive_text()
    finally:
        os.environ.pop("FRAUDLENS_PASSWORD", None); c.cookies.clear()
    assert c.get("/v1/stats").status_code == 200


def test_retention_prunes_old_rows(c):
    st = M.P.store; st.flush()
    for i in range(30): st.exec_now("INSERT OR REPLACE INTO decisions(txn_id,ts,sim_ts,sender,payee,amount,score,decision,source,latency_ms) VALUES(?,?,?,?,?,?,?,?,?,?)", (f"PR{i}", time.time() + 1e6 + i, "x", "U1", "P1", 1, 1, "ALLOW", "t", 1))
    n = st.prune(keep_decisions=10, keep_cases=10 ** 6, keep_audit=10 ** 6); assert n >= 19
    left = {r["txn_id"] for r in st.q_all("SELECT txn_id FROM decisions WHERE txn_id LIKE 'PR%'")}; assert "PR29" in left and "PR0" not in left
