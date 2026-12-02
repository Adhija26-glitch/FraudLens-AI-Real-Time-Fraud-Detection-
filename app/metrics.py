"""Evaluation helpers shared by training and the live Model Lab (numpy only)."""
import numpy as np
from .config import COST


def pr_curve(score, y, n=150):
    o = np.argsort(-score, kind="stable"); ys = y[o]
    tp = np.cumsum(ys); fp = np.cumsum(1 - ys); P = max(ys.sum(), 1)
    prec = tp / np.maximum(tp + fp, 1); rec = tp / P
    idx = np.unique(np.linspace(0, len(o) - 1, n).astype(int))
    return prec[idx], rec[idx], score[o][idx]


def average_precision(score, y):
    o = np.argsort(-score, kind="stable"); ys = y[o]
    tp = np.cumsum(ys); prec = tp / np.arange(1, len(ys) + 1)
    return float((prec * ys).sum() / max(ys.sum(), 1))


def roc_auc(score, y):
    o = np.argsort(score, kind="stable"); ranks = np.empty(len(o)); ranks[o] = np.arange(1, len(o) + 1)
    # average ranks for ties
    s = score[o]; i = 0; n = len(s)
    while i < n:
        j = i
        while j + 1 < n and s[j + 1] == s[i]: j += 1
        if j > i: ranks[o[i:j + 1]] = (i + j) / 2 + 1
        i = j + 1
    p = y.sum(); q = len(y) - p
    return float((ranks[y == 1].sum() - p * (p + 1) / 2) / max(p * q, 1))


def roc_curve_pts(score, y, n=150):
    o = np.argsort(-score, kind="stable"); ys = y[o]
    tpr = np.cumsum(ys) / max(ys.sum(), 1); fpr = np.cumsum(1 - ys) / max((1 - ys).sum(), 1)
    idx = np.unique(np.linspace(0, len(o) - 1, n).astype(int)); return fpr[idx], tpr[idx]


def threshold_stats(score, y, amt, t1, t2, cost=None):
    """Confusion + money outcome for a (step-up, block) threshold pair."""
    c = dict(COST); c.update(cost or {})
    block = score >= t2; step = (score >= t1) & ~block; allow = ~(block | step)
    f = y == 1; g = ~f
    nf = int(f.sum()); ng = int(g.sum())
    fraud_amt = float(amt[f].sum())
    prevented = float(amt[f & block].sum() + c["step_up_catch"] * amt[f & step].sum())
    missed = float(amt[f & allow].sum() + (1 - c["step_up_catch"]) * amt[f & step].sum())
    cost_total = (
        (amt[f & allow] + c["fn_handling"]).sum()
        + (c["step_up"] + (1 - c["step_up_catch"]) * amt[f & step]).sum() * 0 + (c["step_up"] * (f & step).sum() + (1 - c["step_up_catch"]) * amt[f & step].sum())
        + c["block_handling"] * (f & block).sum()
        + c["step_up"] * (g & step).sum() + c["step_up_abandon"] * c["step_up_abandon_value"] * (g & step).sum()
        + (c["fp_block"] + 0.01 * amt[g & block]).sum())
    flagged = int((~allow).sum())
    return dict(
        t1=float(t1), t2=float(t2), n=int(len(y)), frauds=nf, flagged=flagged, blocked=int(block.sum()), stepped_up=int(step.sum()),
        fraud_caught_any=int((f & ~allow).sum()), fraud_blocked=int((f & block).sum()), fraud_stepped=int((f & step).sum()),
        recall_flagged=float((f & ~allow).sum() / max(nf, 1)), recall_blocked=float((f & block).sum() / max(nf, 1)),
        precision_flagged=float((f & ~allow).sum() / max(flagged, 1)), precision_blocked=float((f & block).sum() / max(block.sum(), 1)),
        false_positive_rate=float((g & ~allow).sum() / max(ng, 1)), genuine_blocked=int((g & block).sum()), genuine_stepped=int((g & step).sum()),
        fraud_amount_total=fraud_amt, fraud_amount_prevented=prevented, fraud_amount_missed=missed,
        net_cost=float(cost_total), cost_per_1000=float(cost_total / max(len(y), 1) * 1000), baseline_cost=float((amt[f] + c["fn_handling"]).sum()))


def select_thresholds(score, y, amt, cost=None, grid=None):
    grid = grid if grid is not None else np.unique(np.concatenate([[0.005], np.arange(0.01, 0.10, 0.01), np.arange(0.10, 0.50, 0.025), np.arange(0.50, 1.0, 0.05)]))
    best = None
    for i, t1 in enumerate(grid):
        for t2 in grid[i:]:
            s = threshold_stats(score, y, amt, t1, t2, cost)
            if best is None or s["net_cost"] < best["net_cost"]: best = s
    return best
