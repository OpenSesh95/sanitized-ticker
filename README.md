# Sanitized Ticker

🎯 **TL;DR** — Publish an operations ticker from a private event stream without publishing the stream. A small, dependency-free bridge materializes aggregate counters only — allowlist selection, small-cell suppression, hour/day bucketing — and a renderer turns that view into one static page. Payloads, names, and paths are never selected, so they cannot leak.

## 🧭 What it does · 2 steps
- **Materialize** (`src/sanitized_ticker.py`) — reads JSONL events, deduplicates, drops excluded sources, and writes `view.json`: scale, group coverage, sources, kinds, states, daily/hourly buckets, 24h window, usage totals.
- **Render** (`src/render.py`) — turns `view.json` into a single static `index.html` with metric cards, a group-coverage table, hourly rates, and a live staleness badge (over 2h reads STALE). The renderer never sees raw events.

## 🏗️ Architecture

Raw events pass the bridge in `src/sanitized_ticker.py`, which keeps only aggregate counters in `view.json`; `src/render.py` turns that view into the page and never reads raw events.

```mermaid
flowchart LR
  A[Raw event stream<br/>private · payloads · names] --> B{Sanitization bridge<br/>allowlist · suppression · bucketing}
  B --> C[view.json<br/>counts · shares · states only]
  D[External feed<br/>own source · as-of · grain] --> C
  C --> E[render.py]
  E --> F[index.html<br/>safe to publish]
  B -.->|never selected| X[payloads · paths<br/>free text · raw timestamps]
```

- Bridge: `load_events()` → `materialize()` with `suppress()` and `build_groups()` — `src/sanitized_ticker.py`
- External feed: `--external-feed` JSON, kept beside, never summed with, the event figures
- Renderer: `src/render.py` (`view.json` → `index.html`)

## 🛡️ Safety model — the sanitization boundary
- **Allowlist, not blocklist.** The bridge reads exactly eight fields (`ts`, `event_id`, `source`, `category`, `state`, `kind`, `units_in`, `units_out`). Everything else in your events is ignored by construction — a new sensitive field cannot leak because nothing ever selects it. `event_id` is used only to deduplicate counting and is never emitted.
- **Small-cell suppression.** Any counter below 5 (configurable) renders as `"<5"`, and low-count source/kind labels are withheld entirely — a rare label never prints beside a tiny count.
- **Time bucketing.** Rates at hour grain, counters at day grain. No raw event timestamps in the view; the only stamp is the materialization's own `as_of`.
- **Coverage honesty.** A group with zero events is `UNCOVERED`; below the coverage threshold (default 25) it is `BELOW-THRESHOLD` and its share is withheld in favor of a statement you write. A thin slice never reads as a measured proportion.
- **Two bases, never blended.** Figures from your event stream and lines from an external feed (a provider dashboard, a billing export) sit side by side with their own source, as-of, and grain. They are never summed — blending unlike bases is how dashboards start lying.
- **Exclusions are printed, not hidden.** Sources matching the exclude prefixes (default `test`) are dropped before counting, and the excluded mass is reported in the view.
- **Labels are published — choose generic ones.** Source, category, state, and kind labels that clear the small-cell threshold appear in the view. Use labels like `worker-a`, not names, hostnames, or customer identifiers. This tool reduces disclosure; it is not an anonymization guarantee, and aggregate totals can still be sensitive in some contexts — review your first `view.json` before publishing it.

## 🚀 Usage

```bash
# synthetic demo data (600 invented events, payloads included on purpose)
python3 examples/generate_sample.py > /tmp/events.jsonl

# materialize the sanitized view
python3 src/sanitized_ticker.py --input /tmp/events.jsonl --output view.json

# render the publishable page
python3 src/render.py --input view.json --output index.html
```

Your own stream: one JSON object per line, `ts` required (ISO-8601), the rest optional — see the schema in `src/sanitized_ticker.py`. Grouping, statements, exclusions, window, and thresholds are config:

```bash
cp config/groups.example.json config/groups.json   # your groups, your statements
python3 src/sanitized_ticker.py --input events.jsonl --config config/groups.json \
    --external-feed examples/external-feed.example.json --output view.json
```

Run the materializer on whatever schedule fits (cron, a timer, CI) and publish `index.html` wherever static pages go. Pin `--now` for reproducible runs.

## 🧪 Tests

No dependencies, no network; includes a leak test proving non-allowlisted fields cannot reach the view:

```bash
python3 tests/test_sanitized_ticker.py   # or: pytest tests/
```

## 📄 License

Apache-2.0; see `LICENSE`.
