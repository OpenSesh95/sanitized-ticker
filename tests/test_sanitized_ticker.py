"""Pins for the sanitization boundary: suppression, the coverage
threshold gate, group mapping, the two-bases rule, and — the point
of the tool — that non-allowlisted fields cannot reach the view.

Runs under pytest or plain:  python3 tests/test_sanitized_ticker.py
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import render  # noqa: E402
import sanitized_ticker as ticker  # noqa: E402

NOW = datetime(2026, 1, 8, 12, 0, tzinfo=timezone.utc)


def ev(hours_ago=1, **kw):
    base = {"ts": (NOW - timedelta(hours=hours_ago))
            .strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "worker-a", "category": "batch",
            "state": "completed", "kind": "job"}
    base.update(kw)
    return base


def test_suppress_boundaries():
    assert ticker.suppress(0) == "<5"
    assert ticker.suppress(4) == "<5"
    assert ticker.suppress(5) == 5
    assert ticker.suppress(1000) == 1000


def test_group_statuses_at_threshold_edges():
    groups = ticker.build_groups({}, {})
    assert all(v["status"] == "UNCOVERED" for v in groups.values())
    groups = ticker.build_groups({"job": 24}, {})
    assert groups["interactive"]["status"] == "BELOW-THRESHOLD"
    assert "share_of_classified" not in groups["interactive"]
    groups = ticker.build_groups({"job": 25}, {})
    assert groups["interactive"]["status"] == "COVERED"
    assert groups["interactive"]["share_of_classified"] == 1.0


def test_group_mapping_counts_each_category_once():
    counts = {"deterministic": 30, "interactive": 10, "job": 20,
              "batch": 40, "api": 50, "local": 60}
    groups = ticker.build_groups(counts, {})
    assert groups["interactive"]["events"] == 30
    assert groups["batch"]["events"] == 40
    assert groups["api"]["events"] == 50
    assert groups["local"]["events"] == 60
    assert groups["deterministic"]["events"] == 30
    shares = sum(v["share_of_classified"] for v in groups.values()
                 if v["status"] == "COVERED")
    assert abs(shares - 1.0) < 0.01


def test_external_line_never_blends():
    feed = {"interactive": {"text": "1.2M units", "source": "provider",
                            "as_of": "2026-01-01", "grain": "cycle-to-date"}}
    groups = ticker.build_groups({"job": 100}, feed)
    assert groups["interactive"]["external_line"]["text"] == "1.2M units"
    assert groups["interactive"]["share_of_classified"] == 1.0  # own basis
    groups = ticker.build_groups({"job": 100}, {})
    assert groups["interactive"]["external_line"] is None


def test_non_allowlisted_fields_cannot_leak():
    marker = "DO-NOT-PUBLISH-THIS"
    events = [ev(event_id=f"evt-{i}", payload=marker, name=marker,
                 path=f"/private/{marker}", note=marker)
              for i in range(10)]
    view = ticker.materialize(events, now=NOW)
    blob = json.dumps(view)
    assert marker not in blob
    assert "evt-0" not in blob          # ids dedupe, never emit
    assert "/private" not in blob
    assert view["scale"]["events_trailing_window"] == 10


def test_dedupe_exclusion_and_window():
    events = ([ev(event_id="dup")] * 3
              + [ev(source="test-suite") for _ in range(7)]
              + [ev(hours_ago=200) for _ in range(9)]   # outside window
              + [ev() for _ in range(6)])
    view = ticker.materialize(events, now=NOW)
    assert view["scale"]["events_trailing_window"] == 7   # 1 dup + 6
    assert view["group_coverage"]["excluded_events"] == 7
    assert "test-suite" not in json.dumps(view["sources"])


def test_small_cells_and_bucketing():
    events = [ev(hours_ago=1) for _ in range(3)] + \
             [ev(hours_ago=2, source="worker-b") for _ in range(6)]
    view = ticker.materialize(events, now=NOW)
    assert view["sources"] == {"worker-b": 6}     # 3-count source withheld
    assert view["daily"]["2026-01-08"] == 9
    assert set(view["event_rates_per_hour"]) <= {"10:00", "11:00"}
    assert view["event_rates_per_hour"]["11:00"] == "<5"
    # no raw event timestamp anywhere except the as_of stamp
    assert "T11:00:00" not in json.dumps(view)


def test_usage_sums_only():
    events = [ev(units_in=10, units_out=4) for _ in range(6)]
    view = ticker.materialize(events, now=NOW)
    assert view["usage"] == {"metered_events": 6,
                             "units_in_trailing_window": 60,
                             "units_out_trailing_window": 24}


def test_render_escapes_and_shows_staleness():
    view = ticker.materialize([ev() for _ in range(30)], now=NOW)
    view["groups"]["batch"]["external_line"] = {
        "text": "<script>alert(1)</script>", "source": "x",
        "as_of": "2026-01-01", "grain": "daily"}
    page = render.render(view)
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page
    assert "STALE" in page and view["as_of"] in page


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError as exc:
                failures += 1
                print(f"FAIL {name}: {exc}")
    sys.exit(1 if failures else 0)
