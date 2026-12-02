"""End-to-end tests. Run: python -m pytest -q   (uses a temp database; replay is not auto-started)."""
import os, sys, tempfile
from pathlib import Path
import numpy as np, pytest
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["FRAUDLENS_DB"] = str(Path(tempfile.mkdtemp()) / "t.db"); os.environ["FRAUDLENS_MODE"] = "off"; os.environ["FRAUDLENS_OFFLINE"] = "1"
from fastapi.testclient import TestClient
from app import main as M


@pytest.fixture(scope="module")
def c():
    with TestClient(M.app) as cl:
        yield cl


def test_health_and_system(c):
    assert c.get("/api/health").json()["ok"]
    s = c.get("/v1/system").json(); assert s["features"] == 57 and s["thresholds"]["block"] > s["thresholds"]["step_up"]


def test_score_api_and_validation(c):
    r = c.post("/v1/score", json=dict(sender_user_id="U000123", payee_id="PX000045", amount=25000, remark="safe account transfer", remote_access_app_active=1, is_new_device=1, device_age_days=0, explain=True))
    assert r.status_code == 200; j = r.json(); assert j["decision"] in ("ALLOW", "STEP_UP", "BLOCK") and 0 <= j["risk_score"] <= 100 and j["latency_ms"] < 50
    assert c.post("/v1/score", json=dict(sender_user_id="NOPE", payee_id="PX1", amount=5)).status_code == 404
    assert c.post("/v1/score", json=dict(amount=-5)).status_code == 422


def test_pay_stepup_flow_and_cases(c):
    u = c.get("/v1/users?random_pick=true&limit=1").json()[0]; pre = c.get("/v1/payee-presets?user=" + u["id"]).json()
    new = [p for p in pre if p["label"].startswith("New person")][0]
    r = c.post("/v1/pay", json=dict(user_id=u["id"], payee_id=new["id"], amount=u["avg_payment"] * 9, remark="safe account transfer", context=dict(screen_share=True))).json()
    assert r["decision"] in ("STEP_UP", "BLOCK") and r["reasons"]["risk"], r["decision"]
    assert r["case_id"]; case = c.get("/v1/cases/" + r["case_id"]).json(); assert case["features"] and case["narrative"]
    a = c.post(f"/v1/cases/{r['case_id']}/action", json=dict(action="confirm_fraud")).json(); assert a["status"] == "CLOSED_FRAUD"
    assert "txn_id,label" in c.get("/v1/feedback/export").text
    assert c.post(f"/v1/cases/{r['case_id']}/action", json=dict(action="bogus")).status_code == 400
    for _ in range(12):  # find a step-up and complete it
        p = c.post("/v1/pay", json=dict(user_id=u["id"], payee_id=new["id"], amount=u["avg_payment"] * 4)).json()
        if p["decision"] == "STEP_UP":
            assert c.post("/v1/stepup/verify", json=dict(txn_id=p["txn_id"], verified=True)).json()["status"] in ("EXECUTED", "FAILED_INSUFFICIENT_FUNDS"); break


def test_attack_lab_detects(c):
    tot = det = 0
    for k in c.get("/v1/lab/scenarios").json():
        s = c.post("/v1/lab/attack", json=dict(scenario=k, repeat=2)).json()["summary"]; tot += s["fraud_steps"]; det += s["detected"]
    assert tot > 20 and det / tot >= 0.8, (det, tot)


def test_graph_model_scan_config(c):
    assert "rings" in c.get("/v1/graph").json()
    m = c.get("/v1/model/metrics").json(); assert m["test_pr_auc"] > 0.8 and m["test_recall_at_1pct_fpr"] > 0.8
    t = c.get("/v1/model/threshold?t1=0.05&t2=0.5").json(); assert 0 <= t["recall_flagged"] <= 1 and t["frauds"] > 100
    assert c.get("/v1/model/threshold?t1=0.9&t2=0.1").status_code == 400
    assert c.post("/v1/scan-text", json=dict(text="Your account will be blocked. Update KYC now or pay Rs 999 fee at bit.ly/x")).json()["scam_probability"] > 0.5
    cfg = c.get("/v1/config").json(); r = c.put("/v1/config", json=dict(step_up=cfg["step_up"], block=cfg["block"])); assert r.status_code == 200
    assert c.put("/v1/config", json=dict(step_up=0.9, block=0.1)).status_code == 400
    assert c.get("/v1/stats").json()["total"] > 0 and isinstance(c.get("/v1/series").json(), list)


def test_replay_controls_and_loop(c):
    P, R = M.P, M.REPLAY; assert c.post("/v1/replay/start").json()["running"]; c.post("/v1/replay/speed", json=dict(speed=80)); import time; time.sleep(1.5)
    st = c.post("/v1/replay/pause").json(); assert not st["running"] and st["position"] > 20
    n0 = R.n; R.n = R.i + 5; before = R.loops
    for _ in range(8): R.step()
    assert R.loops == before + 1 and R.i < 8   # wraps around and reloads the engine snapshot
    R.n = n0; assert c.post("/v1/replay/reset").json()["position"] == 0


def test_online_features_match_training_features():
    """Replaying the held-out period through the platform reproduces the training-time feature matrix."""
    import pandas as pd
    from app.pipeline import Platform
    from app.replay import Replay
    from app.engine import FEATURES
    P = Platform(db_path=Path(tempfile.mkdtemp()) / "p.db"); P.t1 = P.t2 = 1.5
    R = Replay.__new__(Replay); R.P = P; R.df = pd.read_parquet(P.art / "demo_events.parquet"); R.n = len(R.df); R.i = 0; R.speed = 1; R.running = False; R.loops = 0; R.stop = True; R.cs = -1; R.cols = None; R._pace = True
    X = np.load(P.art / "parity_X_test_head.npy"); ids = []
    while len(ids) < 400:
        j = R.i
        if R.df.is_scored.iloc[j] == 1: ids.append(str(R.df.txn_id.iloc[j]))
        R.step()
    bad = 0
    for n, tid in enumerate(ids):
        v = np.array(P.vals_cache[tid][0], dtype=np.float32); x = X[n]; ok = np.isclose(v, x, rtol=1e-3, atol=1e-3, equal_nan=True); bad += int(not ok.all())
    assert bad <= 2, f"{bad} of {len(ids)} rows differ"
