# FraudLens: complete setup, test and free-hosting guide

This guide takes you from a downloaded zip to a tested, publicly hosted system. Follow the parts in order, or jump to the one you need.

| Part | What you do | Time |
|---|---|---|
| 1 | Check requirements | 2 min |
| 2 | **Run locally with Python** (Windows, macOS, Linux) | 5 min |
| 3 | **Run with Docker** (single container or compose) | 10 min |
| 4 | First 10 minutes: verify every feature works | 10 min |
| 5 | Run the automated tests | 2 min |
| 6 | Turn on the free integrations (Telegram, webhook, Ollama, Kafka …) | 5 to 15 min |
| 7 | Make it safe to expose (password, HTTPS) | 3 min |
| 8 | **Host it for free** (Hugging Face Spaces, Oracle Cloud, Cloudflare Tunnel) | 15 to 40 min |
| 9 | Day-to-day operation, updating, retraining | reference |
| 10 | Troubleshooting | reference |

> **What was and was not tested while building this.** Everything in Parts 2, 4 and 5 was run: the app, the 24 automated tests (also inside a clean virtual environment with the pinned requirements) and a headless-browser test of every page. The Docker files, GitHub workflow, Hugging Face and Oracle steps were written carefully and checked for syntax, but **I could not run Docker or deploy to those services from my sandbox**, and live calls to third-party APIs (ip-api, IFSC, OpenPhish, Telegram) were tested only against local fake servers. Each such step says what to expect, so you can spot a problem quickly.

---

## 1. Requirements

* A computer with **1 GB free RAM** (the app uses about 600 MB) and about 400 MB of disk.
* **Either** Python 3.10 to 3.13 **or** Docker Desktop / Docker Engine 24+ with Compose v2.
* A modern browser (Chrome, Edge, Firefox, Safari).
* Optional: Git, a Telegram account (alerts), Ollama (local LLaMA 3).

Check your Python:
```bash
python --version        # Windows (or: py --version)
python3 --version       # macOS / Linux
```

## 2. Run locally with Python

**Step 1. Unzip** `fraudlens_platform.zip`. You get a folder `fraudlens_platform` containing `run.py`, `app/`, `web/`, `artifacts/` (the trained model and data) and more.

**Step 2. Open a terminal in that folder.**
* Windows: open the folder in File Explorer, click the address bar, type `cmd`, press Enter.
* macOS: right-click the folder, “New Terminal at Folder”. Linux: open a terminal and `cd` into it.

**Step 3. Create an isolated environment** (recommended, keeps your system Python clean):
```bash
# Windows
python -m venv .venv
.venv\Scripts\activate
# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
```
Your prompt now starts with `(.venv)`.

**Step 4. Install the dependencies** (about 400 MB download, 1 to 3 minutes):
```bash
pip install -r requirements.txt
```
macOS only: if LightGBM later complains about `libomp`, run `brew install libomp`.

**Step 5. Start FraudLens:**
```bash
python run.py
```
Wait 10 to 20 seconds. You will see `FraudLens starting on http://127.0.0.1:8000` and then your browser opens. If it does not, open **http://127.0.0.1:8000** yourself.

**Step 6. What you should see.** The Command Center is already running: payments stream in, KPIs animate, the radar pulses, and the header shows `● Live`. Nothing needs to be started by hand. (Prefer a quiet start? `FRAUDLENS_MODE=off python run.py`.)

**Step 7. Stop it** with `Ctrl+C` in the terminal.

Handy variants:
```bash
PORT=9000 python run.py                  # another port   (Windows cmd: set PORT=9000 && python run.py)
FRAUDLENS_MODE=replay python run.py      # start on the 9-day held-out benchmark instead of live traffic
FRAUDLENS_OFFLINE=1 python run.py        # never call external APIs
```
Shortcuts: `run.sh` (macOS/Linux) and `run.bat` (Windows) do Steps 4 and 5 for you.

## 3. Run with Docker

**Option A: plain Docker**
```bash
docker build -t fraudlens .
docker run --rm -p 8000:7860 --name fraudlens fraudlens
```
Open http://localhost:8000. The container listens on 7860 inside; `-p 8000:7860` maps it. Add `-v fraudlens_data:/home/app/data` to keep the database between runs, and `-e FRAUDLENS_PASSWORD=yourpassword` to protect it.

