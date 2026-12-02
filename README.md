# FraudLens: real-time payment fraud prevention platform (v2)

A complete full-stack project: every payment is scored **before money moves** (approve / step-up / block) in about a millisecond, streamed live to
a dashboard over WebSocket, explained in plain language, investigated in a case workbench, and handled automatically by policy automation. It runs on a laptop, in Docker, and on free hosting.

```bash
pip install -r requirements.txt && python run.py          # http://127.0.0.1:8000  (live traffic starts by itself)
docker compose up --build -d                              # or: Docker, http://localhost:8000
```
**Step-by-step setup, testing and free hosting: [docs/SETUP.md](docs/SETUP.md)** · architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

## What is inside
| Area | Highlights |
|---|---|
| **Real time** | Endless live stream with attack episodes (simulated clock keeps customer behaviour realistic), 9-day benchmark replay, WebSocket push of every payment and a stats snapshot each second, so all open tabs stay identical. |
| **AI / ML** | LightGBM on 57 past-only features from one streaming feature engine (same code for training and serving), seven policy rules, exact per-feature reasons, mule-ring graph analysis, drift monitor (PSI), cost-optimal thresholds with a what-if explorer and a live threshold advisor, text models for payment notes and scam messages. |
| **Automation** | Six policies run on their own: auto-clear verified step-ups, SLA escalation, large-block alerts, auto-report mule hubs, drift guard, digests. Audit-logged, live, switchable. Self-pruning database for 24×7 hosts. |
| **Free APIs** | IFSC bank directory (Razorpay), IP intelligence (ip-api), PIN code lookup, FX rates (Frankfurter), OpenPhish feed plus offline link heuristics, optional Google Safe Browsing, Telegram and Slack/Discord/Teams alerts, local LLaMA 3 via Ollama. All cached, circuit-broken and optional. |
| **UI (12 pages)** | Command Center with geo radar, sparklines, heat-map · Investigate (customer and payee 360) · Customer Pay simulator with step-up challenge and live API checks · Attack Lab · Case Workbench · Network graph · Automation Center · Model Lab · Scam Scanner · Integrations · Awareness Hub (scam guide, quiz, reporting help) · Settings and API. Light/dark theme, Ctrl+K command palette, notification bell with optional sound, guided tour, responsive layout. |
| **Ops** | Dockerfile (amd64 and arm64, non-root, health check), Compose with optional Kafka and Ollama profiles, optional password gate, GitHub Actions CI, Hugging Face Spaces and Oracle Cloud deploy files, REST API with Swagger at `/docs`. |

## Measured results
Held-out test period (9 days, 136,441 payments, never used for training or thresholds):

| Measure | Value |
|---|---|
| PR-AUC (observed labels / simulator truth) | 0.921 / 0.979 |
| ROC-AUC · recall at 1% false alarms | 0.988 · 96.9% |
| Operating point (step-up 1%, block 30%) | 97.2% of fraud flagged, 89.6% blocked outright, 1.2–1.6% of genuine payments challenged |
| Whole period through the running platform | 97.2% flagged; 98.2% of fraud rupees prevented (assuming a step-up stops 70% of fraud) |
| Latency per decision (one CPU core) | p50 ≈ 0.2 ms, p95 ≈ 0.5 ms |
| 2.5-minute live soak test (25 payments/s, 15 attacks/min) | 0 errors; ≈1.1% of genuine payments flagged; all simulated attack episodes flagged; ≈83% alert precision; memory steady (~520 MB) |

**How to read these.** The data is synthetic; Attack Lab and live attack episodes use the same attacker recipes the model trained on; simulated fraud is easier than real fraud;
and about 3% of fraud is deliberately unlabelled, which caps measurable precision. The numbers show the platform works end to end; they are not real-world accuracy.

## Tests
`pip install -r requirements-dev.txt && python -m pytest -q` runs **25 tests** (also verified inside a clean virtual environment with the pinned requirements). A headless-browser
script exercised all 12 pages and 37 UI interactions (navigation, WebSocket sync, theme, palette, mode switch, Pay with IFSC/FX checks, Investigate, Automation, Integrations,
Awareness quiz, tour, cases, lab, model, scanner).

## Honest limits
* **Not run in my build environment:** Docker build/run, the GitHub workflow, Hugging Face / Oracle deployment, a real Kafka broker, Ollama, and live calls to third-party APIs (those were tested against local fake servers; the code degrades gracefully when a service is unreachable). Each is documented with the expected outcome in docs/SETUP.md.
* The UI was verified with a headless DOM test, not by eye in a browser. The radar, network graph and styling are visually unchecked.
* Demo-grade security: one optional shared password, single process, SQLite, no per-user roles. See docs/SETUP.md part 7 and docs/ARCHITECTURE.md for the production path (Kafka consumer group, Redis state, PostgreSQL, real identity).
* Third-party APIs have their own terms (for example ip-api.com’s free tier is for non-commercial use). Check them before commercial use.
* Retraining uses the separate synthetic dataset package (`fraudlens_dataset`). To protect real customers you must train on your own labelled history.

## Layout
```
run.py  Dockerfile  docker-compose.yml  requirements*.txt  .env.example  .github/workflows/ci.yml
app/        engine · pipeline · model · rules · explain · graph · automation · live · replay · lab · integrations · store · hub · bridge · main (FastAPI)
web/        index.html · style.css · app.js · pages2.js · boot.js        (no build step, no CDN)
scripts/    train.py (rebuild the model) · kafka_consumer_demo.py
artifacts/  trained model, engine state snapshot, held-out demo events, metrics, users/payees, text corpus
deploy/     huggingface/README.md (Space config) · oracle/ (Caddy HTTPS overlay)
docs/       SETUP.md (step by step) · ARCHITECTURE.md
tests/      test_platform.py · test_v2.py · test_integrations.py
```
