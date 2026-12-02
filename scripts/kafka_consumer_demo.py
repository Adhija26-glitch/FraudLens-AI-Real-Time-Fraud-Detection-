#!/usr/bin/env python3
"""Watch FraudLens topics when running with KAFKA_BOOTSTRAP set.  pip install kafka-python
   python scripts/kafka_consumer_demo.py --topics fraud.alerts fraud.decisions"""
import argparse, json
from kafka import KafkaConsumer
ap = argparse.ArgumentParser(); ap.add_argument("--bootstrap", default="localhost:9092")
ap.add_argument("--topics", nargs="+", default=["fraud.alerts"]); ap.add_argument("--group", default="fraudlens-demo"); a = ap.parse_args()
c = KafkaConsumer(*a.topics, bootstrap_servers=a.bootstrap, group_id=a.group, auto_offset_reset="latest", value_deserializer=lambda b: json.loads(b.decode()))
print("listening on", a.topics)
for m in c:
    v = m.value; print(f"[{m.topic}] p{m.partition} key={m.key.decode() if m.key else None} {v.get('decision')} score={v.get('score')} amount={v.get('amount')} {v.get('pattern') or ''}")