**Option B: Docker Compose** (recommended)
```bash
cp .env.example .env          # Windows: copy .env.example .env   (edit if you like; every value is optional)
docker compose up --build -d
docker compose logs -f fraudlens        # Ctrl+C leaves logs; the app keeps running
```
Open http://localhost:8000. Check health with `docker compose ps` (should say `healthy` after about a minute).

Add-ons are separate **profiles**, so you only start what you need:
```bash
docker compose --profile kafka up -d --build       # + Apache Kafka (KRaft, single node)
docker compose --profile llm up -d --build         # + Ollama, then:  docker compose exec ollama ollama pull llama3
docker compose --profile kafka --profile llm up -d --build   # both
```
With the `kafka` profile set `KAFKA_BOOTSTRAP=kafka:9092` in `.env` and restart: `docker compose up -d`. With the `llm` profile the app already points at `http://ollama:11434`.

Stop: `docker compose down` (keeps data) or `docker compose down -v` (also deletes the database volume).

*Expected:* the image builds in 3 to 6 minutes the first time (it installs about 400 MB of Python packages). It runs as a non-root user and works on both Intel/AMD and ARM (Apple Silicon, Raspberry Pi, Oracle Ampere) machines.

## 4. First 10 minutes: verify every feature

Do these in order. Each line says what “working” looks like.

1. **Command Center** (opens by default). KPI cards count up; “Live decision stream” scrolls; radar pulses by city; header pill reads `Live · 8 tx/s · clock ×42`; the pill `Synced` is green. Open the page in a **second tab**: numbers match (that is the WebSocket sync).
2. **Traffic controls.** Drag the *Rate* slider to 40 and release: the pill changes. Click **⏪ Benchmark** (replays the 9 held-out days) then **● Live** again.
3. **Press 🎬** (top right) for the 9-step guided tour, or `Ctrl+K` to jump anywhere.
4. **Customer Pay.** Click **☕ Everyday payment**, then **Pay**: *Approved*. Click **📞 Scam caller** then **Pay**: *Step-up* or *Blocked* with reasons such as “first-time payee”, “screen-sharing app active”. In a step-up, enter any 6 digits and **Confirm**, or press **Cancel, this feels like a scam**.
5. **Free-API checks on the Pay page.** Type `BAD123` in *Payee IFSC* and Pay: a rule “Payee IFSC is invalid…” fires. Choose currency **USD**, amount 10: the card “Live checks” shows the FX conversion. Put `http://hdfc-secure-kyc.top/login` in *Note*: the link is flagged.
6. **Attack Lab.** Click **▶ Run every scenario once**: a table shows how many fraud steps were flagged per scenario. Launch **Mule ring** alone and watch the timeline.
7. **Case Workbench.** Open a case: gauge, “Why it was flagged”, rules, customer history, recommended action. Press `F`, `L` or `E`. Confirm a fraud: the payee’s reputation rises.
8. **Network.** After a mule ring, a ring appears on the right; click it to focus.
9. **Automation.** Six policy cards with switches and a live activity log. Within a minute you should see entries such as “Auto-cleared … step-up case(s)”.
10. **Investigate.** Click a recent customer chip: risk-over-time chart, stats, recent payments; click a payee to see fan-in.
11. **Model Lab.** PR-AUC about 0.92, recall at 1% false alarms about 97%. Drag the threshold sliders and watch recall, false alarms and ₹ saved change; **Apply to live system** sends the new thresholds immediately.
12. **Scam Scanner** and **Awareness Hub** (quiz, scam of the day), **Integrations** (status cards plus “Try it live”), **Settings & API** (curl example, Swagger at `/docs`).

API smoke test from a terminal:
```bash
curl -s localhost:8000/api/health
curl -s -X POST localhost:8000/v1/score -H 'Content-Type: application/json' \
  -d '{"sender_user_id":"U000123","payee_id":"PX000045","amount":25000,"remark":"safe account transfer","remote_access_app_active":1,"is_new_device":1,"device_age_days":0,"explain":true}'
```
The second call returns `"decision": "STEP_UP"` or `"BLOCK"`, a `risk_score`, `reasons` and `latency_ms` of a few milliseconds.

