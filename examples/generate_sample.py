#!/usr/bin/env python3
"""Write synthetic sample events (relative to now) to stdout as JSONL.

Deterministic shape, invented labels, and a payload field on every
event — to demonstrate that payloads never reach the view.
"""
import json
import random
import sys
from datetime import datetime, timedelta, timezone

rng = random.Random(42)
now = datetime.now(timezone.utc)
sources = ["worker-a", "worker-b", "worker-c", "scheduler"]
categories = ["interactive", "job", "batch", "api", "local", "deterministic"]
states = ["completed", "completed", "completed", "started", "failed"]

for i in range(600):
    ts = now - timedelta(hours=rng.uniform(0, 160))
    event = {
        "ts": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "event_id": f"sample-{i}",
        "source": rng.choice(sources),
        "category": rng.choice(categories),
        "state": rng.choice(states),
        "kind": rng.choice(["job", "check", "sync"]),
        "units_in": rng.randint(50, 900),
        "units_out": rng.randint(10, 400),
        "payload": "synthetic payload — must never appear in the view",
    }
    if i % 97 == 0:  # a trickle of test traffic, excluded by prefix
        event["source"] = "test-suite"
    print(json.dumps(event))
sys.stderr.write("600 synthetic events\n")
