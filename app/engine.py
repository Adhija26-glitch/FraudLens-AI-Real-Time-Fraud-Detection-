"""
Reference data + online feature engine.

The SAME FeatureEngine code is used (a) to build the training matrix by replaying the dataset in time order
and (b) at serving time, so there is no training/serving skew. State is past-only: compute() reads state,
observe()/commit() write it afterwards.
"""
import datetime as dt
import gzip, math, pickle
from collections import deque
import numpy as np
import pandas as pd

from .config import ART

EPOCH = dt.datetime(1970, 1, 1)
CHANNELS = {"UPI": 0, "CARD": 1, "NET_BANKING": 2, "WALLET": 3}
TXN_TYPES = {"PAY": 0, "TRANSFER": 1, "BILL_PAY": 2, "RECHARGE": 3, "COLLECT_APPROVAL": 4}
PTYPES = {"merchant": 0, "person_internal": 1, "person_external": 2}
DEVICES = {"ANDROID": 0, "IOS": 1}
NETS = {"WIFI": 0, "4G": 1, "5G": 2}
LOGINS = {"BIOMETRIC": 0, "PIN": 1, "PASSWORD_OTP": 2}
SEGMENTS = {"student": 0, "salaried": 1, "business": 2, "senior": 3, "homemaker": 4}
KYC = {"min": 0, "full": 1}
SEEN_MULT = 10_000_000

FEATURES = [
    "amount", "channel_c", "txn_type_c", "category_c", "payee_type_c", "payee_verified", "payee_internal", "payee_age_days",
    "device_type_c", "os_major", "network_c", "login_c", "hour", "day_of_week", "is_weekend", "is_night", "hour_dev",
    "segment_c", "kyc_c", "sender_age_days", "failed_pin", "sim_days", "pin_days", "rooted", "remote", "vpn",
    "time_since_login", "is_new_device", "device_age_days", "balance_before", "amount_to_balance_ratio",
    "distance_from_home_km", "ip_geo_distance_km", "amount_vs_income",
    "amount_zscore", "amount_to_avg_ratio", "sender_txn_count_1min", "sender_txn_count_10min", "sender_txn_count_1h",
    "sender_txn_count_24h", "sender_amount_sum_1h", "sender_amount_sum_24h", "sender_distinct_payees_1h",
    "device_txn_count_1h", "device_distinct_accounts_24h", "payee_inbound_txn_count_1h", "payee_inbound_txn_count_24h",
    "payee_inbound_unique_senders_1h", "payee_inbound_unique_senders_24h", "payee_times_reported_before",
    "payee_is_new_for_sender", "minutes_since_last_txn", "distance_from_last_txn_km", "implied_speed_kmph",
    "minutes_since_last_credit", "remark_risk", "has_remark",
]
NF = len(FEATURES)
NAN = float("nan")


def to_ts(x):
    """datetime / pandas Timestamp / ISO string / epoch float -> naive-UTC epoch seconds (float)."""
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, np.datetime64):
        return float(x.astype("datetime64[ns]").astype("int64")) / 1e9
    if isinstance(x, str):
        x = pd.Timestamp(x)
    if isinstance(x, pd.Timestamp):
        x = x.to_pydatetime()
    if x.tzinfo is not None:
        x = x.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return (x - EPOCH).total_seconds()


def ts_to_dt(t):
    return EPOCH + dt.timedelta(seconds=float(t))


def hav(la1, lo1, la2, lo2):
    p = math.pi / 180
    a = math.sin((la2 - la1) * p / 2) ** 2 + math.cos(la1 * p) * math.cos(la2 * p) * math.sin((lo2 - lo1) * p / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(min(1.0, a)))


def os_major(s):
    try:
        return float(str(s).split()[-1])
    except Exception:
        return NAN


