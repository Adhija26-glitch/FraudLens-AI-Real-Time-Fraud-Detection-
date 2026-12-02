"""Optional Kafka bridge. If KAFKA_BOOTSTRAP is set (and kafka-python is installed) every decision, alert and analyst label is also
published to Apache Kafka (topics fraud.decisions, fraud.alerts, analyst.feedback), keyed by sender account so per-account ordering is
preserved. The connection is made in the background, so a missing broker never delays start-up. Without Kafka an in-process bus plays the same role."""
import json, threading
from .config import KAFKA_BOOTSTRAP


class KafkaBridge:
    def __init__(self):
        self.enabled = False; self.error = ""; self.sent = 0; self.p = None
        if not KAFKA_BOOTSTRAP: self.error = "KAFKA_BOOTSTRAP not set (running with the in-process event bus)"; return
        self.error = f"connecting to {KAFKA_BOOTSTRAP} ..."; threading.Thread(target=self._connect, daemon=True).start()

    def _connect(self):
        try:
            from kafka import KafkaProducer
            self.p = KafkaProducer(bootstrap_servers=KAFKA_BOOTSTRAP, acks="all", linger_ms=20, retries=3,
                                   value_serializer=lambda v: json.dumps(v, default=str).encode(), key_serializer=lambda k: str(k).encode())
            self.enabled = True; self.error = "connected"
        except Exception as e:
            self.error = f"Kafka unavailable: {type(e).__name__}: {str(e)[:100]}"

    def publish(self, topic, key, value):
        if not self.enabled: return
        try: self.p.send(topic, key=key, value=value); self.sent += 1
        except Exception as e: self.error = str(e)[:100]; self.enabled = False

    def status(self):
        return dict(enabled=self.enabled, bootstrap=KAFKA_BOOTSTRAP or None, sent=self.sent, note=self.error or "connected")
