"""24x7 live traffic: the Controller runs one of three modes and keeps the demo alive without anyone pressing a button.
  live    fresh payments stream in at the current wall-clock time (genuine behaviour resampled to the time of day, plus attack episodes)
  replay  the held-out benchmark period at an adjustable speed (used to measure accuracy)
  off     paused"""
import datetime as dt, os, random, threading, time
import numpy as np
from .engine import to_ts
from .replay import event_from_row, NAMES

IST = dt.timedelta(hours=5.5)
NATURAL_RATE = 0.19   # payments per second the 20,000 simulated customers generate at natural speed (matches the training data)
ATTACK_MIX = [("account_takeover", .20), ("app_scam", .30), ("mule_ring", .15), ("velocity_burst", .10), ("impossible_travel", .05), ("collect_request", .10), ("card_testing", .10)]


class Controller:
    def __init__(self, plat, replay, lab):
        self.P, self.R, self.lab = plat, replay, lab
        self.mode = "off"; self.rate = float(os.getenv("LIVE_RATE", "8")); self.attacks_per_min = float(os.getenv("LIVE_ATTACKS_PER_MIN", "1.5"))
        self.scale = 1.0; self.sim_origin = None; self.wall_origin = None
        lab.sim_clock_fn = self.sim_now; lab.sim_scale_fn = lambda: self.scale
        self.generated = 0; self.attacks = 0; self.active_attacks = 0; self.stop = False; self.lock = threading.RLock(); self.rng = random.Random(); self.nrng = np.random.default_rng()
        df = replay.df; ok = (df.direction == "debit") & (df.is_fraud == 0) & (df.gt_is_fraud == 0)
        self.pool = np.where(ok.values)[0]
        ts = df.timestamp.values[self.pool].astype("datetime64[m]"); mod = ((ts - ts.astype("datetime64[D]")).astype(int)).astype(int)
        self.buckets = {m: self.pool[mod == m] for m in range(1440)}
        threading.Thread(target=self._loop, daemon=True).start()

    # ------------------------------------------------------------- control
    def now_local(self): return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + IST

    def _anchor(self):
        """Simulated clock: starts at the current IST time and runs `scale` times faster than the wall clock, so that
        each customer pays at a realistic frequency (at 1x the platform would see one payment every ~5 s)."""
        cur = self.sim_now() if self.sim_origin is not None else self.now_local()
        self.sim_origin = to_ts(cur); self.wall_origin = time.time(); self.scale = max(1.0, self.rate / NATURAL_RATE)

    def sim_now(self):
        if self.sim_origin is None: return self.now_local()
        return dt.datetime(1970, 1, 1) + dt.timedelta(seconds=self.sim_origin + (time.time() - self.wall_origin) * self.scale)

    def set_mode(self, mode, rate=None, attacks_per_min=None):
        if mode not in ("live", "replay", "off"): raise ValueError("mode must be live, replay or off")
        with self.lock:
            if rate is not None: self.rate = float(max(0.2, min(rate, 150)))
            if rate is not None and self.mode == "live": self._anchor()
            if attacks_per_min is not None: self.attacks_per_min = float(max(0, min(attacks_per_min, 60)))
            if mode != self.mode:
                self.R.pause(); self.mode = mode
                if mode == "replay":
                    self.R.reset(); self.R.start()
                elif mode == "live":
                    self.sim_origin = None; self._anchor()
                    with self.P.lock: self.P.reset_engine(live=True); self.P.reset_stats(); self.P.replay_t = self.sim_origin
                self.P.hub.publish("mode", self.status())
            elif mode == "replay": self.R.start()
            return self.status()

    def status(self):
        return dict(mode=self.mode, rate=self.rate, scale=round(self.scale, 1) if self.mode == "live" else 1, sim_time=str(self.sim_now()) if self.mode == "live" else None, attacks_per_min=self.attacks_per_min, generated=self.generated, attacks=self.attacks, active_attacks=self.active_attacks, replay=self.R.status())

    # ------------------------------------------------------------- generation
    def _genuine(self, n):
        now = self.sim_now(); m = now.hour * 60 + now.minute; b = self.buckets.get(m)
        if b is None or not len(b): b = self.pool
        idx = self.nrng.choice(b, size=n)
        for i in idx:
            r = self.R.df.iloc[int(i)]; ev, truth, sc = event_from_row({k: r[k] for k in NAMES})
            self.generated += 1; ev["txn_id"] = f"LV{self.generated:09d}"; ev["timestamp"] = self.sim_now()
            self.P.replay_t = to_ts(ev["timestamp"])
            try: self.P.score(ev, source="live", truth=0)
            except Exception as e: print("live genuine error:", repr(e))

    def _spawn_attack(self):
        if self.active_attacks >= 3: return
        kinds, w = zip(*ATTACK_MIX); kind = self.rng.choices(kinds, w)[0]; self.attacks += 1; self.active_attacks += 1
        def run():
            try: self.lab.run_live(kind)
            except Exception as e: print("live attack error:", repr(e))
            finally: self.active_attacks -= 1
        threading.Thread(target=run, daemon=True).start()

    def _loop(self):
        acc = 0.0; last = time.time()
        while not self.stop:
            now = time.time(); d = now - last; last = now
            if self.mode != "live": time.sleep(0.1); continue
            self.P.replay_t = to_ts(self.sim_now())
            acc += d * self.rate; n = int(acc); acc -= n
            try:
                if n: self._genuine(min(n, 60))
                if self.rng.random() < d * self.attacks_per_min / 60: self._spawn_attack()
            except Exception as e: print("live loop error:", repr(e))
            time.sleep(0.02)
