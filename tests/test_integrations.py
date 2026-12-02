"""Integration layer tests against a local fake server that mimics ip-api, IFSC, PIN, Frankfurter, OpenPhish, Telegram and a webhook."""
import json, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.integrations import Integrations

HITS = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        p = self.path; HITS.append(("GET", p))
        if p.startswith("/ip/"): self._send(200, dict(status="success", country="India", regionName="Maharashtra", city="Pune", lat=18.52, lon=73.85, isp="Jio", org="Reliance", mobile=True, proxy=("1.2.3.4" in p), hosting=False, query=p.split("/")[2].split("?")[0] or "9.9.9.9"))
        elif p.startswith("/ifsc/HDFC0000001"): self._send(200, dict(BANK="HDFC Bank", BRANCH="Mumbai Fort", CITY="Mumbai", STATE="Maharashtra", ADDRESS="x", UPI=True))
        elif p.startswith("/ifsc/"): self._send(404, "Not Found", "text/plain")
        elif p.startswith("/pin/411001"): self._send(200, [dict(Status="Success", PostOffice=[dict(Name="Pune City", District="Pune", State="Maharashtra")])])
        elif p.startswith("/pin/"): self._send(200, [dict(Status="Error", Message="No records found", PostOffice=None)])
        elif p.startswith("/fx/latest"): self._send(200, dict(date="2026-11-16", rates={"INR": 83.1}))
        elif p.startswith("/feed.txt"): self._send(200, "http://evil-hdfc-kyc.top/login\nhttps://phish.example.net/a\n", "text/plain")
        elif p.startswith("/bad500"): self._send(500, "boom")
        else: self._send(404, "nf")

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); body = json.loads(self.rfile.read(n) or b"{}"); HITS.append(("POST", self.path, body))
        self._send(200, {"ok": True})


@pytest.fixture(scope="module")
def srv():
    s = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start(); yield f"http://127.0.0.1:{s.server_port}"; s.shutdown()


def mk(srv, **kw):
    e = dict(IPAPI_URL=srv + "/ip", IFSC_URL=srv + "/ifsc", PINCODE_URL=srv + "/pin", FRANKFURTER_URL=srv + "/fx", OPENPHISH_URL=srv + "/feed.txt", TELEGRAM_API=srv, FRAUDLENS_OFFLINE="0"); e.update(kw); return Integrations(e)


def test_ip_lookup_and_cache(srv):
    i = mk(srv); r = i.ip_lookup("1.2.3.4"); assert r["ok"] and r["proxy"] and r["city"] == "Pune"
    n = len(HITS); r2 = i.ip_lookup("1.2.3.4"); assert r2["cached"] and len(HITS) == n
    assert i.ip_lookup("127.0.0.1")["assumed_server_ip"] is True


def test_ifsc_format_found_and_missing(srv):
    i = mk(srv)
    assert i.ifsc_lookup("bad")["valid_format"] is False
    ok = i.ifsc_lookup("hdfc0000001"); assert ok["found"] and ok["bank"] == "HDFC Bank" and ok["city"] == "Mumbai"
    assert i.ifsc_lookup("ABCD0123456")["found"] is False


def test_pincode_fx(srv):
    i = mk(srv); assert i.pincode_lookup("411001")["district"] == "Pune"; assert i.pincode_lookup("999999")["found"] is False; assert i.pincode_lookup("12")["valid_format"] is False
    assert i.fx_rate("USD")["rate"] == 83.1 and i.fx_rate("INR")["rate"] == 1.0


def test_fx_fallback_when_unreachable():
    i = Integrations(dict(FRANKFURTER_URL="http://127.0.0.1:9", FRAUDLENS_OFFLINE="0", INTEGRATION_TIMEOUT="0.5")); r = i.fx_rate("USD"); assert r["ok"] and r["source"].startswith("static")


def test_offline_mode_degrades_gracefully():
    i = Integrations(dict(FRAUDLENS_OFFLINE="1")); assert i.ip_lookup("8.8.8.8")["ok"] is False and i.ifsc_lookup("HDFC0000001")["found"] is None and i.fx_rate("EUR")["ok"]
    assert i.check_url("http://hdfc-kyc-update.xyz/login")["verdict"] in ("dangerous", "suspicious")


def test_circuit_breaker_opens(srv):
    i = mk(srv, IFSC_URL=srv + "/bad500")
    for c in ("HDFC0000001", "HDFC0000002", "HDFC0000003", "HDFC0000004"): i.ifsc_lookup(c)
    assert i.svc["ifsc"]["open_until"] > time.time() and "temporarily disabled" in i.ifsc_lookup("HDFC0000005")["error"]


def test_url_heuristics_and_feed(srv):
    i = mk(srv)
    for _ in range(40):
        i.check_url("http://x.example"); time.sleep(.05)
        if i.feed: break
    assert i.check_url("http://evil-hdfc-kyc.top/login")["verdict"] == "known phishing"
    assert i.check_url("https://www.hdfcbank.com/personal")["verdict"] == "no red flags"
    r = i.check_url("http://hdfc-secure-kyc.top/verify"); assert r["verdict"] in ("dangerous", "known phishing") and any("imitates" in x for x in r["reasons"])
    assert i.check_url("bit.ly/abc123")["risk"] >= .35 and i.check_url("http://192.168.4.4/pay")["risk"] >= .5
    t = i.check_text("Pay now at bit.ly/kyc77 or www.sbi.co.in for help"); assert len(t) == 2


def test_alerts_telegram_and_webhook(srv):
    i = mk(srv, TELEGRAM_BOT_TOKEN="T123", TELEGRAM_CHAT_ID="42", ALERT_WEBHOOK_URL=srv + "/hook"); HITS.clear()
    assert i.channels() == dict(telegram=True, webhook=True) and i.notify("BLOCK ₹90,000", key="k1")
    for _ in range(40):
        if len([h for h in HITS if h[0] == "POST"]) >= 2: break
        time.sleep(.1)
    posts = [h for h in HITS if h[0] == "POST"]; assert any("/botT123/sendMessage" in h[1] and h[2]["chat_id"] == "42" for h in posts) and any(h[1] == "/hook" for h in posts)
    assert i.notify("dup", key="k1") is True and len(i.sent) == 1   # de-duplicated
    assert Integrations(dict(FRAUDLENS_OFFLINE="0")).notify("x") is False