class Reference:
    """Users, payees, cities, categories (loaded from artifacts/*.csv)."""

    def __init__(self, art=ART):
        cities = pd.read_csv(art / "ref_cities.csv")
        self.city_names = cities.city.tolist(); self.city_idx = {c: i for i, c in enumerate(self.city_names)}
        self.city_lat = cities.lat.tolist(); self.city_lon = cities.lon.tolist(); self.city_state = cities.state.tolist()
        cats = pd.read_csv(art / "ref_categories.csv")
        self.categories = cats.category.tolist() + ["INCOME"]; self.cat_idx = {c: i for i, c in enumerate(self.categories)}
        u = pd.read_csv(art / "users.csv")
        self.users = u
        self.user_ids = u.user_id.tolist(); self.uidx = {x: i for i, x in enumerate(self.user_ids)}
        self.u_seg = u.segment.map(SEGMENTS).tolist(); self.u_kyc = u.kyc_level.map(KYC).tolist()
        self.u_age0 = u.account_age_days_at_start.astype(float).tolist()
        self.u_home = [self.city_idx[c] for c in u.home_city]
        self.u_bmean = u.baseline_avg_txn_amount.astype(float).tolist(); self.u_bstd = u.baseline_std_txn_amount.astype(float).tolist()
        self.u_center = u.typical_hour_center.astype(float).tolist(); self.u_income = u.estimated_monthly_income.astype(float).tolist()
        self.u_mule = u.gt_is_mule_account.tolist(); self.u_ring = u.gt_ring_id.astype(int).tolist()
        self.u_device = u.primary_device_id.tolist(); self.u_segname = u.segment.tolist()
        p = pd.read_csv(art / "payees.csv").fillna("")
        self.payee_ids = p.payee_id.tolist(); self.pidx = {x: i for i, x in enumerate(self.payee_ids)}
        self.p_type = p.payee_type.map(PTYPES).tolist(); self.p_name = p.payee_name.tolist()
        self.p_cat = [self.cat_idx.get(c, self.cat_idx["P2P_TRANSFER"]) if c else self.cat_idx["P2P_TRANSFER"] for c in p.category]
        self.p_age0 = p.base_account_age_days.astype(float).tolist(); self.p_ver = p.is_verified_merchant.astype(int).tolist()
        self.p_mule = p.gt_is_mule_account.tolist(); self.p_ring = p.gt_ring_id.astype(int).tolist()
        self.p_city = p.city.tolist()
        self.p_user = [-1] * len(p)
        for i, pid in enumerate(self.payee_ids):
            if pid.startswith("PV"):
                self.p_user[i] = int(pid[2:])  # PV000123 -> user index 123 (same ordering as users.csv)
        self.dynamic = 0

    def register_payee(self, pid, ptype="person_external", age=60.0, verified=0, name="", cat="P2P_TRANSFER"):
        if pid in self.pidx:
            return self.pidx[pid]
        i = len(self.payee_ids)
        self.payee_ids.append(pid); self.pidx[pid] = i; self.p_type.append(PTYPES[ptype]); self.p_name.append(name)
        self.p_cat.append(self.cat_idx.get(cat, 0)); self.p_age0.append(float(age)); self.p_ver.append(int(verified))
        self.p_mule.append(False); self.p_ring.append(-1); self.p_user.append(-1); self.p_city.append("ONLINE")
        self.dynamic += 1
        return i


