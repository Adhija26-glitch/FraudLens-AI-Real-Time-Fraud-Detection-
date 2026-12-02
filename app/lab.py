"""Attack Lab: generates fresh, never-seen fraud episodes (same attacker recipes as the simulator) and pushes them live
through the real scoring pipeline, so you can see detection, explanations and cases in real time."""
import math, random
from .engine import hav, ts_to_dt

SCENARIOS = {
    "account_takeover": dict(name="Account takeover", icon="🔓", desc="Attacker logs in from a new device after SIM swap / PIN reset, fails PIN a few times, then drains the account."),
    "app_scam": dict(name="Scam payment (APP)", icon="📞", desc="Customer is coached by a fake bank/police caller (screen-share) and pays a first-time payee."),
    "mule_ring": dict(name="Mule ring", icon="🕸️", desc="Several victims pay collector accounts that forward the money within minutes."),
    "velocity_burst": dict(name="Velocity burst", icon="⚡", desc="Rapid-fire small payments to many payees in a few minutes."),
    "card_testing": dict(name="Card testing", icon="💳", desc="Tiny card payments from a foreign device to test a stolen card, then one big purchase."),
    "impossible_travel": dict(name="Impossible travel", icon="✈️", desc="A normal payment, then another from a city 500+ km away minutes later."),
    "collect_request": dict(name="Collect-request scam", icon="📩", desc="Customer is tricked into approving a collect request disguised as a refund or prize."),
}
SCAM_REMARKS = ["kyc update fee", "refund processing charge", "lottery claim fee", "customs clearance", "safe account transfer", "verification amount", "job registration fee", "account unfreeze charge"]
BENIGN = ["thanks", "payment", "bill", "gift", "for you", "order", "help", "ok"]


