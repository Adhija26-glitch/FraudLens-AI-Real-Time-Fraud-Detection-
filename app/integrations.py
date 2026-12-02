"""
Free third-party integrations. Every call is cached, time-limited, circuit-broken and optional: if a service is
unreachable (or FRAUDLENS_OFFLINE=1) the platform keeps working and falls back to local heuristics.

  IP intelligence ..... ip-api.com            (free, no key, HTTP only)     proxy / hosting / mobile flags + geolocation
  IFSC lookup ......... ifsc.razorpay.com     (free, no key)               bank + branch + city for a payee's IFSC
  PIN code lookup ..... api.postalpincode.in  (free, no key)               address / KYC sanity check
  FX rates ............ api.frankfurter.app  (free, no key)               foreign-currency card payments -> INR
  Phishing URLs ....... openphish.com feed    (free community feed)        + offline heuristics + optional Google Safe Browsing key
  Alerts .............. Telegram Bot API, Slack/Discord/Teams-style webhook (free)
  Local LLM ........... Ollama (llama3)       (see explain.py)
"""
import json, os, queue, re, threading, time, urllib.error, urllib.parse, urllib.request
from collections import OrderedDict

UA = {"User-Agent": "FraudLens/2.0 (+local fraud-detection demo)"}
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "cutt.ly", "is.gd", "rb.gy", "shorturl.at", "ow.ly", "tiny.cc", "rebrand.ly", "bit.do", "t.ly"}
BAD_TLDS = {"zip", "top", "xyz", "click", "icu", "work", "rest", "country", "gq", "tk", "ml", "cf", "ga", "buzz", "cyou", "monster", "sbs", "support", "mov"}
SLD2 = {"co.in", "gov.in", "org.in", "net.in", "ac.in", "nic.in", "com.au", "co.uk", "org.uk", "com.br"}
BRANDS = {"hdfc": ["hdfcbank.com", "hdfcbank.net"], "sbi": ["sbi.co.in", "onlinesbi.sbi", "sbi.bank.in", "sbicard.com"], "icici": ["icicibank.com", "icicidirect.com"],
          "axis": ["axisbank.com"], "kotak": ["kotak.com"], "paytm": ["paytm.com", "paytmbank.com"], "phonepe": ["phonepe.com"], "gpay": ["pay.google.com"],
          "npci": ["npci.org.in"], "amazon": ["amazon.in", "amazon.com"], "flipkart": ["flipkart.com"], "irctc": ["irctc.co.in"], "rbi": ["rbi.org.in"],
          "incometax": ["incometax.gov.in", "incometaxindia.gov.in"], "uidai": ["uidai.gov.in"], "bharatpe": ["bharatpe.com"], "jio": ["jio.com"], "airtel": ["airtel.in"]}
KEYWORDS = ("kyc", "verify", "update", "secure", "login", "signin", "refund", "reward", "prize", "claim", "lucky", "bonus", "unblock", "suspend")
STATIC_FX = {"USD": 83.5, "EUR": 90.5, "GBP": 105.5, "AED": 22.7, "SGD": 62.0, "JPY": 0.55, "AUD": 54.5, "CAD": 61.0}
URL_RE = re.compile(r"(?i)\b((?:https?://|www\.)[^\s<>\"']+|(?:[a-z0-9-]+\.)+(?:com|in|net|org|co|io|me|ly|gl|xyz|top|click|icu|work|app|support|online|site|link|info|cc|tk|ml|ga|cf|gq|sbs|cyou|buzz|zip)(?:/[^\s<>\"']*)?)")
IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")


class Cache:
    def __init__(self, maxn=2000):
        self.d = OrderedDict(); self.maxn = maxn; self.lock = threading.Lock()

    def get(self, k):
        with self.lock:
            v = self.d.get(k)
            if v and v[0] > time.time(): return v[1]
            self.d.pop(k, None)

    def set(self, k, val, ttl):
        with self.lock:
            self.d[k] = (time.time() + ttl, val)
            while len(self.d) > self.maxn: self.d.popitem(last=False)