## 5. Run the automated tests
```bash
pip install -r requirements-dev.txt
python -m pytest -q -p no:warnings
```
Expected: **24 passed** in about 40 to 60 seconds. They cover the scoring API, the Pay and step-up flow, cases and feedback, the Attack Lab detecting at least 80% of fraud steps, the live stream (recall ≥ 80%, false alarms < 6%), automation, enrichment rules, the integration layer against fake servers, WebSocket pushes, the password gate, the replay loop, and that the live feature engine reproduces the training features.

## 6. Turn on the free integrations (all optional)

Set variables in `.env` (Docker) or in your shell before `python run.py`. Check the result on the **Integrations** page.

**IFSC, PIN code, IP intelligence, FX, phishing feed.** No keys. They work automatically when the machine has internet. Be aware that each provider has its own fair-use terms (for example ip-api.com’s free tier is for non-commercial use and limited to 45 requests/minute); read them before commercial use. Set `FRAUDLENS_OFFLINE=1` to disable all outbound calls.

**Telegram alerts (free).**
1. In Telegram, open **@BotFather**, send `/newbot`, follow the prompts, copy the **token**.
2. Send any message to your new bot.
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy the number at `"chat":{"id": ...}`.
4. Set `TELEGRAM_BOT_TOKEN=<token>` and `TELEGRAM_CHAT_ID=<id>`, restart, then **Automation → Alert channels → Send test alert**.

**Slack / Discord / Teams.** Create an *incoming webhook* for a channel and set `ALERT_WEBHOOK_URL=<url>`. (Discord: Channel settings → Integrations → Webhooks.) The same test button checks it.

**Google Safe Browsing (optional).** Create a free API key in Google Cloud and set `GOOGLE_SAFE_BROWSING_KEY`. The link checker then also asks Google.

**Local LLaMA 3 summaries (Ollama).** Install Ollama from ollama.com, run `ollama pull llama3`, keep it running. Open any case and press **✨ Rewrite with LLaMA 3**. Nothing leaves your machine, and the LLM only rephrases verified facts.

**Apache Kafka.** Compose: `docker compose --profile kafka up -d` and `KAFKA_BOOTSTRAP=kafka:9092`. Local Python app with Kafka in Docker: `KAFKA_BOOTSTRAP=localhost:9094`. Watch messages: `python scripts/kafka_consumer_demo.py --bootstrap localhost:9094 --topics fraud.alerts fraud.decisions`. The status pill turns green when connected.

Which large blocks trigger alerts is controlled on the **Automation** page (default: amount ≥ ₹20,000, at most 6 per minute).

## 7. Make it safe to expose
Before the app is reachable from the internet:
1. **Set a password:** `FRAUDLENS_PASSWORD=choose-a-long-passphrase`. The browser then asks for a login (any username, that password) and the WebSocket and API use the same session. `/api/health` stays open for load balancers.
2. **Use HTTPS.** Hosts in Part 8 provide it (Hugging Face, Caddy, Cloudflare). Never expose plain HTTP with real credentials.
3. Leave `FRAUDLENS_CORS` empty unless another website must call the API.
4. This is a **demo-grade** deployment: single process, SQLite, one shared password, no per-user roles. For production add proper identity, a managed database, and the scaling steps in `docs/ARCHITECTURE.md`.

## 8. Host it for free

### 8.1 Hugging Face Spaces (easiest, recommended)
Free tier: 2 vCPU, 16 GB RAM, public HTTPS URL, Docker supported. Sleeps after about 48 hours without visitors and wakes on the next visit. Storage is not persistent (the database resets on restart, which is fine for a demo).

1. Create an account at huggingface.co and a **write** access token (Settings → Access Tokens).
2. **New Space** → name `fraudlens` → SDK **Docker** → *Blank* → visibility Public (or Private) → Create.
3. On your computer:
   ```bash
   git lfs install
   git clone https://huggingface.co/spaces/<your-username>/fraudlens space
   cd space
   cp -r ../fraudlens_platform/. .          # copy everything, including hidden files such as .gitattributes
   cp deploy/huggingface/README.md README.md   # this file contains the Space settings (sdk: docker, app_port: 7860)
   git add -A
   git commit -m "FraudLens"
   git push                                  # use your username and the access token as the password
   ```
   (`.gitattributes` already tells Git LFS to store the two files larger than 10 MB, which Hugging Face requires.)
