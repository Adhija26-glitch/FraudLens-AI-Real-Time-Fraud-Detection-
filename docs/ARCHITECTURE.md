# FraudLens architecture

```
                         ┌──────────────────────────── browser (any number of tabs) ────────────────────────────┐
                         │  Command Center · Investigate · Pay · Attack Lab · Cases · Network · Automation …     │
                         └───────▲───────────────────────────────▲──────────────────────────────────────────────┘
                                 │ WebSocket push (txn, stats 1/s, alerts, automation, mode)    │ REST /v1/*
 ┌───────────────┐   ┌───────────┴───────────┐   ┌─────────────────────────────────────────────┴───────────────┐
 │ Traffic       │   │ Hub (fan-out)         │   │ FastAPI                                                      │
 │  live stream  ├──▶│ + optional Kafka      │◀──┤  /v1/score  /v1/pay  /v1/stepup/verify  /v1/cases …         │
 │  replay       │   │  fraud.decisions      │   └──────────────▲──────────────────────────────────────────────┘
 │  attack lab   │   │  fraud.alerts         │                  │
 │  your API     │   │  analyst.feedback     │      ┌───────────┴────────────┐
 └──────┬────────┘   └───────────────────────┘      │ Platform.score()       │
        │ events                                    │ 1 normalise            │      ┌─────────────────────────┐
        └──────────────────────────────────────────▶│ 2 FeatureEngine (past) │◀────▶│ Free-API enrichment     │
                                                    │ 3 LightGBM probability │      │ IFSC · IP · links · FX  │
                                                    │ 4 policy rules R1–R7   │      │ (cached, fail-safe)     │
                                                    │ 5 ALLOW/STEP_UP/BLOCK  │      └─────────────────────────┘
                                                    │ 6 reasons + case       │
                                                    └───────┬─────────┬──────┘
                                         SQLite (decisions, │         │ Automation engine (every 3 s)
                                         cases, feedback,   │         │  auto-clear · SLA · alerts · mule hubs · drift · digest
                                         audit, config)  ◀──┘         └──▶ Telegram / webhook / in-app bell
```

## Real-time path
1. A payment arrives from the live generator, the benchmark replay, the Attack Lab, the Pay page or `POST /v1/score`.
2. `FeatureEngine.compute()` builds 57 past-only features from in-memory sliding windows (sender velocity, payee fan-in, device sharing, amount baseline, travel speed, payee reputation, minutes since money arrived). The same class is replayed over the dataset to build the training matrix, so training and serving cannot drift apart.
3. LightGBM returns a fraud probability; deterministic rules add safety nets (reported payee, brute-force PIN on a new device, screen-sharing on a first-time payment, rapid-fire attempts, invalid IFSC, suspicious/known-phishing link). The final action is the strictest of model and rules.
4. The result is committed to state (balances, windows, reputation), stored in SQLite, and pushed to the Hub, which fans it out to every WebSocket client. A ticker pushes a stats snapshot once per second, so all tabs show identical numbers.
5. STEP_UP and BLOCK create a case with plain-language reasons (exact tree contributions), an inferred pattern and a recommended action.

## Simulated clock
The 20,000 simulated customers pay about 0.19 times per second in the training data. To keep every customer's behaviour realistic at demo speed, live mode runs a **simulated clock** that is faster than the wall clock by `rate / 0.19`. Attack episodes are timed on that same clock. At `LIVE_RATE=0.2` the clock runs at 1× (true real time, one payment every ~5 s).

## Automation (src: `app/automation.py`)
Every 3 s: auto-clear verified low-risk step-ups; escalate cases past SLA; alert on large blocks (de-duplicated, rate-limited); auto-report forwarding mule hubs found by the graph; warn on score drift (PSI); optional periodic digest. Each action is written to the audit table, pushed live to the UI and available at `GET /v1/automation`. A threshold advisor re-optimises the cost model on recent labelled decisions and *suggests* thresholds; it never changes them by itself.

## Integrations (src: `app/integrations.py`)
Every external call is cached, time-limited (3 s) and behind a circuit breaker that pauses a failing service for 60 s. With `FRAUDLENS_OFFLINE=1` or no internet the platform falls back to local checks (IFSC format, link heuristics, static FX table).

## Scaling beyond one process
* **Kafka**: set `KAFKA_BOOTSTRAP`; decisions, alerts and labels are published keyed by sender account. To scale scoring, run several workers as one consumer group on `transactions.raw` (partition by sender so each customer's state lives in one worker).
* **State**: move the sliding windows from process memory to Redis (same keys: sender, device, payee) so workers can share them.
* **Storage**: replace SQLite with PostgreSQL; the `Store` class is the only module that touches it.
* **Model**: retrain with `python scripts/train.py` (about 2 minutes); fold analyst labels in with `--feedback`.