def registered_domain(host):
    p = host.lower().strip(".").split(".")
    if len(p) >= 3 and ".".join(p[-2:]) in SLD2: return ".".join(p[-3:])
    return ".".join(p[-2:]) if len(p) >= 2 else host


class Integrations:
    def __init__(self, env=None):
        e = dict(os.environ); e.update(env or {})
        g = lambda k, d="": e.get(k, d)
        self.offline = g("FRAUDLENS_OFFLINE") == "1"
        self.cfg = dict(ipapi=g("IPAPI_URL", "http://ip-api.com/json"), ifsc=g("IFSC_URL", "https://ifsc.razorpay.com"), pin=g("PINCODE_URL", "https://api.postalpincode.in/pincode"),
                        fx=g("FRANKFURTER_URL", "https://api.frankfurter.app"), feed=g("OPENPHISH_URL", "https://openphish.com/feed.txt"), gsb=g("GOOGLE_SAFE_BROWSING_KEY"),
                        gsb_url=g("GSB_URL", "https://safebrowsing.googleapis.com/v4/threatMatches:find"), tg_api=g("TELEGRAM_API", "https://api.telegram.org"),
                        tg_token=g("TELEGRAM_BOT_TOKEN"), tg_chat=g("TELEGRAM_CHAT_ID"), webhook=g("ALERT_WEBHOOK_URL"), timeout=float(g("INTEGRATION_TIMEOUT", "3")),
                        min_amount=float(g("ALERT_MIN_AMOUNT", "20000")))
        self.cache = Cache(); self.svc = {}; self.lock = threading.Lock()
        self.feed = set(); self.feed_hosts = set(); self.feed_at = 0.0; self.feed_loading = False
        self.q = queue.Queue(maxsize=500); self.sent = []; self.last_sent = {}
        for n in ("ip-api", "ifsc", "pincode", "fx", "openphish", "safebrowsing", "telegram", "webhook", "ollama"): self.svc[n] = dict(calls=0, errors=0, last_ms=None, last_error=None, last_ok=None, fails=0, open_until=0.0)
        threading.Thread(target=self._notify_worker, daemon=True).start()

    # ------------------------------------------------------------- transport with circuit breaker
    def _req(self, name, url, data=None, headers=None, timeout=None, method=None):
        s = self.svc[name]
        if self.offline: raise RuntimeError("offline mode")
        if time.time() < s["open_until"]: raise RuntimeError(f"{name} temporarily disabled after repeated failures")
        t = time.time(); s["calls"] += 1
        try:
            h = dict(UA); h.update(headers or {})
            body = json.dumps(data).encode() if isinstance(data, (dict, list)) else data
            if isinstance(data, (dict, list)): h["Content-Type"] = "application/json"
            r = urllib.request.Request(url, data=body, headers=h, method=method)
            raw = urllib.request.urlopen(r, timeout=timeout or self.cfg["timeout"]).read()
            s["fails"] = 0; s["last_ok"] = time.time(); s["last_ms"] = round((time.time() - t) * 1000); s["last_error"] = None
            return raw
        except urllib.error.HTTPError as e:
            s["last_ms"] = round((time.time() - t) * 1000)
            if e.code == 404: raise FileNotFoundError(url)
            s["errors"] += 1; s["fails"] += 1; s["last_error"] = f"HTTP {e.code}"
        except Exception as e:
            s["errors"] += 1; s["fails"] += 1; s["last_error"] = str(e)[:120]
        if s["fails"] >= 3: s["open_until"] = time.time() + 60; s["fails"] = 0
        raise RuntimeError(s["last_error"])

    def _json(self, name, url, **kw):
        return json.loads(self._req(name, url, **kw))

    # ------------------------------------------------------------- IP intelligence
    def ip_lookup(self, ip=None):
        priv = (not ip) or ip.startswith(("127.", "10.", "192.168.", "172.16.", "172.17.", "172.18.", "172.19.", "172.2", "172.30.", "172.31.")) or ip in ("::1", "localhost", "testclient")
        key = "self" if priv else ip; hit = self.cache.get(("ip", key))
        if hit: return dict(hit, cached=True)
        try:
            fields = "status,message,country,regionName,city,lat,lon,isp,org,mobile,proxy,hosting,query"
            j = self._json("ip-api", f"{self.cfg['ipapi']}/{'' if priv else urllib.parse.quote(ip)}?fields={fields}")
            if j.get("status") != "success": raise RuntimeError(j.get("message", "lookup failed"))
            out = dict(ok=True, ip=j["query"], city=j.get("city"), region=j.get("regionName"), country=j.get("country"), lat=j.get("lat"), lon=j.get("lon"), isp=j.get("isp"), org=j.get("org"),
                       proxy=bool(j.get("proxy")), hosting=bool(j.get("hosting")), mobile=bool(j.get("mobile")), assumed_server_ip=priv, source="ip-api.com")
            self.cache.set(("ip", key), out, 3600); return out
        except Exception as e:
            return dict(ok=False, error=str(e), assumed_server_ip=priv, source="ip-api.com")

    # ------------------------------------------------------------- IFSC
    def ifsc_lookup(self, code):
        c = (code or "").strip().upper()
        if not IFSC_RE.match(c): return dict(ok=True, ifsc=c, valid_format=False, found=False, reason="IFSC must be 11 characters: 4 letters, a zero, then 6 letters/digits", source="format check")
        hit = self.cache.get(("ifsc", c))
        if hit: return dict(hit, cached=True)
        try:
            j = self._json("ifsc", f"{self.cfg['ifsc']}/{c}")
            out = dict(ok=True, ifsc=c, valid_format=True, found=True, bank=j.get("BANK"), branch=j.get("BRANCH"), city=j.get("CITY"), state=j.get("STATE"), address=j.get("ADDRESS"),
                       upi=bool(j.get("UPI")), source="ifsc.razorpay.com")
            self.cache.set(("ifsc", c), out, 86400); return out
        except FileNotFoundError:
            out = dict(ok=True, ifsc=c, valid_format=True, found=False, reason="No such IFSC in the RBI directory", source="ifsc.razorpay.com"); self.cache.set(("ifsc", c), out, 3600); return out
        except Exception as e:
            return dict(ok=False, ifsc=c, valid_format=True, found=None, error=str(e), reason="Directory unreachable; only the format was checked", source="format check")

    # ------------------------------------------------------------- PIN code
    def pincode_lookup(self, pin):
        pin = re.sub(r"\D", "", pin or "")
        if len(pin) != 6: return dict(ok=True, valid_format=False, reason="PIN code must have 6 digits")
        hit = self.cache.get(("pin", pin))
        if hit: return dict(hit, cached=True)
        try:
            j = self._json("pincode", f"{self.cfg['pin']}/{pin}"); r = j[0] if isinstance(j, list) and j else {}
            if r.get("Status") != "Success" or not r.get("PostOffice"): return dict(ok=True, valid_format=True, found=False, pincode=pin, reason=r.get("Message") or "Not found", source="api.postalpincode.in")
            po = r["PostOffice"][0]; out = dict(ok=True, valid_format=True, found=True, pincode=pin, area=po.get("Name"), district=po.get("District"), state=po.get("State"), source="api.postalpincode.in")
            self.cache.set(("pin", pin), out, 86400); return out
        except Exception as e:
            return dict(ok=False, pincode=pin, error=str(e), source="api.postalpincode.in")

    # ------------------------------------------------------------- FX
    def fx_rate(self, frm, to="INR"):
        frm = (frm or "INR").upper()
        if frm == to: return dict(ok=True, rate=1.0, source="identity")
        hit = self.cache.get(("fx", frm, to))
        if hit: return dict(hit, cached=True)
        try:
            j = self._json("fx", f"{self.cfg['fx']}/latest?from={frm}&to={to}"); out = dict(ok=True, rate=float(j["rates"][to]), date=j.get("date"), source="frankfurter.app")
            self.cache.set(("fx", frm, to), out, 6 * 3600); return out
        except Exception as e:
            r = STATIC_FX.get(frm)
            return dict(ok=r is not None, rate=r, source="static fallback table", note="live FX unavailable: " + str(e)[:80])

    # ------------------------------------------------------------- phishing / URL safety
    def _load_feed(self):
        if self.feed_loading or self.offline or time.time() - self.feed_at < 6 * 3600 or time.time() < self.svc["openphish"]["open_until"]: return
        self.feed_loading = True
        def run():
            try:
                raw = self._req("openphish", self.cfg["feed"], timeout=15).decode("utf-8", "ignore")
                urls = {u.strip().lower() for u in raw.splitlines() if u.strip().startswith("http")}
                self.feed = urls; self.feed_hosts = {urllib.parse.urlparse(u).hostname for u in urls if urllib.parse.urlparse(u).hostname}; self.feed_at = time.time()
            except Exception:
                self.feed_at = time.time() - 6 * 3600 + 300  # retry in 5 min
            finally: self.feed_loading = False
        threading.Thread(target=run, daemon=True).start()

    @staticmethod
    def extract_urls(text):
        out = []
        for m in URL_RE.findall(text or ""):
            u = m.rstrip(".,;:!?)")
            if u and u not in out and "@" not in u.split("/")[0] or (u and u not in out and u.startswith("http")): out.append(u)
        return out[:8]

    def heuristics(self, url):
        u = url if re.match(r"(?i)https?://", url) else "http://" + url
        try: p = urllib.parse.urlparse(u); host = (p.hostname or "").lower()
        except Exception: return 0.5, ["could not parse the link"], ""
        reasons, score = [], 0.0
        rd = registered_domain(host)
        if rd in SHORTENERS or host in SHORTENERS: score += .35; reasons.append("link shortener hides the real destination")
        if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", host): score += .5; reasons.append("raw IP address instead of a domain name")
        if "xn--" in host: score += .4; reasons.append("punycode (look-alike characters) in the domain")
        if host.rsplit(".", 1)[-1] in BAD_TLDS: score += .25; reasons.append("domain ending often used for throwaway sites")
        if "@" in u.split("//", 1)[-1].split("/")[0]: score += .3; reasons.append("'@' trick hides the real host")
        if host.count("-") >= 3: score += .15; reasons.append("many hyphens in the domain")
        if host.count(".") >= 4: score += .15; reasons.append("unusually deep sub-domain chain")
        low = host + p.path.lower()
        for b, official in BRANDS.items():
            if b in host and rd not in official and not any(rd == o or host.endswith("." + o) for o in official):
                score += .55; reasons.append(f"imitates '{b}' but is not an official {b} domain"); break
        if any(k in low for k in KEYWORDS): score += .2; reasons.append("urgency / verification words in the link")
        if p.scheme == "http" and not url.lower().startswith("www.") and rd not in SHORTENERS: score += .1; reasons.append("not using HTTPS")
        if len(u) > 100: score += .1; reasons.append("very long link")
        return min(score, 1.0), reasons, host

    def check_url(self, url):
        self._load_feed()
        score, reasons, host = self.heuristics(url); feed_hit = False; gsb = None
        full = url if re.match(r"(?i)https?://", url) else "http://" + url
        if self.feed and (full.lower() in self.feed or full.lower().rstrip("/") in self.feed or host in self.feed_hosts): feed_hit = True; score = 1.0; reasons.insert(0, "listed in the OpenPhish live phishing feed")
        if self.cfg["gsb"] and not self.offline:
            try:
                j = self._json("safebrowsing", f"{self.cfg['gsb_url']}?key={self.cfg['gsb']}", data=dict(client=dict(clientId="fraudlens", clientVersion="2.0"),
                               threatInfo=dict(threatTypes=["MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE"], platformTypes=["ANY_PLATFORM"], threatEntryTypes=["URL"], threatEntries=[dict(url=full)])), method="POST")
                gsb = bool(j.get("matches"))
                if gsb: score = 1.0; reasons.insert(0, "flagged by Google Safe Browsing")
            except Exception: gsb = None
        verdict = "known phishing" if (feed_hit or gsb) else "dangerous" if score >= .7 else "suspicious" if score >= .4 else "no red flags"
        return dict(url=url, host=host, risk=round(score, 2), verdict=verdict, reasons=reasons, feed_hit=feed_hit, safe_browsing=gsb)

    def check_text(self, text):
        return [self.check_url(u) for u in self.extract_urls(text)]

    # ------------------------------------------------------------- alerts (Telegram / webhook)
    def channels(self):
        return dict(telegram=bool(self.cfg["tg_token"] and self.cfg["tg_chat"]), webhook=bool(self.cfg["webhook"]))

    def notify(self, text, key=None, severity="info", force=False):
        """Queue an alert. Deduplicated by key, max one per 2 s per key. Returns True when at least one channel is configured."""
        ch = self.channels()
        if not (ch["telegram"] or ch["webhook"]): return False
        now = time.time()
        if key and not force and now - self.last_sent.get(key, 0) < 120: return True
        if key: self.last_sent[key] = now
        try: self.q.put_nowait((text, severity)); return True
        except queue.Full: return False

    def _send(self, text):
        res = {}
        if self.channels()["telegram"]:
            try: self._json("telegram", f"{self.cfg['tg_api']}/bot{self.cfg['tg_token']}/sendMessage", data=dict(chat_id=self.cfg["tg_chat"], text=text[:3900])); res["telegram"] = "sent"
            except Exception as e: res["telegram"] = "error: " + str(e)[:80]
        if self.channels()["webhook"]:
            try: self._req("webhook", self.cfg["webhook"], data=dict(text=text, content=text)); res["webhook"] = "sent"
            except Exception as e: res["webhook"] = "error: " + str(e)[:80]
        self.sent.append(dict(t=time.time(), text=text[:200], result=res)); self.sent = self.sent[-50:]
        return res

    def _notify_worker(self):
        while True:
            text, sev = self.q.get()
            try: self._send(text)
            except Exception: pass
            time.sleep(1.1)  # stay well inside Telegram's 1 msg/s per chat limit

    def test_notify(self):
        if not any(self.channels().values()): return dict(configured=False, note="Set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID and/or ALERT_WEBHOOK_URL")
        return dict(configured=True, result=self._send("✅ FraudLens test alert: your alert channel works."))

    # ------------------------------------------------------------- status for the UI
    def status(self, llm_ok=None):
        ch = self.channels(); now = time.time()
        def row(name, label, what, key=None, need=None):
            s = self.svc[name]; cfgd = True if need is None else bool(need)
            state = "offline" if self.offline else "not configured" if not cfgd else "paused" if now < s["open_until"] else "ok" if s["last_ok"] else ("error" if s["errors"] and not s["last_ok"] else "ready")
            return dict(id=name, label=label, what=what, state=state, calls=s["calls"], errors=s["errors"], last_ms=s["last_ms"], last_error=s["last_error"], key_needed=key)
        return [row("ip-api", "IP intelligence", "ip-api.com: proxy / hosting / mobile flags and geolocation", None), row("ifsc", "IFSC bank directory", "ifsc.razorpay.com: bank, branch and city of a payee"),
                row("pincode", "PIN code lookup", "api.postalpincode.in: address / KYC sanity check"), row("fx", "FX rates", "frankfurter.app: foreign-currency card payments to INR"),
                dict(row("openphish", "Phishing feed", "openphish.com community feed + offline link heuristics"), feed_size=len(self.feed)),
                row("safebrowsing", "Google Safe Browsing", "optional: set GOOGLE_SAFE_BROWSING_KEY", "GOOGLE_SAFE_BROWSING_KEY", self.cfg["gsb"]),
                row("telegram", "Telegram alerts", "free bot: set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID", "TELEGRAM_BOT_TOKEN", ch["telegram"]),
                row("webhook", "Slack / Discord / Teams webhook", "set ALERT_WEBHOOK_URL", "ALERT_WEBHOOK_URL", ch["webhook"]),
                dict(id="ollama", label="Local LLM (Ollama, LLaMA 3)", what="private analyst summaries; runs on your machine", state="ok" if llm_ok else "not running", calls=0, errors=0, last_ms=None, last_error=None, key_needed=None)]
