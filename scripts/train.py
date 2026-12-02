#!/usr/bin/env python3
"""
Train FraudLens end to end.

  python scripts/train.py --data ../fraudlens_dataset/fraudlens_transactions.parquet

Steps: replay the dataset in time order through the SAME FeatureEngine used at serving time -> feature matrix ->
remark-risk model (out-of-fold on train) -> LightGBM on train, early stopping on validation -> choose step-up/block
thresholds by expected cost on validation -> report on the untouched test period -> save artifacts
(model, engine snapshot at the start of the test period, demo events, metrics, score arrays for the Model Lab).
"""
import argparse, gzip, json, pickle, sys, time
from pathlib import Path
import numpy as np, pandas as pd, lightgbm as lgb

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.engine import FEATURES, NF, Reference, FeatureEngine, prepare, to_ts, save_snapshot
from app.metrics import average_precision, roc_auc, pr_curve, roc_curve_pts, threshold_stats, select_thresholds
from app.textmodels import RemarkModel, ScamScanner, save
from app.rules import RULES, evaluate_rules_batch

ap = argparse.ArgumentParser()
ap.add_argument("--data", required=True); ap.add_argument("--art", default=str(ROOT / "artifacts"))
ap.add_argument("--limit", type=int, default=0, help="debug: only first N rows"); ap.add_argument("--feedback", default="", help="optional csv txn_id,label overrides")
ap.add_argument("--rounds", type=int, default=1500); ap.add_argument("--lr", type=float, default=0.05); ap.add_argument("--leaves", type=int, default=96)
a = ap.parse_args(); ART = Path(a.art); T0 = time.time()
def log(m): print(f"[{time.time() - T0:7.1f}s] {m}", flush=True)

COLS = ["txn_id", "timestamp", "sender_user_id", "payee_id", "amount", "channel", "txn_type", "merchant_category", "device_id", "device_type", "os_version",
        "network_type", "login_method", "is_new_device", "device_age_days", "is_rooted_or_emulator", "remote_access_app_active", "vpn_or_proxy_flag",
        "failed_pin_attempts_last_10min", "sim_change_days_ago", "password_or_pin_reset_days_ago", "time_since_login_sec", "txn_city", "txn_lat", "txn_lon",
        "ip_geo_lat", "ip_geo_lon", "balance_before", "balance_after", "status", "remark", "payee_is_new_for_sender", "direction", "is_scored", "is_fraud",
        "fraud_scenario", "label_available_timestamp", "time_split", "gt_is_fraud", "gt_scenario_id", "sender_segment"]
df = pd.read_parquet(a.data, columns=COLS)
if a.limit: df = df.head(a.limit)
if a.feedback:
    fb = pd.read_csv(a.feedback); m = dict(zip(fb.txn_id, fb.label)); hit = df.txn_id.isin(m)
    df.loc[hit, "is_fraud"] = df.loc[hit, "txn_id"].map(m).astype("int8"); log(f"applied {int(hit.sum())} analyst label overrides")
n = len(df); log(f"loaded {n} rows")
ref = Reference(ART); eng = FeatureEngine(ref)
for c in ["remark", "txn_id"]: df[c] = df[c].astype(object)
scored = (df.is_scored.values == 1); split = df.time_split.astype(str).values
y_all = df.is_fraud.values.astype(np.int8)

# ---------------------------------------------------------------- remark risk (out-of-fold on train)
rem = df.remark.fillna("").astype(str).values
rr = np.zeros(n); has = np.array([bool(r.strip()) for r in rem]) & scored
tr_idx = np.where(has & (split == "train"))[0]; other = np.where(has & (split != "train"))[0]
rm = RemarkModel().fit(rem[tr_idx], y_all[tr_idx])
rr[tr_idx] = rm.oof(rem[tr_idx], y_all[tr_idx]); rr[other] = rm.risk_many(rem[other])
log(f"remark model: {len(tr_idx)} train remarks; train-OOF AP={average_precision(rr[tr_idx], y_all[tr_idx]):.3f}")

# ---------------------------------------------------------------- scheduled fraud reports (label delay respected)
mask = scored & (y_all == 1) & df.label_available_timestamp.notna().values
pend = sorted((to_ts(t), ref.pidx[p]) for t, p in zip(df.label_available_timestamp.values[mask], df.payee_id.astype(str).values[mask]))
eng.pending = pend; log(f"{len(pend)} scheduled payee reports")