4. Open the **Logs** tab of the Space: you will see the image build (3 to 6 minutes), then `FraudLens starting`. When the status turns **Running**, the app appears under **App**.
5. **Settings → Variables and secrets → New secret:** add `FRAUDLENS_PASSWORD` (recommended for a public Space) and optionally `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`. Restart the Space.
6. Share the direct URL `https://<your-username>-fraudlens.hf.space`. **If you set a password, open this direct URL** (the login cookie is not sent when the app is embedded inside the huggingface.co page); or make the Space Private instead.

*If the build fails:* open Logs, find the first red error. The usual causes are a missing `README.md` front matter (step 3, line 5) or large files pushed without LFS.

### 8.2 Oracle Cloud “Always Free” VM (true 24/7, with your own HTTPS domain)
Oracle’s Always Free tier offers a small always-on Linux VM (including an ARM machine with up to 24 GB RAM). It needs a credit card for identity verification and is not charged while you stay inside the free limits; availability of the ARM shape varies by region.

1. Create the account, then **Compute → Instances → Create instance**. Choose Ubuntu 22.04, shape **VM.Standard.A1.Flex** (ARM, 2 OCPU / 8 GB is plenty) or an AMD micro shape if ARM is unavailable (the app needs about 600 MB, so prefer ARM or ≥1 GB RAM). Download the SSH key.
2. In **Networking → your VCN → Security List**, add ingress rules for TCP **80** and **443** from `0.0.0.0/0`.
3. SSH in: `ssh -i <key> ubuntu@<public-ip>` and install Docker:
   ```bash
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker $USER && newgrp docker
   sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT && sudo iptables -I INPUT -p tcp --dport 443 -j ACCEPT   # Ubuntu images on OCI also firewall the VM itself
   ```
4. Get a free name at **duckdns.org**: sign in, create `yourname`, and set its IP to the VM’s public IP.
5. Copy the project (`scp -r fraudlens_platform ubuntu@<ip>:~/` or `git clone` your repo), then:
   ```bash
   cd fraudlens_platform
   cp .env.example .env && nano .env          # set FRAUDLENS_PASSWORD=...  (and Telegram if you want)
   sed -i 's/yourname.duckdns.org/yourname.duckdns.org/' deploy/oracle/Caddyfile   # put YOUR duckdns name here
   docker compose -f docker-compose.yml -f deploy/oracle/docker-compose.caddy.yml up -d --build
   ```
6. Visit `https://yourname.duckdns.org`. Caddy obtains a Let’s Encrypt certificate automatically on the first request (give it a minute). The override file needs Compose v2.24 or newer (`docker compose version`).
7. Updating later: upload the new files, then run the same `up -d --build`.

### 8.3 Share your own laptop instantly (no account): Cloudflare Tunnel
Good for a demo to a friend or interviewer while your laptop is on.
```bash
# with FraudLens already running on port 8000 and FRAUDLENS_PASSWORD set
cloudflared tunnel --url http://localhost:8000
```
(Install `cloudflared` from the Cloudflare downloads page or `brew install cloudflared`.) It prints a `https://something.trycloudflare.com` address that proxies WebSockets. The link stops working when you close the command.

### 8.4 Why not other free tiers?
Free plans on Render, Railway and Koyeb typically give 512 MB or less, or sleep within minutes, which is not enough for the model plus the live stream (about 600 MB). Google Cloud Run’s free allowance would be consumed quickly by an always-on generator and would pause the simulator when it scales to zero. They work on paid or larger plans using the same Dockerfile.

