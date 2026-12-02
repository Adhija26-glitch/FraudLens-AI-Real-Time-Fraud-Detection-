"""Live replay of the held-out test period (days 51-59) through the platform at an adjustable speed."""
import threading, time
import numpy as np, pandas as pd
from .engine import to_ts, ts_to_dt

NAMES = ["txn_id", "timestamp", "sender_user_id", "payee_id", "amount", "channel", "txn_type", "merchant_category", "device_id", "device_type", "os_version", "network_type",
         "login_method", "is_new_device", "device_age_days", "is_rooted_or_emulator", "remote_access_app_active", "vpn_or_proxy_flag", "failed_pin_attempts_last_10min",
         "sim_change_days_ago", "password_or_pin_reset_days_ago", "time_since_login_sec", "txn_city", "txn_lat", "txn_lon", "ip_geo_lat", "ip_geo_lon", "balance_before",
         "balance_after", "status", "remark", "payee_is_new_for_sender", "direction", "is_fraud", "fraud_scenario"]
CH = 5000


def event_from_row(c):
    """Dataset row (dict) -> scoring event. Returns (event, truth, scenario)."""
    ev = dict(txn_id=c["txn_id"], timestamp=c["timestamp"], sender_user_id=c["sender_user_id"], payee_id=c["payee_id"], amount=c["amount"], channel=c["channel"], txn_type=c["txn_type"],
              merchant_category=c["merchant_category"], device_id=c["device_id"], device_type=c["device_type"], os_version=c["os_version"], network_type=c["network_type"],
              login_method=c["login_method"], is_new_device=c["is_new_device"], device_age_days=c["device_age_days"], is_rooted_or_emulator=c["is_rooted_or_emulator"],
              remote_access_app_active=c["remote_access_app_active"], vpn_or_proxy_flag=c["vpn_or_proxy_flag"], failed_pin_attempts_last_10min=c["failed_pin_attempts_last_10min"],
              sim_change_days_ago=c["sim_change_days_ago"], password_or_pin_reset_days_ago=c["password_or_pin_reset_days_ago"], time_since_login_sec=c["time_since_login_sec"],
              txn_city=c["txn_city"], txn_lat=c["txn_lat"], txn_lon=c["txn_lon"], ip_geo_lat=c["ip_geo_lat"], ip_geo_lon=c["ip_geo_lon"], balance_before=c["balance_before"],
              balance_after=c["balance_after"], status=c["status"], remark=c["remark"] or "", payee_saved_beneficiary=0 if c["payee_is_new_for_sender"] == 1 else 1)
    return ev, int(c["is_fraud"]), c["fraud_scenario"]


class Replay:
    def __init__(self, plat):
        self.P = plat
        self.df = pd.read_parquet(plat.art / "demo_events.parquet")
        self.n = len(self.df); self.i = 0; self.speed = 40.0; self.running = False; self.loops = 0; self.stop = False
        self.cs = -1; self.cols = None; self._pace = True
        self.thread = threading.Thread(target=self._run, daemon=True); self.thread.start()

    # ------------------------------------------------------------- controls
    def start(self): self.running = True; self._pace = True
    def pause(self): self.running = False
    def set_speed(self, v): self.speed = float(max(1, min(v, 400))); self._pace = True
    def reset(self):
        with self.P.lock:
            self.running = False; self.i = 0; self.loops = 0; self.P.reset_engine(); self.P.reset_stats()
    def status(self):
        return dict(running=self.running, speed=self.speed, position=self.i, total=self.n, loops=self.loops, progress=round(self.i / max(self.n, 1), 4),
                    sim_time=str(ts_to_dt(self.P.replay_t)))

    # ------------------------------------------------------------- internals
    def _row(self, i):
        cs = (i // CH) * CH
        if cs != self.cs:
            sub = self.df.iloc[cs:cs + CH]; self.cols = {c: sub[c].tolist() for c in NAMES}; self.cs = cs
        return i - cs

    def step(self):
        i = self.i; j = self._row(i); c = self.cols; P = self.P
        row = {k: c[k][j] for k in NAMES}; P.replay_t = to_ts(row["timestamp"])
        if row["direction"] == "credit":
            with P.lock:
                P.engine.apply_reports(P.replay_t); P.engine.credit(P.ref.uidx[row["sender_user_id"]], P.replay_t, float(row["amount"]), float(row["balance_after"]))
        else:
            ev, truth, sc = event_from_row(row)
            if self.loops: ev["txn_id"] += f"-L{self.loops}"
            P.score(ev, source="replay", truth=truth, scenario=sc if truth else None)
        self.i += 1
        if self.i >= self.n:
            self.i = 0; self.loops += 1; P.reset_engine()

    def _run(self):
        t0 = time.time(); done = 0
        while not self.stop:
            if not self.running: time.sleep(0.1); self._pace = True; continue
            if self._pace: t0 = time.time(); done = 0; self._pace = False
            target = (time.time() - t0) * self.speed
            if done >= target: time.sleep(0.004); continue
            for _ in range(min(int(target - done) + 1, 150)):
                if not self.running: break
                try: self.step()
                except Exception as e: print("replay error:", repr(e)); self.i += 1
                done += 1