class Lab:
    def __init__(self, plat):
        self.P = plat; ref = plat.ref; self.rnd = random.Random()
        n = len(ref.payee_ids)
        self.mules = [i for i in range(n) if ref.p_mule[i]]
        self.ext = [i for i in range(n) if ref.payee_ids[i].startswith("PX")]
        self.fake = [i for i in range(n) if ref.p_type[i] == 0 and ref.p_ver[i] == 0 and ref.p_age0[i] < 40]
        self.merch = [i for i in range(n) if ref.p_type[i] == 0 and ref.p_ver[i] == 1 and ref.p_city[i] == "ONLINE"]
        self.users = [i for i in range(len(ref.user_ids)) if not ref.u_mule[i]]
        self.rings = {}
        for i, r in enumerate(ref.u_ring):
            if r >= 0: self.rings.setdefault(r, []).append(i)
        self.login = ref.users.preferred_login_method.tolist()

    # ------------------------------------------------------------------ helpers
    def _base(self, u, t, device=None):
        r, R = self.P.ref, self.rnd; c = r.u_home[u]
        return dict(sender_user_id=r.user_ids[u], timestamp=ts_to_dt(t), device_id=device or r.u_device[u], device_type="ANDROID", os_version=f"Android {R.randint(10, 14)}",
                    network_type=R.choice(["WIFI", "4G", "5G"]), login_method=self.login[u], is_new_device=0, device_age_days=float(R.randint(30, 900)), is_rooted_or_emulator=0,
                    remote_access_app_active=0, vpn_or_proxy_flag=0, failed_pin_attempts_last_10min=0, sim_change_days_ago=float(R.randint(30, 1500)),
                    password_or_pin_reset_days_ago=float(R.randint(20, 700)), time_since_login_sec=max(3.0, R.lognormvariate(math.log(45), .9)), txn_city=r.city_names[c],
                    txn_lat=r.city_lat[c] + R.gauss(0, .04), txn_lon=r.city_lon[c] + R.gauss(0, .04), ip_geo_lat=r.city_lat[c] + R.gauss(0, .08), ip_geo_lon=r.city_lon[c] + R.gauss(0, .08),
                    channel="UPI", txn_type="TRANSFER", payee_saved_beneficiary=0, remark="")

    def _at_city(self, ev, c, vpn=False):
        r, R = self.P.ref, self.rnd
        ev.update(txn_city=r.city_names[c], txn_lat=r.city_lat[c] + R.gauss(0, .04), txn_lon=r.city_lon[c] + R.gauss(0, .04))
        ic = R.randrange(len(r.city_names)) if vpn else c
        ev.update(ip_geo_lat=r.city_lat[ic] + R.gauss(0, .08), ip_geo_lon=r.city_lon[ic] + R.gauss(0, .08))

    def _far_city(self, u, min_km=500):
        r = self.P.ref; h = r.u_home[u]
        far = [c for c in range(len(r.city_names)) if hav(r.city_lat[h], r.city_lon[h], r.city_lat[c], r.city_lon[c]) > min_km]
        return self.rnd.choice(far)

    def _scam_amount(self, u):
        b = max(self.P.ref.u_bmean[u], 150.0); x = self.rnd.random(); R = self.rnd
        a = b * R.uniform(4, 25) if x < .25 else b * R.uniform(1.3, 3.5) if x < .55 else b * R.uniform(.4, 1.6)
        return float(round(min(max(a, 500), 100000) / 10) * 10)

    def _scam_payee(self):
        x = self.rnd.random(); ids = self.P.ref.payee_ids; R = self.rnd
        if x < .35: return ids[R.choice(self.ext)]
        if x < .60: return ids[R.choice(self.mules)]
        if x < .85: return f"PV{R.choice(self.users):06d}"
        return ids[R.choice(self.fake)]

    def _bal(self, u, amt):
        return max(self.P.balance_of(u), amt * self.rnd.uniform(1.05, 3.0))

    # ------------------------------------------------------------------ scenarios -> list of (offset_s, label, event, truth)
    def build(self, kind):
        R, P, ref = self.rnd, self.P, self.P.ref; t0 = P.sim_clock() + 30; steps = []
        if kind == "account_takeover":
            u = R.choice(self.users); trusted = R.random() < .40; nf = R.choices(range(6), [.30, .15, .20, .15, .10, .10])[0]
            if trusted and R.random() < .7: nf = 0
            swap, rst = R.random() < .30, R.random() < .30; far = R.random() > .35; nm = R.choices([1, 2, 3], [.6, .25, .15])[0]
            mode = R.random(); bal_est = ref.u_income[u] / 1.2 * R.uniform(.4, 2); dev = f"DVLAB{R.randint(10**6, 10**7 - 1)}"
            city = self._far_city(u, 200) if far else ref.u_home[u]; t = t0
            for i in range(nf + nm):
                main = i >= nf; e = self._base(u, t)
                if not trusted:
                    e.update(device_id=dev, is_new_device=1, device_age_days=0.0, is_rooted_or_emulator=int(R.random() < .25), remote_access_app_active=int(R.random() < .10),
                             vpn_or_proxy_flag=int(R.random() < .35), login_method="PASSWORD_OTP" if R.random() < .8 else e["login_method"], time_since_login_sec=R.uniform(3, 40),
                             device_type=R.choice(["ANDROID", "IOS"]), channel="UPI" if R.random() < .85 else "NET_BANKING")
                    self._at_city(e, city, vpn=bool(e["vpn_or_proxy_flag"]))
                else: e["remote_access_app_active"] = int(R.random() < .3)
                if swap: e["sim_change_days_ago"] = R.uniform(.01, 2)
                if rst: e["password_or_pin_reset_days_ago"] = R.uniform(.01, 2)
                if mode < .25: a = bal_est * R.uniform(.4, .95)
                elif mode < .50: a = max(ref.u_bmean[u], 200) * R.uniform(2, 8)
                else: a = max(ref.u_bmean[u], 200) * R.uniform(.8, 2.0)
                a = float(round(min(max(a, 200), 100000) / 10) * 10)
                e.update(amount=a, payee_id=ref.payee_ids[R.choice(self.mules)] if R.random() < .55 else ref.payee_ids[R.choice(self.ext)], balance_before=self._bal(u, a),
                         failed_pin_attempts_last_10min=nf if main else i + 1, status="SUCCESS" if main else "FAILED_WRONG_PIN")
                if nf == 0: e["failed_pin_attempts_last_10min"] = 0
                steps.append((t - t0, f"Attacker attempt {i + 1}" + (" (wrong PIN)" if not main else " (transfer out)"), e, 1)); t += R.uniform(15, 90) if not main else R.uniform(60, 600)
        elif kind == "app_scam":
            u = R.choice(self.users); rem = R.random() < .30; t = t0
            for i in range(R.choices([1, 2, 3], [.7, .2, .1])[0]):
                e = self._base(u, t); a = self._scam_amount(u); x = R.random()
                e.update(amount=a, payee_id=self._scam_payee(), remote_access_app_active=int(rem), time_since_login_sec=max(5.0, R.lognormvariate(math.log(70), .8)),
                         remark=R.choice(SCAM_REMARKS) if x < .40 else (R.choice(BENIGN) if x < .75 else ""), balance_before=self._bal(u, a))
                steps.append((t - t0, f"Customer pays caller's account (payment {i + 1})", e, 1)); t += R.uniform(120, 1800)
        elif kind == "mule_ring":
            rid = R.choice(list(self.rings)); mem = self.rings[rid]; col = mem[:max(1, len(mem) // 2)]; outs = mem[len(col):] or mem; t = t0
            for v in range(R.randint(4, 8)):
                u = R.choice(self.users); tv = t + R.uniform(0, 5400); m1 = R.choice(col); m2 = R.choice(outs); e = self._base(u, tv); a = self._scam_amount(u)
                e.update(amount=a, payee_id=ref.payee_ids[len(ref.payee_ids) - 1 - 0] if False else f"PV{m1:06d}", remote_access_app_active=int(R.random() < .35),
                         remark=R.choice(SCAM_REMARKS) if R.random() < .4 else "", balance_before=self._bal(u, a))
                steps.append((tv - t0, f"Victim {v + 1} pays collector account", e, 1))
                a1 = round(a * R.uniform(.9, .99), 2); t1 = tv + R.uniform(60, 720); f1 = self._base(m1, t1)
                f1.update(amount=a1, payee_id=f"PV{m2:06d}", balance_before=a1 * 1.2, time_since_login_sec=R.uniform(3, 30), login_method="PASSWORD_OTP")
                steps.append((t1 - t0, "Collector forwards funds to ring member", f1, 1))
                a2 = round(a1 * R.uniform(.85, .98), 2); t2 = t1 + R.uniform(120, 1200); f2 = self._base(m2, t2)
                f2.update(amount=a2, payee_id=ref.payee_ids[R.choice(self.ext)], balance_before=a2 * 1.2, time_since_login_sec=R.uniform(3, 30), login_method="PASSWORD_OTP")
                steps.append((t2 - t0, "Ring member cashes out", f2, 1))
        elif kind == "velocity_burst":
            u = R.choice(self.users); newd = R.random() < .5; dev = f"DVLAB{R.randint(10**6, 10**7 - 1)}"; t = t0
            for i in range(R.randint(8, 14)):
                e = self._base(u, t); a = float(round(R.uniform(10, 900)))
                e.update(amount=a, payee_id=ref.payee_ids[R.choice(self.ext)] if R.random() < .5 else ref.payee_ids[R.choice(self.merch)], time_since_login_sec=R.uniform(2, 15), balance_before=self._bal(u, a))
                if newd: e.update(device_id=dev, is_new_device=1, device_age_days=0.0)
                steps.append((t - t0, f"Rapid payment {i + 1}", e, 1)); t += R.uniform(20, 120)
        elif kind == "card_testing":
            u = R.choice(self.users); dev = f"DVLAB{R.randint(10**6, 10**7 - 1)}"; c = R.randrange(len(ref.city_names)); t = t0
            for i in range(R.randint(3, 8)):
                e = self._base(u, t); a = float(round(R.uniform(1, 60)))
                e.update(amount=a, channel="CARD", txn_type="PAY", payee_id=ref.payee_ids[R.choice(self.merch)], device_id=dev, is_new_device=1, device_age_days=0.0, time_since_login_sec=R.uniform(2, 20), balance_before=self._bal(u, a))
                self._at_city(e, c); steps.append((t - t0, f"Test charge {i + 1}", e, 1)); t += R.uniform(5, 90)
            e = self._base(u, t + R.uniform(30, 300)); a = float(round(R.uniform(2000, 40000)))
            e.update(amount=a, channel="CARD", txn_type="PAY", payee_id=ref.payee_ids[R.choice(self.merch)], device_id=dev, is_new_device=1, device_age_days=0.0, time_since_login_sec=R.uniform(2, 20), balance_before=self._bal(u, a))
            self._at_city(e, c); steps.append((t + 120 - t0, "Large purchase after tests", e, 1))
        elif kind == "impossible_travel":
            u = R.choice(self.users); e1 = self._base(u, t0); a1 = round(max(ref.u_bmean[u], 100) * R.uniform(.3, 1.5), 2)
            e1.update(amount=a1, txn_type="PAY", payee_id=ref.payee_ids[R.choice(self.merch)], payee_saved_beneficiary=1, balance_before=self._bal(u, a1))
            steps.append((0, "Normal payment at home", e1, 0))
            t2 = t0 + R.uniform(300, 1800); e2 = self._base(u, t2); a2 = round(max(ref.u_bmean[u], 300) * R.uniform(1.5, 10), 2); city = self._far_city(u, 500)
            e2.update(amount=a2, txn_type="PAY", payee_id=ref.payee_ids[R.choice(self.merch)], balance_before=self._bal(u, a2)); self._at_city(e2, city)
            if R.random() < .4: e2.update(device_id=f"DVLAB{R.randint(10**6, 10**7 - 1)}", is_new_device=1, device_age_days=0.0)
            steps.append((t2 - t0, "Payment from a city 500+ km away", e2, 1))
        elif kind == "collect_request":
            u = R.choice(self.users); t = t0
            for i in range(R.choices([1, 2], [.8, .2])[0]):
                e = self._base(u, t); a = float(round(min(max(ref.u_bmean[u], 300) * R.uniform(1.5, 8), 25000), -1)); a = max(a, 500.0)
                e.update(amount=a, txn_type="COLLECT_APPROVAL", payee_id=self._scam_payee(), remark=R.choice(["refund", "cashback claim", "prize", "reward", "offer"]) if R.random() < .5 else "",
                         remote_access_app_active=int(R.random() < .2), balance_before=self._bal(u, a))
                steps.append((t - t0, f"Customer approves collect request {i + 1}", e, 1)); t += R.uniform(300, 3000)
        else:
            raise KeyError(f"unknown scenario {kind}")
        return t0, sorted(steps, key=lambda s: s[0])

    def run(self, kind, repeat=1):
        out = []; fraud_steps = detected = blocked = 0; money = stopped = 0.0; first = None; ep = 0
        for _ in range(max(1, min(int(repeat), 10))):
            t0, steps = self.build(kind)
            for k, (off, label, ev, truth) in enumerate(steps):
                ev["txn_id"] = f"LAB{self.P.counter + 1:07d}"
                res = self.P.score(ev, source="lab", truth=truth, scenario=kind if truth else None)
                d = res["decision"]
                if truth:
                    fraud_steps += 1; money += res["amount"]
                    if d != "ALLOW":
                        detected += 1
                        if first is None: first = fraud_steps
                    if d == "BLOCK": blocked += 1
                    if d == "BLOCK" or (d == "STEP_UP" and res.get("challenge_passed") is False): stopped += res["amount"]
                out.append(dict(step=len(out) + 1, label=label, truth=truth, txn_id=res["txn_id"], amount=res["amount"], decision=d, score=res["risk_score"],
                                why=res.get("top_reason"), rules=res["rules"], when=f"+{off / 60:.1f} min", case=res.get("case_id")))
        return dict(scenario=kind, meta=SCENARIOS[kind], steps=out, summary=dict(fraud_steps=fraud_steps, detected=detected, blocked=blocked,
                    detection_rate=round(detected / max(fraud_steps, 1), 3), first_flag_at_step=first, amount_at_risk=round(money), amount_stopped=round(stopped)))


def _run_live(self, kind):
    """Play an attack episode in real time on the simulated clock (gaps are compressed by the clock scale, capped at 2.2 s)."""
    import time as _t
    from .engine import to_ts as _ts
    t0, steps = self.build(kind); prev = 0.0; n = 0
    scale = self.sim_scale_fn() if getattr(self, "sim_scale_fn", None) else 1.0
    for off, label, ev, truth in steps:
        _t.sleep(min(max(off - prev, 0.0) / scale, 2.2)); prev = off
        ev["timestamp"] = self.sim_clock_fn() if getattr(self, "sim_clock_fn", None) else ts_to_dt(self.P.sim_clock())
        self.P.replay_t = _ts(ev["timestamp"]); ev["txn_id"] = f"AT{self.P.counter + 1:08d}"
        self.P.score(ev, source="live", truth=truth, scenario=kind if truth else None); n += 1
    return n


Lab.run_live = _run_live


def pay_event(lab, body):
    """Build a realistic scoring request from the simple 'Pay' form on the customer simulator page."""
    P, ref, R = lab.P, lab.P.ref, lab.rnd
    uid = body["user_id"]
    if uid not in ref.uidx: raise KeyError("unknown user")
    u = ref.uidx[uid]; t = P.sim_clock() + 1; ctx = body.get("context") or {}
    e = lab._base(u, t)
    pid = body["payee_id"]
    if pid not in ref.pidx:
        ref.register_payee(pid, "person_external", body.get("new_payee_age_days") or 90.0, 0, body.get("payee_name", ""))
    amt = float(body["amount"])
    e.update(payee_id=pid, amount=amt, channel=body.get("channel", "UPI"), remark=body.get("remark", ""), payee_saved_beneficiary=int(bool(body.get("payee_saved"))),
             txn_type="COLLECT_APPROVAL" if ctx.get("collect_request") else ("PAY" if ref.p_type[ref.pidx[pid]] == 0 else "TRANSFER"), balance_before=P.balance_of(u))
    if ref.p_type[ref.pidx[pid]] == 0: e["merchant_category"] = ref.categories[ref.p_cat[ref.pidx[pid]]]
    dev = ctx.get("device", "usual")
    if dev in ("new", "emulator"):
        e.update(device_id=f"DVUI{R.randint(10**6, 10**7 - 1)}", is_new_device=1, device_age_days=0.0, is_rooted_or_emulator=int(dev == "emulator"), time_since_login_sec=R.uniform(4, 30),
                 login_method="PASSWORD_OTP")
    if ctx.get("night"): e["_hour_override"] = 2.5 + R.random() * 2.5
    if ctx.get("screen_share"): e["remote_access_app_active"] = 1; e["time_since_login_sec"] = max(e["time_since_login_sec"], 80.0)
    if ctx.get("vpn"): e["vpn_or_proxy_flag"] = 1
    if ctx.get("sim_swap"): e["sim_change_days_ago"] = 0.4
    if ctx.get("pin_reset"): e["password_or_pin_reset_days_ago"] = 0.3
    if ctx.get("failed_pins"): e["failed_pin_attempts_last_10min"] = int(ctx["failed_pins"])
    if ctx.get("far_location"): lab._at_city(e, lab._far_city(u, 500), vpn=bool(ctx.get("vpn")))
    return e