class FeatureEngine:
    def __init__(self, ref: Reference):
        self.ref = ref
        nu = len(ref.user_ids)
        self.S = {}      # sender -> deque[(t, amount, payee)]
        self.D = {}      # device -> deque[(t, sender)]
        self.P = {}      # payee  -> deque[(t, sender)]
        self.seen = set()
        self.ns = np.zeros(nu); self.sm = np.zeros(nu); self.sq = np.zeros(nu)
        self.last_t = {}; self.last_city = {}; self.lastc = {}; self.bal = {}
        self.reports = {}
        self.pending = []        # sorted list of (avail_ts, payee_idx)
        self.pend_i = 0
        self.clock = 0.0

    # ---------------------------------------------------------------- reports (label feedback)
    def apply_reports(self, t):
        pe, i, rep = self.pending, self.pend_i, self.reports
        n = len(pe)
        while i < n and pe[i][0] <= t:
            p = pe[i][1]; rep[p] = rep.get(p, 0) + 1; i += 1
        self.pend_i = i

    def report_payee(self, p):
        self.reports[p] = self.reports.get(p, 0) + 1

    # ---------------------------------------------------------------- features (read-only)
    def compute(self, ev):
        ref = self.ref
        t = ev["_t"]; u = ev["_u"]; p = ev["_p"]; amt = float(ev["amount"])
        c1 = c10 = c1h = c24 = 0; s1h = s24 = 0.0; dps = set()
        h = self.S.get(u)
        if h:
            for ht, ha, hp in h:
                d = t - ht
                if d <= 86400:
                    c24 += 1; s24 += ha
                    if d <= 3600:
                        c1h += 1; s1h += ha; dps.add(hp)
                        if d <= 600:
                            c10 += 1
                            if d <= 60: c1 += 1
        dn1 = 0; dacc = set(); dq = self.D.get(ev["device_id"])
        if dq:
            for ht, hs in dq:
                d = t - ht
                if d <= 86400:
                    dacc.add(hs)
                    if d <= 3600: dn1 += 1
        pn1 = pn24 = 0; pu1 = set(); pu24 = set(); pq = self.P.get(p)
        if pq:
            for ht, hs in pq:
                d = t - ht
                if d <= 86400:
                    pn24 += 1; pu24.add(hs)
                    if d <= 3600: pn1 += 1; pu1.add(hs)
        K = 5.0; pm = ref.u_bmean[u]; ps = ref.u_bstd[u]; n = self.ns[u]
        mean = (self.sm[u] + K * pm) / (n + K)
        sec = (self.sq[u] + K * (ps * ps + pm * pm)) / (n + K)
        std = math.sqrt(max(sec - mean * mean, 1.0))
        lt = self.last_t.get(u)
        if lt is None:
            mins = NAN; dist_last = NAN; speed = NAN
        else:
            dtt = t - lt; mins = dtt / 60.0
            lc = self.last_city.get(u, ev["_city"])
            dist_last = 0.0 if lc == ev["_city"] else hav(ref.city_lat[lc], ref.city_lon[lc], ref.city_lat[ev["_city"]], ref.city_lon[ev["_city"]])
            speed = min(dist_last / max(dtt / 3600.0, 1 / 120), 5000.0)
        lcr = self.lastc.get(u)
        since_credit = NAN if lcr is None else (t - lcr) / 60.0
        dtm = ev["_dt"]
        hr = ev.get("_hour_override")
        if hr is None: hr = dtm.hour + dtm.minute / 60 + dtm.second / 3600
        dow = dtm.weekday()
        home = ref.u_home[u]; city = ev["_city"]
        dist_home = 0.0 if home == city else hav(ref.city_lat[home], ref.city_lon[home], ref.city_lat[city], ref.city_lon[city])
        ipd = hav(ev["_lat"], ev["_lon"], ev["_ilat"], ev["_ilon"])
        hd = abs(hr - ref.u_center[u]); hd = min(hd, 24 - hd)
        bal = float(ev["balance_before"]); days = t / 86400.0
        new_payee = 0
        if (u * SEEN_MULT + p) not in self.seen and not ev.get("payee_saved_beneficiary", 0):
            new_payee = 1
        pt = ref.p_type[p]
        remark = ev.get("remark") or ""
        return [
            amt, CHANNELS.get(ev.get("channel", "UPI"), 0), TXN_TYPES.get(ev.get("txn_type", "TRANSFER"), 1), ev["_cat"], pt,
            ref.p_ver[p] if pt == 0 else -1, 1 if pt == 1 else 0, ref.p_age0[p] + days,
            DEVICES.get(ev.get("device_type", "ANDROID"), 0), os_major(ev.get("os_version", "Android 12")),
            NETS.get(ev.get("network_type", "4G"), 1), LOGINS.get(ev.get("login_method", "PIN"), 1), hr, dow, 1 if dow >= 5 else 0,
            1 if hr < 6 else 0, hd, ref.u_seg[u], ref.u_kyc[u], ref.u_age0[u] + days,
            float(ev.get("failed_pin_attempts_last_10min", 0)), float(ev.get("sim_change_days_ago", 400.0)),
            float(ev.get("password_or_pin_reset_days_ago", 200.0)), float(ev.get("is_rooted_or_emulator", 0)),
            float(ev.get("remote_access_app_active", 0)), float(ev.get("vpn_or_proxy_flag", 0)),
            float(ev.get("time_since_login_sec", 45.0)), float(ev.get("is_new_device", 0)), float(ev.get("device_age_days", 365.0)),
            bal, (amt / bal if bal > 0 else NAN), dist_home, ipd, amt / max(ref.u_income[u], 1.0),
            (amt - mean) / std, amt / max(mean, 1.0), c1, c10, c1h, c24, s1h, s24, len(dps),
            dn1, len(dacc), pn1, pn24, len(pu1), len(pu24), self.reports.get(p, 0), new_payee,
            mins, dist_last, speed, since_credit, float(ev.get("_remark_risk", 0.0)), 1.0 if remark.strip() else 0.0,
        ]

    # ---------------------------------------------------------------- state updates
    def observe(self, ev):
        """Record the attempt in the sliding windows (called for every scored debit)."""
        t = ev["_t"]; u = ev["_u"]; p = ev["_p"]; lim = t - 86400
        h = self.S.get(u)
        if h is None: h = self.S[u] = deque()
        h.append((t, float(ev["amount"]), p))
        while h and h[0][0] < lim: h.popleft()
        d = self.D.get(ev["device_id"])
        if d is None: d = self.D[ev["device_id"]] = deque()
        d.append((t, u))
        while d and d[0][0] < lim: d.popleft()
        q = self.P.get(p)
        if q is None: q = self.P[p] = deque()
        q.append((t, u))
        while q and q[0][0] < lim: q.popleft()
        self.seen.add(u * SEEN_MULT + p)
        self.last_t[u] = t; self.last_city[u] = ev["_city"]
        if t > self.clock: self.clock = t

    def commit(self, ev, balance_after=None):
        """Money actually moved (payment executed successfully)."""
        u = ev["_u"]; amt = float(ev["amount"])
        self.ns[u] += 1; self.sm[u] += amt; self.sq[u] += amt * amt
        b = float(ev["balance_before"])
        self.bal[u] = balance_after if balance_after is not None else max(b - amt, 0.0)
        pu = self.ref.p_user[ev["_p"]]
        if pu >= 0:
            self.lastc[pu] = ev["_t"]; self.bal[pu] = self.bal.get(pu, 0.0) + amt

    def credit(self, u, t, amount, balance_after=None):
        self.lastc[u] = t
        self.bal[u] = balance_after if balance_after is not None else self.bal.get(u, 0.0) + amount
        if t > self.clock: self.clock = t

    # ---------------------------------------------------------------- snapshot
    def export_state(self):
        lim = self.clock - 86400
        return dict(
            S={k: [x for x in v if x[0] >= lim] for k, v in self.S.items() if v and v[-1][0] >= lim},
            D={k: [x for x in v if x[0] >= lim] for k, v in self.D.items() if v and v[-1][0] >= lim},
            P={k: [x for x in v if x[0] >= lim] for k, v in self.P.items() if v and v[-1][0] >= lim},
            seen=np.fromiter(self.seen, dtype=np.int64, count=len(self.seen)), ns=self.ns, sm=self.sm, sq=self.sq,
            last_t=self.last_t, last_city=self.last_city, lastc=self.lastc, bal=self.bal, reports=self.reports,
            pending=self.pending[self.pend_i:], clock=self.clock)

    def import_state(self, s):
        self.S = {k: deque(v) for k, v in s["S"].items()}; self.D = {k: deque(v) for k, v in s["D"].items()}
        self.P = {k: deque(v) for k, v in s["P"].items()}
        self.seen = set(s["seen"].tolist()); self.ns = s["ns"].copy(); self.sm = s["sm"].copy(); self.sq = s["sq"].copy()
        self.last_t = dict(s["last_t"]); self.last_city = dict(s["last_city"]); self.lastc = dict(s["lastc"]); self.bal = dict(s["bal"])
        self.reports = dict(s["reports"]); self.pending = list(s["pending"]); self.pend_i = 0; self.clock = s["clock"]