# ---------------------------------------------------------------- replay
X = np.full((int(scored.sum()), NF), np.nan, dtype=np.float32); rowmap = -np.ones(n, dtype=np.int64); k = 0
snapshot_done = False; test_start = None
NAMES = ["timestamp", "sender_user_id", "payee_id", "amount", "channel", "txn_type", "merchant_category", "device_id", "device_type", "os_version", "network_type",
         "login_method", "is_new_device", "device_age_days", "is_rooted_or_emulator", "remote_access_app_active", "vpn_or_proxy_flag", "failed_pin_attempts_last_10min",
         "sim_change_days_ago", "password_or_pin_reset_days_ago", "time_since_login_sec", "txn_city", "txn_lat", "txn_lon", "ip_geo_lat", "ip_geo_lon", "balance_before",
         "balance_after", "status", "payee_is_new_for_sender", "direction"]
log("replaying events through the feature engine ...")
CHUNK = 50000
for s0 in range(0, n, CHUNK):
    sub = df.iloc[s0:s0 + CHUNK]
    cols = {c: (sub[c].astype(object).tolist() if sub[c].dtype.name == "category" else sub[c].tolist()) for c in NAMES}
    for j in range(len(sub)):
        i = s0 + j
        if not snapshot_done and split[i] == "test":
            save_snapshot(eng, ART / "engine_snapshot.pkl.gz"); snapshot_done = True; test_start = i; log(f"snapshot saved at row {i}")
        t = to_ts(cols["timestamp"][j]); eng.apply_reports(t)
        uid = cols["sender_user_id"][j]; u = ref.uidx[uid]
        if cols["direction"][j] == "credit":
            eng.credit(u, t, float(cols["amount"][j]), float(cols["balance_after"][j])); continue
        ev = dict(timestamp=cols["timestamp"][j], sender_user_id=uid, payee_id=cols["payee_id"][j], amount=cols["amount"][j], channel=cols["channel"][j],
                  txn_type=cols["txn_type"][j], merchant_category=cols["merchant_category"][j], device_id=cols["device_id"][j], device_type=cols["device_type"][j],
                  os_version=cols["os_version"][j], network_type=cols["network_type"][j], login_method=cols["login_method"][j], is_new_device=cols["is_new_device"][j],
                  device_age_days=cols["device_age_days"][j], is_rooted_or_emulator=cols["is_rooted_or_emulator"][j], remote_access_app_active=cols["remote_access_app_active"][j],
                  vpn_or_proxy_flag=cols["vpn_or_proxy_flag"][j], failed_pin_attempts_last_10min=cols["failed_pin_attempts_last_10min"][j],
                  sim_change_days_ago=cols["sim_change_days_ago"][j], password_or_pin_reset_days_ago=cols["password_or_pin_reset_days_ago"][j],
                  time_since_login_sec=cols["time_since_login_sec"][j], txn_city=cols["txn_city"][j], txn_lat=cols["txn_lat"][j], txn_lon=cols["txn_lon"][j],
                  ip_geo_lat=cols["ip_geo_lat"][j], ip_geo_lon=cols["ip_geo_lon"][j], balance_before=cols["balance_before"][j],
                  payee_saved_beneficiary=0 if cols["payee_is_new_for_sender"][j] == 1 else 1, remark=rem[i], _remark_risk=rr[i])
        prepare(ref, ev); X[k] = eng.compute(ev); rowmap[i] = k; k += 1; eng.observe(ev)
        if cols["status"][j] == "SUCCESS": eng.commit(ev, float(cols["balance_after"][j]))
    if (s0 // CHUNK) % 4 == 0 and s0: log(f"  replayed {s0}/{n}")
    del cols, sub
log(f"feature matrix {X.shape}")

# ---------------------------------------------------------------- dataset split
S = df[scored].reset_index(drop=True); sp = S.time_split.astype(str).values; y = S.is_fraud.values.astype(int); amt = S.amount.values.astype(float)
scen = S.fraud_scenario.astype(str).values; gt = S.gt_is_fraud.values.astype(int)
tr, va, te = sp == "train", sp == "val", sp == "test"
log(f"train {tr.sum()} (fraud {y[tr].sum()}) | val {va.sum()} ({y[va].sum()}) | test {te.sum()} ({y[te].sum()})")

# ---------------------------------------------------------------- LightGBM
params = dict(objective="binary", learning_rate=a.lr, num_leaves=a.leaves, min_child_samples=40, feature_fraction=0.8, bagging_fraction=0.8, bagging_freq=1,
              lambda_l2=2.0, max_bin=255, metric="average_precision", verbose=-1, num_threads=2, seed=7)
dtr = lgb.Dataset(X[tr], y[tr], feature_name=FEATURES, free_raw_data=False); dva = lgb.Dataset(X[va], y[va], reference=dtr)
booster = lgb.train(params, dtr, a.rounds, valid_sets=[dva], callbacks=[lgb.early_stopping(60, verbose=False), lgb.log_evaluation(100)])
log(f"best iteration {booster.best_iteration}; val AP={booster.best_score['valid_0']['average_precision']:.4f}")
booster.save_model(str(ART / "model.txt"), num_iteration=booster.best_iteration)
p_va = booster.predict(X[va], num_iteration=booster.best_iteration); p_te = booster.predict(X[te], num_iteration=booster.best_iteration)

# ---------------------------------------------------------------- thresholds (expected cost on validation) and test report
best = select_thresholds(p_va, y[va], amt[va]); t1, t2 = best["t1"], best["t2"]
log(f"thresholds from validation cost: step-up>={t1:.3f} block>={t2:.3f}")
st_val = threshold_stats(p_va, y[va], amt[va], t1, t2); st_te = threshold_stats(p_te, y[te], amt[te], t1, t2)
ap_te = average_precision(p_te, y[te]); auc_te = roc_auc(p_te, y[te])
# recall at 1% FPR on test
neg = np.sort(p_te[y[te] == 0]); thr1 = neg[int(0.99 * len(neg))]; rec1 = float(((p_te >= thr1) & (y[te] == 1)).sum() / max(y[te].sum(), 1))
scen_te = scen[te]; per_scen = {}
for sname in sorted(set(scen_te[y[te] == 1])):
    mk = (scen_te == sname) & (y[te] == 1)
    per_scen[sname] = dict(n=int(mk.sum()), flagged=float((p_te[mk] >= t1).mean()), blocked=float((p_te[mk] >= t2).mean()), recall_at_1pct_fpr=float((p_te[mk] >= thr1).mean()))
# true ground truth view (excludes label noise)
gt_te = gt[te]; ap_gt = average_precision(p_te, gt_te)
log(f"TEST: PR-AUC={ap_te:.4f} (vs ground truth {ap_gt:.4f}) ROC-AUC={auc_te:.4f} recall@1%FPR={rec1:.3f}")
log(f"TEST at thresholds: recall flagged={st_te['recall_flagged']:.3f} blocked={st_te['recall_blocked']:.3f} precision flagged={st_te['precision_flagged']:.3f} FPR={st_te['false_positive_rate']:.4f}")

# ---------------------------------------------------------------- rules audit on validation + test
Xdf = {f: X[:, j] for j, f in enumerate(FEATURES)}
rules_info = []
for r in RULES:
    hit = evaluate_rules_batch(r, {f: v[te] for f, v in Xdf.items()})
    rules_info.append(dict(id=r["id"], name=r["name"], min_action=r["min_action"], hits=int(hit.sum()), precision=float(y[te][hit].mean()) if hit.sum() else None,
                           fraud_share_caught=float(y[te][hit].sum() / max(y[te].sum(), 1))))
log("rules: " + json.dumps(rules_info))

# ---------------------------------------------------------------- importance, drift baselines, curves
gain = booster.feature_importance("gain"); imp = sorted([(f, float(g)) for f, g in zip(FEATURES, gain)], key=lambda x: -x[1]); tot = sum(g for _, g in imp) or 1
DRIFT = ["amount", "amount_zscore", "amount_to_balance_ratio", "sender_txn_count_1h", "sender_amount_sum_24h", "payee_age_days", "device_age_days", "minutes_since_last_txn",
         "distance_from_home_km", "ip_geo_distance_km", "payee_inbound_unique_senders_24h", "time_since_login", "hour", "sim_days", "pin_days"]
drift = {}
for f in DRIFT:
    v = Xdf[f][tr]; v = v[~np.isnan(v)]; edges = np.unique(np.quantile(v, np.linspace(0, 1, 11)))
    cnt = np.histogram(np.clip(v, edges[0], edges[-1]), bins=edges)[0]; drift[f] = dict(edges=edges.tolist(), p=(cnt / cnt.sum()).tolist())
sq = np.quantile(p_va, np.linspace(0, 1, 11)); sq = np.unique(sq); cnt = np.histogram(np.clip(p_va, sq[0], sq[-1]), bins=sq)[0]
drift["__score__"] = dict(edges=sq.tolist(), p=(cnt / cnt.sum()).tolist())
pr_p, pr_r, _ = pr_curve(p_te, y[te]); fp, tp = roc_curve_pts(p_te, y[te])
scen_names = ["none"] + sorted(set(scen) - {"none"}); sc_code = np.array([scen_names.index(s) for s in scen], dtype=np.int8)
vt = va | te
np.savez_compressed(ART / "scores.npz", score=np.concatenate([p_va, p_te]).astype(np.float32), y=np.concatenate([y[va], y[te]]).astype(np.int8),
                    amt=np.concatenate([amt[va], amt[te]]).astype(np.float32), scen=np.concatenate([sc_code[va], sc_code[te]]),
                    split=np.concatenate([np.ones(va.sum(), np.int8), 2 * np.ones(te.sum(), np.int8)]), scen_names=np.array(scen_names))
save(rm, ART / "remark_model.pkl")
np.save(ART / "parity_X_test_head.npy", X[te][:3000])

# ---------------------------------------------------------------- scam message scanner
tc = pd.read_csv(ART / "text_corpus.csv"); scn = ScamScanner().fit(tc[tc.split == "train"].text.values, tc[tc.split == "train"].is_scam.values)
tt = tc[tc.split == "test"]; ps = scn.predict_many(tt.text.values); yy = tt.is_scam.values
acc = float(((ps >= .5) == yy).mean()); hn = tt[tt.is_hard_negative == 1]; hn_fp = float((scn.predict_many(hn.text.values) >= .5).mean())
tp_ = ((ps >= .5) & (yy == 1)).sum(); prec = tp_ / max((ps >= .5).sum(), 1); rcl = tp_ / max(yy.sum(), 1)
scanner_metrics = dict(test_accuracy=acc, precision=float(prec), recall=float(rcl), f1=float(2 * prec * rcl / max(prec + rcl, 1e-9)), hard_negative_false_positive_rate=hn_fp, n_test=int(len(tt)))
save(scn, ART / "scam_scanner.pkl"); log(f"scanner: {scanner_metrics}")

# ---------------------------------------------------------------- demo events (held-out test period) for the live replay
te_rows = np.where(split == "test")[0]
demo = df.iloc[te_rows][["txn_id", "timestamp", "sender_user_id", "payee_id", "amount", "channel", "txn_type", "merchant_category", "device_id", "device_type", "os_version",
        "network_type", "login_method", "is_new_device", "device_age_days", "is_rooted_or_emulator", "remote_access_app_active", "vpn_or_proxy_flag",
        "failed_pin_attempts_last_10min", "sim_change_days_ago", "password_or_pin_reset_days_ago", "time_since_login_sec", "txn_city", "txn_lat", "txn_lon",
        "ip_geo_lat", "ip_geo_lon", "balance_before", "balance_after", "status", "remark", "payee_is_new_for_sender", "direction", "is_scored",
        "is_fraud", "fraud_scenario", "gt_is_fraud"]].copy()
for c in demo.columns:
    if demo[c].dtype.name == "category": demo[c] = demo[c].astype(str)
demo.to_parquet(ART / "demo_events.parquet", compression="zstd", index=False)

metrics = dict(
    model_version="fraudlens-lgbm-v1", trained_rows=int(n), features=FEATURES, best_iteration=int(booster.best_iteration), params={k: v for k, v in params.items() if k != "num_threads"},
    splits=dict(train=int(tr.sum()), val=int(va.sum()), test=int(te.sum()), train_fraud=int(y[tr].sum()), val_fraud=int(y[va].sum()), test_fraud=int(y[te].sum())),
    thresholds=dict(step_up=t1, block=t2), validation=st_val, test=st_te,
    test_pr_auc=ap_te, test_roc_auc=auc_te, test_pr_auc_vs_ground_truth=ap_gt, test_recall_at_1pct_fpr=rec1, per_scenario=per_scen,
    rules=rules_info, importance=[dict(feature=f, share=g / tot) for f, g in imp], drift=drift, scanner=scanner_metrics, score_scenarios=scen_names,
    pr_curve=dict(precision=pr_p.tolist(), recall=pr_r.tolist()), roc_curve=dict(fpr=fp.tolist(), tpr=tp.tolist()),
    dataset=dict(rows=int(n), scored=int(scored.sum()), fraud_rate=float(y.mean()), period=[str(df.timestamp.min()), str(df.timestamp.max())]))
(ART / "metrics.json").write_text(json.dumps(metrics))
json.dump(dict(step_up=t1, block=t2), open(ART / "thresholds.json", "w"))
log("DONE. artifacts written to " + str(ART))
