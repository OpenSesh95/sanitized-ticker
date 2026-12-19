#!/usr/bin/env python3
"""Sanitized Ticker — a sanitized materialization bridge.

Turns a raw event stream into a publishable aggregate view.
The bridge is the ONLY path from raw events to the view, and
its transform set is the auditable surface:

- ALLOWLIST SELECTION: only counts, rates, shares, enumerated
  states, and aggregate usage totals are computed. Payloads,
  names, paths, pointers, and free text are never selected,
  so they cannot leak. An event id, if present, is used only
  to deduplicate counting and is never emitted.
- SMALL-CELL SUPPRESSION: any counter below the small-cell
  threshold (default 5) renders as the string "<5".
- TIME BUCKETING: rates at hour grain, counters at day grain;
  no raw event timestamps anywhere in the view.
- COVERAGE HONESTY: a group below the coverage threshold
  prints a coverage statement instead of a share, so a thin
  slice never reads as a measured proportion.
- TWO BASES, NEVER BLENDED: figures computed from your event
  stream and lines imported from an external feed keep their
  own source, as-of stamp, and grain. They are displayed side
  by side, never summed.
- STALENESS: the view carries an "as_of" stamp and never
  implies it is fresher than its materialization.

Generic event schema (JSONL, one event per line; every field
optional except "ts"):

    {"ts": "2026-01-01T12:00:00Z",   # ISO-8601, UTC assumed
     "event_id": "evt-123",          # dedupe only, never emitted
     "source": "worker-a",           # generic label; published
                                     # only if its count clears
                                     # the small-cell threshold
     "category": "batch",            # mapped to a group via config
     "state": "completed",           # enumerated state label
     "kind": "job",                  # enumerated kind label
     "units_in": 120, "units_out": 45}  # usage, summed only

Any other fields in the input are ignored by construction:
the code below reads only the fields named above.

No third-party dependencies. Python 3.10+.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

SMALL_CELL = 5
COVERAGE_THRESHOLD = 25
WINDOW_HOURS = 168          # trailing 7 days
EXCLUDE_PREFIXES = ("test",)  # sources starting with these are excluded

# Example grouping: raw category labels -> published groups.
# Override with --config (see config/groups.example.json).
# Choose group and source labels you are willing to publish.
DEFAULT_GROUPS = {
    "interactive": ("interactive", "job"),
    "batch": ("batch",),
    "api": ("api",),
    "local": ("local",),
    "deterministic": ("deterministic",),
}
DEFAULT_STATEMENTS = {
    # Per-group explanation printed when a group is uncovered or
    # below threshold. Override in config; keep them honest.
}


def suppress(n: int, small_cell: int = SMALL_CELL):
    """Small-cell suppression: counts below the threshold never print."""
    return n if n >= small_cell else f"<{small_cell}"


def build_groups(category_counts: dict, external_feed: dict | None = None,
                 groups: dict | None = None,
                 statements: dict | None = None,
                 coverage_threshold: int = COVERAGE_THRESHOLD,
                 small_cell: int = SMALL_CELL) -> dict:
    """Pure: raw category counts -> published group entries.

    Threshold-gated: a group with zero events is UNCOVERED, a
    group below the coverage threshold is BELOW-THRESHOLD (no
    share printed), otherwise COVERED with its share of all
    classified events. External feed lines attach verbatim with
    their own basis and never enter the share arithmetic.
    """
    groups = groups or DEFAULT_GROUPS
    statements = statements or DEFAULT_STATEMENTS
    external_feed = external_feed or {}
    classified_n = sum(category_counts.values())
    out = {}
    for group, categories in groups.items():
        n = sum(category_counts.get(c, 0) for c in categories)
        entry = {"events": suppress(n, small_cell),
                 "source": "event stream category",
                 "external_line": external_feed.get(group)}
        if n == 0:
            entry.update(status="UNCOVERED",
                         statement=statements.get(
                             group, "no source covers this group"))
        elif n < coverage_threshold:
            entry.update(status="BELOW-THRESHOLD",
                         statement=statements.get(
                             group,
                             "presence below the coverage threshold; "
                             "share withheld"))
        else:
            entry.update(status="COVERED",
                         share_of_classified=round(n / classified_n, 3)
                         if classified_n else None)
        out[group] = entry
    return out


def _parse_ts(raw) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _top(counter: Counter, limit: int, small_cell: int) -> dict:
    return {k: suppress(v, small_cell)
            for k, v in counter.most_common(limit) if v >= small_cell}


def materialize(events, now: datetime | None = None,
                groups: dict | None = None,
                statements: dict | None = None,
                external_feed: dict | None = None,
                exclude_prefixes=EXCLUDE_PREFIXES,
                window_hours: int = WINDOW_HOURS,
                coverage_threshold: int = COVERAGE_THRESHOLD,
                small_cell: int = SMALL_CELL) -> dict:
    """Aggregate raw events into the sanitized view.

    Only allowlisted fields are read (ts, event_id for dedupe,
    source, category, state, kind, units_in, units_out).
    Events outside the trailing window, with unparseable
    timestamps, or from an excluded source prefix are dropped
    before counting; the excluded mass is reported, not hidden.
    """
    groups = groups or DEFAULT_GROUPS
    now = now or datetime.now(timezone.utc)
    window_start = now - timedelta(hours=window_hours)
    day_start = now - timedelta(hours=24)
    today = now.strftime("%Y-%m-%d")

    seen_ids = set()
    total = total24 = today_n = excluded = raw_in_window = 0
    by_source, by_category, by_state, by_kind = (Counter() for _ in range(4))
    by_source24, by_category24 = Counter(), Counter()
    hourly = Counter()          # (date, hour) -> count
    metered = units_in = units_out = 0

    for ev in events:
        if not isinstance(ev, dict):
            continue
        ts = _parse_ts(ev.get("ts"))
        if ts is None or ts < window_start or ts > now:
            continue
        eid = ev.get("event_id")
        if eid is not None:
            if eid in seen_ids:
                continue
            seen_ids.add(eid)
        raw_in_window += 1
        source = str(ev.get("source") or "unset")
        if any(source.startswith(p) for p in exclude_prefixes):
            excluded += 1
            continue
        category = str(ev.get("category") or "")
        total += 1
        if ts.strftime("%Y-%m-%d") == today:
            today_n += 1
        by_source[source] += 1
        by_category[category] += 1
        by_state[str(ev.get("state") or "unset")] += 1
        by_kind[str(ev.get("kind") or "unset")] += 1
        hourly[(ts.strftime("%Y-%m-%d"), ts.strftime("%H"))] += 1
        if ev.get("units_in") is not None or ev.get("units_out") is not None:
            metered += 1
            units_in += int(ev.get("units_in") or 0)
            units_out += int(ev.get("units_out") or 0)
        if ts >= day_start:
            total24 += 1
            by_source24[source] += 1
            by_category24[category] += 1

    classified = {k: v for k, v in by_category.items() if k}
    classified_n = sum(classified.values())
    unclassified_n = by_category.get("", 0)
    known = {c for cats in groups.values() for c in cats}
    other = {k: v for k, v in classified.items() if k not in known}

    days = sorted({d for d, _ in hourly})[-7:]
    hours = sorted(hourly)[-24:]
    tot24 = sum(v for k, v in by_category24.items() if k) or 1

    return {
        "as_of": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "staleness": {
            "materialized_by": "sanitized_ticker.py (run on your schedule)",
            "discipline": "every page prints this materialization's "
                          "age live; an age over 2h reads STALE",
        },
        "scale": {
            "events_trailing_window": suppress(total, small_cell),
            "window_hours": window_hours,
            "events_today": suppress(today_n, small_cell),
            "active_sources": suppress(len(by_source), small_cell),
            "active_categories": suppress(len(classified), small_cell),
        },
        "groups": build_groups(classified, external_feed, groups,
                               statements, coverage_threshold, small_cell),
        "group_coverage": {
            "classified_events": suppress(classified_n, small_cell),
            "unclassified_events": suppress(unclassified_n, small_cell),
            "unclassified_share": (round(unclassified_n / total, 3)
                                   if total else None),
            "threshold": coverage_threshold,
            "mapping": {k: list(v) for k, v in groups.items()},
            "other_categories": _top(Counter(other), 12, small_cell),
            "raw_window_events": suppress(raw_in_window, small_cell),
            "excluded_events": suppress(excluded, small_cell),
            "note": "excluded sources are dropped before counting and "
                    "the excluded mass prints above. Two bases, never "
                    "blended: event-stream figures here; external "
                    "lines carry their own as-of and grain.",
        },
        "sources": _top(by_source, 12, small_cell),
        "kinds": _top(by_kind, 10, small_cell),
        "states": {k: suppress(v, small_cell)
                   for k, v in by_state.most_common()},
        "heatmap": {d: [suppress(hourly.get((d, f"{h:02d}"), 0), small_cell)
                        for h in range(24)] for d in days},
        "daily": {d: suppress(sum(c for (dd, _), c in hourly.items()
                                  if dd == d), small_cell) for d in days},
        "window_24h": {
            "events": suppress(total24, small_cell),
            "category_shares": {
                k: round(v / tot24, 3)
                for k, v in Counter(
                    {k: v for k, v in by_category24.items() if k}
                ).most_common() if v >= small_cell},
            "sources": _top(by_source24, 12, small_cell),
        },
        "event_rates_per_hour": {
            h + ":00": suppress(hourly[(d, h)], small_cell)
            for d, h in hours},
        "usage": {
            "metered_events": suppress(metered, small_cell),
            "units_in_trailing_window": units_in,
            "units_out_trailing_window": units_out,
        },
        "exclusions": "sources matching the exclude prefixes "
                      f"{list(exclude_prefixes)} are dropped before counting",
        "sanitization": "allowlist selection · small-cell suppression "
                        f"(<{small_cell}) · hour/day bucketing · "
                        "counts/states/rates/shares only",
    }


def load_events(path: Path) -> list:
    text = path.read_text()
    if path.suffix == ".json":
        data = json.loads(text)
        return data if isinstance(data, list) else data.get("events", [])
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input", required=True,
                    help="events file (.jsonl, or .json list)")
    ap.add_argument("--output", default="view.json",
                    help="where to write the sanitized view")
    ap.add_argument("--config",
                    help="JSON: {groups, statements, exclude_prefixes, "
                         "window_hours, coverage_threshold, small_cell}")
    ap.add_argument("--external-feed",
                    help="JSON list of {group, text, source, as_of, grain} "
                         "lines displayed beside, never blended into, "
                         "event-stream figures")
    ap.add_argument("--now", help="ISO-8601 materialization time "
                                  "(default: current UTC; pin it for "
                                  "reproducible runs and tests)")
    args = ap.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text()) if args.config else {}
    feed = {}
    if args.external_feed:
        feed = {e["group"]: e
                for e in json.loads(Path(args.external_feed).read_text())}
    view = materialize(
        load_events(Path(args.input)),
        now=_parse_ts(args.now) if args.now else None,
        groups=cfg.get("groups"), statements=cfg.get("statements"),
        external_feed=feed,
        exclude_prefixes=tuple(cfg.get("exclude_prefixes",
                                       EXCLUDE_PREFIXES)),
        window_hours=cfg.get("window_hours", WINDOW_HOURS),
        coverage_threshold=cfg.get("coverage_threshold",
                                   COVERAGE_THRESHOLD),
        small_cell=cfg.get("small_cell", SMALL_CELL))
    Path(args.output).write_text(json.dumps(view, indent=1) + "\n")
    print(json.dumps(view, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