def save_snapshot(engine, path):
    with gzip.open(path, "wb", compresslevel=6) as f:
        pickle.dump(engine.export_state(), f, protocol=4)


def load_snapshot(path):
    with gzip.open(path, "rb") as f:
        return pickle.load(f)


def prepare(ref: Reference, ev: dict) -> dict:
    """Add the internal (_x) fields the engine needs. Mutates and returns ev. Raises KeyError for unknown sender."""
    ev["_t"] = to_ts(ev["timestamp"]); ev["_dt"] = ts_to_dt(ev["_t"])
    ev["_u"] = ref.uidx[ev["sender_user_id"]]
    ev["_p"] = ref.pidx[ev["payee_id"]]
    cat = ev.get("merchant_category")
    ev["_cat"] = ref.cat_idx[cat] if cat in ref.cat_idx else ref.p_cat[ev["_p"]]
    c = ev.get("txn_city"); ci = ref.city_idx.get(c, ref.u_home[ev["_u"]]); ev["_city"] = ci
    lat = ev.get("txn_lat"); lon = ev.get("txn_lon")
    ev["_lat"] = float(lat) if lat is not None and lat == lat else ref.city_lat[ci]
    ev["_lon"] = float(lon) if lon is not None and lon == lon else ref.city_lon[ci]
    ilat = ev.get("ip_geo_lat"); ilon = ev.get("ip_geo_lon")
    ev["_ilat"] = float(ilat) if ilat is not None and ilat == ilat else ev["_lat"]
    ev["_ilon"] = float(ilon) if ilon is not None and ilon == ilon else ev["_lon"]
    return ev