## 9. Day-to-day operation
* **Modes.** Top bar: `● Live` (endless simulated stream with attacks), `⏪ Benchmark` (replays the 9 held-out days to measure accuracy), `⏸` (pause). Start-up mode: `FRAUDLENS_MODE`. Rate and attack frequency: sliders, or `LIVE_RATE`, `LIVE_ATTACKS_PER_MIN`.
* **Reset the demo.** Stop the app, delete `fraudlens.db` (Docker: `docker compose down -v`), start again.
* **Thresholds.** Model Lab (what-if, then apply) or Automation → Threshold advisor.
* **Back up.** Copy `fraudlens.db` (or `/home/app/data/fraudlens.db` in the container). `GET /v1/export/decisions.csv` downloads recent decisions; `GET /v1/feedback/export` downloads analyst labels.
* **Retrain** (about 2 minutes, about 2 GB RAM; needs the training dataset parquet from the separate `fraudlens_dataset` package):
  ```bash
  python scripts/train.py --data path/to/fraudlens_transactions.parquet
  python scripts/train.py --data path/to/fraudlens_transactions.parquet --feedback feedback.csv   # fold in analyst labels
  ```
  This rewrites the files in `artifacts/`; restart the app afterwards.
* **Use your own payments.** Send them to `POST /v1/score` (see Swagger at `/docs`). Only `sender_user_id`, `payee_id` and `amount` are required; unknown payees are registered on the fly, unknown senders get HTTP 404. To use real customers, extend `artifacts/users.csv`/`payees.csv` and retrain on your own labelled history. The shipped model was trained on **synthetic** data.

## 10. Troubleshooting

| Symptom | Fix |
|---|---|
| `python` not found (Windows) | Install Python from python.org, tick “Add python.exe to PATH”, reopen the terminal; or use `py -m venv .venv`. |
| `pip install` fails building a package | Use Python 3.10 to 3.13 and upgrade pip: `python -m pip install --upgrade pip`. |
| macOS: `OSError: libomp` / LightGBM load error | `brew install libomp`. |
| Port 8000 already in use | `PORT=9000 python run.py` (Windows: `set PORT=9000` first). |
| Page shows “Reconnecting…” | The WebSocket is blocked. Behind a proxy enable WebSocket upgrade for `/ws`. Locally, check nothing else uses the port. |
| Browser asks for a login | `FRAUDLENS_PASSWORD` is set. Enter any username and that password. |
| HTTP 401 from curl | Add `-u any:yourpassword`. |
| Start-up takes long | Normal: 10 to 20 s to load models and state. On very slow disks up to a minute. |
| Container shows `unhealthy` | `docker compose logs fraudlens`; the first start needs up to 90 s (the health check allows for it). |
| Integrations show “error” or “paused” | No internet or the provider is rate-limiting; the circuit breaker retries after 60 s. Set `FRAUDLENS_OFFLINE=1` for a quiet offline demo. |
| Telegram test says `error: HTTP 400/401` | Wrong token or chat id; message your bot first, then re-read `getUpdates`. |
| Out of memory | Needs about 600 MB; close other apps or choose a larger host. |
| Everything looks too fast / dates look odd | Live mode uses a **simulated clock** (shown in the header). See `docs/ARCHITECTURE.md`. |

## Appendix: API quick reference
Interactive docs: `/docs` (Swagger) and `/redoc`.

| Group | Endpoints |
|---|---|
| Scoring | `POST /v1/score`, `POST /v1/pay`, `POST /v1/stepup/verify`, `POST /v1/events/credit` |
| Live | `GET/POST /v1/mode`, `GET /v1/stats`, `GET /v1/series`, `GET /v1/heatmap`, `WS /ws` |
| Cases | `GET /v1/cases`, `GET /v1/cases/{id}`, `POST /v1/cases/{id}/action`, `POST /v1/cases/{id}/narrative`, `GET /v1/feedback/export`, `GET /v1/export/decisions.csv` |
| Investigation | `GET /v1/search`, `GET /v1/users/{id}`, `/v1/users/{id}/timeline`, `GET /v1/payees/{id}`, `GET /v1/graph` |
| Automation | `GET /v1/automation`, `PUT /v1/automation/{rule}`, `GET /v1/calibration` |
| Model | `GET /v1/model/metrics`, `/v1/model/threshold`, `/v1/model/drift`, `GET/PUT /v1/config`, `GET /v1/rules`, `POST /v1/scan-text` |
| Integrations | `GET /v1/integrations`, `/v1/enrich/ip`, `/v1/enrich/ifsc/{code}`, `/v1/enrich/pincode/{pin}`, `/v1/enrich/fx`, `POST /v1/enrich/url`, `POST /v1/alerts/test` |
| Lab | `GET /v1/lab/scenarios`, `POST /v1/lab/attack` |
